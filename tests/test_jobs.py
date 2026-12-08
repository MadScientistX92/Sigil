"""Background jobs for large video/audio marks. Skipped when ffmpeg is not installed."""
import base64
import json
import time

import pytest
from fastapi.testclient import TestClient

from sigil import audio, jobs
from sigil.accounts import RateLimiter
from sigil.core import MarkOptions, Sigil
from test_audio import _speech, _write
from test_video import _clip

pytestmark = pytest.mark.skipif(not audio.available(), reason="ffmpeg/ffprobe not installed")

AUTH = {"Authorization": "Bearer dev"}
FORM = {"provider": "Acme AI", "system": "acme-tts"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from sigil import api
    s = Sigil(tmp_path / "data")
    monkeypatch.setattr(api, "sigil", s)
    monkeypatch.setattr(api, "limiter", RateLimiter())
    monkeypatch.setattr(api, "KEYS", {"dev": "default", "other": "rival"})
    yield TestClient(api.app), s, api
    api._jobs().shutdown()


def _poll(c, jid, timeout=120):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        j = c.get(f"/v1/jobs/{jid}", headers=AUTH).json()
        if j["status"] in ("done", "failed"):
            return j
        time.sleep(0.1)
    raise TimeoutError(jid)


def test_audio_job_roundtrip(client, tmp_path):
    c, s, api = client
    wav = _write(tmp_path / "v.wav", _speech(sec=6), 24000).read_bytes()
    r = c.post("/v1/jobs/mark/audio", headers=AUTH, files={"file": ("v.wav", wav, "audio/wav")},
               data=FORM | {"output_format": "flac", "deepfake": "true"})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["status"] in ("queued", "running", "done") and job["kind"] == "audio"
    assert r.headers["location"] == f"/v1/jobs/{job['id']}" and job["input_bytes"] == len(wav)
    done = _poll(c, job["id"])
    assert done["status"] == "done", done
    assert done["receipt"]["content_id"] == done["content_id"]
    # deepfake flag carried through the job: spoken notice added (or flagged as missing without espeak-ng)
    from sigil import speech
    if speech.available():
        assert "visible_label" in done["receipt"]["controls_applied"]
    else:
        assert "visible_label" in done["receipt"]["still_required"]
    res = c.get(f"/v1/jobs/{job['id']}/result", headers=AUTH)
    assert res.status_code == 200 and res.headers["content-type"] == "audio/flac"
    assert json.loads(base64.b64decode(res.headers["X-Sigil-Receipt"]))["content_id"] == done["content_id"]
    v = c.post("/v1/verify", files={"file": ("m.flac", res.content, "audio/flac")}, data={"jurisdictions": "eu"})
    assert v.json()["watermark"]["content_id"] == done["content_id"]
    assert v.json()["c2pa"]["present"]
    usage = json.dumps(c.get("/v1/usage", headers=AUTH).json())
    assert "mark.audio" in usage
    assert [j["id"] for j in c.get("/v1/jobs", headers=AUTH).json()["jobs"]] == [job["id"]]
    events = [e["event"] for e in s.registry.evidence("default")["audit"]]
    assert "job.submit" in events and "job.done" in events
    assert not (s.data_dir / "jobs" / job["id"] / "in").exists()               # upload removed after marking


def test_video_job_roundtrip(client, tmp_path):
    c, s, api = client
    mp4 = _clip(tmp_path / "src.mp4", n=24)
    r = c.post("/v1/jobs/mark/video", headers=AUTH, files={"file": ("c.mp4", mp4, "video/mp4")},
               data={"provider": "Acme AI", "system": "acme-vid"})
    assert r.status_code == 202, r.text
    done = _poll(c, r.json()["id"])
    assert done["status"] == "done", done
    res = c.get(r.json()["result_url"], headers=AUTH)
    assert res.status_code == 200 and res.headers["content-type"] == "video/mp4"
    v = c.post("/v1/verify", files={"file": ("m.mp4", res.content, "video/mp4")}, data={"jurisdictions": "eu"})
    assert v.json()["watermark"]["content_id"] == done["content_id"]


def test_jobs_are_org_scoped_and_need_a_key(client, tmp_path):
    c, s, api = client
    wav = _write(tmp_path / "v.wav", _speech(sec=5), 24000).read_bytes()
    assert c.post("/v1/jobs/mark/audio", files={"file": ("v.wav", wav)}, data=FORM).status_code == 401
    jid = c.post("/v1/jobs/mark/audio", headers=AUTH, files={"file": ("v.wav", wav)}, data=FORM).json()["id"]
    _poll(c, jid)
    rival = {"Authorization": "Bearer other"}
    assert c.get(f"/v1/jobs/{jid}", headers=rival).status_code == 404
    assert c.get(f"/v1/jobs/{jid}/result", headers=rival).status_code == 404
    assert c.get("/v1/jobs", headers=rival).json()["jobs"] == []
    assert c.get("/v1/jobs/job_nope", headers=AUTH).status_code == 404


def test_bad_input_fails_the_job_not_the_request(client):
    c, s, api = client
    r = c.post("/v1/jobs/mark/audio", headers=AUTH, files={"file": ("x.wav", b"RIFF\0\0\0\0WAVEjunk")}, data=FORM)
    assert r.status_code == 202
    j = _poll(c, r.json()["id"])
    assert j["status"] == "failed" and j["error"]
    res = c.get(f"/v1/jobs/{j['id']}/result", headers=AUTH)
    assert res.status_code == 422 and "job failed" in res.json()["detail"]
    assert "mark.audio" not in json.dumps(c.get("/v1/usage", headers=AUTH).json())


def test_upload_limits(client, monkeypatch):
    c, s, api = client
    monkeypatch.setattr(api, "JOB_MAX_BYTES", 1000)
    r = c.post("/v1/jobs/mark/audio", headers=AUTH, files={"file": ("big.wav", b"\0" * 5000)}, data=FORM)
    assert r.status_code == 413
    assert c.post("/v1/jobs/mark/audio", headers=AUTH, files={"file": ("e.wav", b"")}, data=FORM).status_code == 400
    assert list((s.data_dir / "jobs").iterdir()) == []                         # rejected uploads leave nothing
    assert c.get("/v1/jobs", headers=AUTH).json()["jobs"] == []


def test_jobs_accept_files_over_the_sync_limit(client, tmp_path, monkeypatch):
    c, s, api = client
    wav = _write(tmp_path / "v.wav", _speech(sec=5), 24000).read_bytes()
    monkeypatch.setattr(api, "MAX_BYTES", len(wav) - 1)
    sync = c.post("/v1/mark/audio", headers=AUTH, files={"file": ("v.wav", wav)}, data=FORM)
    assert sync.status_code == 413
    r = c.post("/v1/jobs/mark/audio", headers=AUTH, files={"file": ("v.wav", wav)}, data=FORM)
    assert _poll(c, r.json()["id"])["status"] == "done"


def test_pending_result_is_409(tmp_path):
    s = Sigil(tmp_path / "data")
    runner = jobs.JobRunner(s)
    runner._pool.submit(time.sleep, 1.0)                                        # occupy the only worker
    jid, d = runner.new_job_dir()
    _write(tmp_path / "v.wav", _speech(sec=4), 24000).rename(d / "in")
    runner.submit(jid, "default", "audio", MarkOptions(provider="a", system="b"))
    assert runner.get(jid)["status"] == "queued" and runner.result(jid, "default") is None
    from sigil import api
    old = api.sigil
    api.sigil, api._runners[id(s)] = s, runner
    try:
        r = TestClient(api.app).get(f"/v1/jobs/{jid}/result", headers=AUTH)
        assert r.status_code == 409 and "queued" in r.json()["detail"]
    finally:
        api.sigil = old
        runner.shutdown()


def test_restart_requeues_and_gives_up_after_max_attempts(tmp_path):
    s = Sigil(tmp_path / "data")
    runner = jobs.JobRunner(s)
    runner.shutdown()                                                           # simulate a crash: nothing runs
    jid, d = runner.new_job_dir()
    _write(tmp_path / "v.wav", _speech(sec=4), 24000).rename(d / "in")
    opts = MarkOptions(provider="a", system="b")
    with pytest.raises(RuntimeError):                                           # pool is down, job stays queued
        runner.submit(jid, "default", "audio", opts)
    runner._set(jid, status="running", attempts=1)
    dead, d2 = runner.new_job_dir()                                             # second job: used up its attempts
    (d2 / "in").write_bytes(b"x")
    s.registry.db.execute("INSERT INTO jobs (id, org, kind, status, created_at, attempts, options) "
                          "VALUES (?,?,?,?,?,?,?)", (dead, "default", "audio", "running", time.time(),
                                                     jobs.MAX_ATTEMPTS, json.dumps({"provider": "a", "system": "b"})))
    s.registry.db.commit()
    again = jobs.JobRunner(s)
    try:
        assert again.wait(jid)["status"] == "done"
        gone = again.get(dead)
        assert gone["status"] == "failed" and "restart" in gone["error"]
    finally:
        again.shutdown()


def test_finished_jobs_expire(tmp_path):
    now = [1_000_000.0]
    s = Sigil(tmp_path / "data")
    runner = jobs.JobRunner(s, ttl_hours=1, clock=lambda: now[0])
    try:
        jid, d = runner.new_job_dir()
        (d / "in").write_bytes(b"RIFF\0\0\0\0WAVEjunk")
        runner.submit(jid, "default", "audio", MarkOptions(provider="a", system="b"))
        j = runner.wait(jid)
        assert j["status"] == "failed" and j["expires_at"] == now[0] + 3600
        now[0] += 3601
        assert runner.get(jid) is None and not d.exists()
    finally:
        runner.shutdown()

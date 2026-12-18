"""Registry-aided decoding of damaged audio marks, and "mark present, ID unreadable" reporting."""
import io
import subprocess

import numpy as np
import pytest
from scipy.io import wavfile

from sigil import audio, policy
from sigil.core import PUBLIC_KEY, MarkOptions, Sigil
from sigil.watermark import _payload

needs_ffmpeg = pytest.mark.skipif(not audio.available(), reason="ffmpeg/ffprobe not installed")
OPTS = MarkOptions(provider="Acme AI", system="acme-tts", visible_label=False)


def _ids(n, seed=0):
    return np.random.default_rng(seed).integers(0, 2 ** 48, n, dtype=np.uint64)


def _soft(cid, snr, rng):
    return (2.0 * _payload(int(cid)) - 1) * snr + rng.standard_normal(64)


def _host(seconds=8, seed=0):
    """Coloured noise with a slow envelope: enough signal in the mark's band to carry it."""
    n = int(audio.FS * seconds)
    x = np.convolve(np.random.default_rng(seed).standard_normal(n), np.ones(4) / 4, mode="same")
    return 0.1 * x * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * np.arange(n) / audio.FS))


def _damaged(cid, snr_db, seed=2):
    """Marked clip under broadband noise, at 16 kHz mono."""
    m = audio.embed_pcm(_host(), audio.FS, cid, PUBLIC_KEY)[:, 0]
    noise = np.random.default_rng(seed).standard_normal(len(m)) * m.std() / 10 ** (snr_db / 20)
    return m + noise


# ---------- matcher ----------
def test_codewords_match_payload():
    ids = np.concatenate([_ids(50), np.array([0, 2 ** 48 - 1], np.uint64)])
    for cid, word in zip(ids, audio._codewords(ids)):
        assert int(word) == audio._bits_to_word(_payload(int(cid)))


def test_match_known_recovers_what_crc_search_cannot():
    rng, ids = np.random.default_rng(1), _ids(1000)
    soft = [(int(c), _soft(c, 1.5, rng)) for c in ids[:100]]
    crc_only = sum((audio._chase(s) or audio._chase_wide(s, 1.0) or (None,))[0] == c for c, s in soft)
    assert all(audio._match_known(s, ids) == c for c, s in soft)
    assert crc_only < 60


def test_match_known_never_claims_an_unregistered_mark():
    """Marks from another Sigil deployment, clean or damaged, must not be pinned on one of our records."""
    rng, ids = np.random.default_rng(2), _ids(5000)
    for snr in (0.5, 1.0, 2.0, 10.0):
        for other in _ids(50, seed=99):
            assert audio._match_known(_soft(other, snr, rng), ids) is None


def test_match_known_refuses_two_close_ids_and_handles_empty():
    a = 0x2468ACE13579
    b = a ^ 0x1                                       # nearly the same codeword
    differ = _payload(a) != _payload(b)
    soft = 2.0 * _payload(a) - 1
    soft[differ] *= 0.01                              # the bits that tell them apart are gone
    assert audio._match_known(soft, np.array([a], np.uint64)) == a
    assert audio._match_known(soft, np.array([a, b], np.uint64)) is None
    assert audio._match_known(soft, np.array([a, a], np.uint64)) == a      # a duplicate is not a rival
    assert audio._match_known(soft, np.empty(0, np.uint64)) is None
    assert audio._match_known(np.zeros(64), np.array([a], np.uint64)) is None


def test_chance_bound_is_above_the_exact_probability():
    from math import comb, log
    unit = np.ones(64) / 8
    for errors in (0, 3, 8, 16, 24):
        exact = log(sum(comb(64, i) for i in range(errors + 1)) / 2 ** 64)
        assert exact <= audio._chance_log(unit, (64 - 2 * errors) / 8) + 1e-6 <= exact + 3


# ---------- detector ----------
def test_detector_uses_known_ids_only_when_needed():
    cid = 0x1A2B3C4D5E6F
    ids = np.append(_ids(500), np.uint64(cid))
    clean = audio.embed_pcm(_host(), audio.FS, cid, PUBLIC_KEY)[:, 0]
    r = audio.detect_pcm(clean, PUBLIC_KEY, lambda: pytest.fail("clean decode must not load the registry"))
    assert r["found"] and r["mark_present"] and "registry_match" not in r
    noisy = _damaged(cid, 2)
    blind = audio.detect_pcm(noisy, PUBLIC_KEY)
    assert not blind["found"] and blind["mark_present"], blind
    r = audio.detect_pcm(noisy, PUBLIC_KEY, lambda: ids)
    assert r["found"] and r["content_id"] == f"{cid:012x}" and r["registry_match"] and r["confidence"] < 1, r
    r = audio.detect_pcm(noisy, PUBLIC_KEY, lambda: ids[:-1])          # same mark, not registered here
    assert not r["found"] and r["content_id"] is None and r["mark_present"]


def test_unmarked_audio_is_not_mark_present():
    ids = _ids(1000)
    for seed in range(25):
        x = _host(6, seed)
        loop = np.tile(x[:audio.PERIOD], 12)           # repeats exactly at the mark period: worst case
        for y in (x, loop, audio.embed_pcm(x, audio.FS, 5, b"someone-else")[:, 0]):
            r = audio.detect_pcm(y, PUBLIC_KEY, lambda: ids)
            assert not r["found"] and not r["mark_present"] and r["sync_z"] < audio.Z_MIN, r


# ---------- registry + reports ----------
def _record(sg, cid, modality):
    sg.registry.record(content_id=f"{cid:012x}", org="acme", modality=modality, sha256=f"{cid:x}", provider="Acme AI",
                       system="s", system_version="", created_at="2026-12-18T00:00:00Z", jurisdictions=["eu"],
                       controls=["watermark"], ruleset="t")


def test_registry_audio_ids_incremental(tmp_path):
    sg = Sigil(tmp_path)
    assert len(sg.registry.audio_ids()) == 0
    _record(sg, 1, "audio")
    _record(sg, 2, "image")
    _record(sg, 2 ** 48 - 1, "video")
    assert sg.registry.audio_ids().tolist() == [1, 2 ** 48 - 1]
    _record(sg, 7, "audio")
    assert sg.registry.audio_ids().tolist() == [1, 2 ** 48 - 1, 7]


def _wav(x):
    buf = io.BytesIO()
    wavfile.write(buf, audio.FS, (np.clip(x, -1, 1) * 32767).astype(np.int16))
    return buf.getvalue()


@needs_ffmpeg
def test_verify_audio_registry_match_and_unreadable(tmp_path):
    cid = 0x1A2B3C4D5E6F
    data, ctx = _wav(_damaged(cid, 2)), policy.Context("audio", ("eu",), False, 0)
    sg = Sigil(tmp_path)
    rep = sg.verify_audio(data, ctx)                    # ID not registered here: present but unreadable
    assert rep["ai_generated"] and rep["record"] is None and not rep["watermark"]["found"]
    assert "content ID" in rep["verdict"] and rep["layers"][policy.WATERMARK] == "detected, ID unreadable"
    assert not rep["compliance"]["ok"]                  # a mark nobody can read doesn't count as compliant
    _record(sg, cid, "audio")
    rep = sg.verify_audio(data, ctx)
    assert rep["watermark"]["registry_match"] and rep["record"]["content_id"] == f"{cid:012x}"
    assert rep["layers"][policy.WATERMARK] == "present"


@needs_ffmpeg
def test_verify_video_uses_registry_for_the_soundtrack(tmp_path):
    cid = 0x0BADC0FFEE01
    (tmp_path / "a.wav").write_bytes(_wav(_damaged(cid, 2)))
    clip = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=gray:s=320x240:r=10:d=8",
                    "-i", str(tmp_path / "a.wav"), "-shortest", "-c:a", "aac", "-b:a", "192k", str(clip)], check=True)
    sg = Sigil(tmp_path / "d")
    rep = sg.verify_video(clip.read_bytes())
    assert rep["ai_generated"] and rep["watermark"]["mark_present"] and not rep["watermark"]["found"]
    _record(sg, cid, "video")
    rep = sg.verify_video(clip.read_bytes())
    assert rep["watermark"]["found_in"] == ["audio"] and rep["record"]["content_id"] == f"{cid:012x}"


@needs_ffmpeg
def test_marked_clip_roundtrip_reports_mark_present(tmp_path):
    sg = Sigil(tmp_path)
    out, receipt = sg.mark_audio(_wav(_host()), OPTS)
    wm = sg.verify_audio(out)["watermark"]
    assert wm["found"] and wm["mark_present"] and wm["content_id"] == receipt.content_id

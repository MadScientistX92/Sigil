"""HTTP API. Run: uvicorn sigil.api:app --port 8000"""
from __future__ import annotations

import base64
import hmac
import json
import os
import re
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from . import policy
from .accounts import RateLimiter
from . import audio, speech, video
from .core import MarkOptions, Sigil
from .jobs import JobRunner

MAX_BYTES = 25 * 1024 * 1024
sigil = Sigil(os.environ.get("SIGIL_DATA", "data"), os.environ.get("SIGIL_PUBLIC_URL", "http://localhost:8000"))
# Static bootstrap keys ("key:org,key:org"). Keys created via /v1/keys or `sigil keys create` live hashed in
# the database. Set SIGIL_API_KEYS="" in production to disable the default "dev" key.
KEYS = dict(kv.split(":", 1) for kv in os.environ.get("SIGIL_API_KEYS", "dev:default").split(",") if ":" in kv)
ADMIN_TOKEN = os.environ.get("SIGIL_ADMIN_TOKEN", "")
# Requests per minute on /v1/verify. 0 disables the limit.
VERIFY_RATE_ANON = int(os.environ.get("SIGIL_VERIFY_RATE_ANON", "30"))
VERIFY_RATE_KEYED = int(os.environ.get("SIGIL_VERIFY_RATE_KEYED", "600"))
# Only trust X-Forwarded-For behind a proxy you control (Fly, Render, nginx), or clients can spoof it.
TRUST_PROXY = os.environ.get("SIGIL_TRUST_PROXY", "") == "1"
limiter = RateLimiter()
# Background jobs (POST /v1/jobs/mark/video|audio) for clips too big or too slow for a synchronous request.
JOB_MAX_BYTES = int(float(os.environ.get("SIGIL_JOB_MAX_MB", "200")) * 1024 * 1024)
JOB_WORKERS = int(os.environ.get("SIGIL_JOB_WORKERS", "1"))
JOB_TTL_HOURS = float(os.environ.get("SIGIL_JOB_TTL_HOURS", "24"))
_runners: dict[int, JobRunner] = {}

app = FastAPI(title="Sigil", version="0.1.0",
              description="Make AI output compliant with labeling laws in the EU, California, India and Korea.")


def _bearer(authorization: str) -> str:
    return authorization.removeprefix("Bearer ").strip()


def _lookup(key: str) -> str | None:
    return sigil.accounts.org_for_key(key) or KEYS.get(key)


def _is_admin(key: str) -> bool:
    return bool(ADMIN_TOKEN) and hmac.compare_digest(key.encode(), ADMIN_TOKEN.encode())


def org_for(authorization: str = Header(default="")) -> str:
    org = _lookup(_bearer(authorization))
    if org is None:
        raise HTTPException(401, "invalid API key")
    return org


def optional_org(authorization: str = Header(default="")) -> str | None:
    key = _bearer(authorization)
    if not key:
        return None
    return org_for(authorization)


def key_admin(authorization: str = Header(default="")) -> str | None:
    """Org of the caller for key management, or None for the admin token."""
    key = _bearer(authorization)
    if _is_admin(key):
        return None
    return org_for(authorization)


def _client_ip(request: Request) -> str:
    if TRUST_PROXY and (fwd := request.headers.get("x-forwarded-for")):
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _juris(s: str) -> tuple[str, ...]:
    js = tuple(j.strip().lower() for j in s.split(",") if j.strip())
    bad = [j for j in js if j not in policy.JURISDICTIONS]
    if bad:
        raise HTTPException(400, f"unknown jurisdictions {bad}; use {list(policy.JURISDICTIONS)}")
    return js


def _jobs() -> JobRunner:
    """Job runner for the current engine (created on first use, so tests can swap ``sigil``)."""
    r = _runners.get(id(sigil))
    if r is None or r.sigil is not sigil:
        r = _runners[id(sigil)] = JobRunner(sigil, JOB_WORKERS, JOB_TTL_HOURS)
    return r


async def _read(file: UploadFile) -> bytes:
    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file too large (25 MB max)")
    return data


@app.get("/health")
def health():
    return {"ok": True, "ruleset": policy.RULESET_VERSION}


@app.get("/v1/rules")
def rules(modality: str = "image", jurisdictions: str = "eu,ca,in,kr", deepfake: bool = False,
          monthly_users: int = 0):
    ctx = policy.Context(modality, _juris(jurisdictions), deepfake, monthly_users)
    return {"ruleset": policy.RULESET_VERSION,
            "required_controls": policy.required_controls(ctx),
            "rules": [dict(r.to_dict(), status=policy.rule_status(r)) for r in policy.applicable_rules(ctx)],
            "disclaimer": "Engineering guidance, not legal advice."}


@app.post("/v1/mark/image")
async def mark_image(file: UploadFile = File(...), provider: str = Form(...), system: str = Form(...),
                     system_version: str = Form(""), jurisdictions: str = Form("eu,ca,in,kr"),
                     deepfake: bool = Form(False), monthly_users: int = Form(0),
                     visible_label: str = Form("auto"), label_lang: str = Form("en"),
                     output_format: str = Form(""), composite: bool = Form(False), org: str = Depends(org_for)):
    data = await _read(file)
    opts = MarkOptions(provider=provider, system=system, system_version=system_version, org=org,
                       jurisdictions=_juris(jurisdictions), deepfake=deepfake, monthly_users=monthly_users,
                       visible_label=None if visible_label == "auto" else visible_label.lower() == "true",
                       label_lang=label_lang, output_format=output_format or None, composite=composite)
    try:
        out, receipt = sigil.mark_image(data, opts)
    except ValueError as e:
        raise HTTPException(422, str(e))
    from PIL import Image
    import io
    sigil.accounts.meter(org, "mark.image")
    fmt = (Image.open(io.BytesIO(out)).format or "PNG").lower()
    rj = json.dumps(receipt.to_dict())
    return Response(out, media_type=f"image/{fmt}", headers={
        "X-Sigil-Content-Id": receipt.content_id,
        "X-Sigil-Receipt": base64.b64encode(rj.encode()).decode()})


@app.post("/v1/mark/video")
async def mark_video(file: UploadFile = File(...), provider: str = Form(...), system: str = Form(...),
                     system_version: str = Form(""), jurisdictions: str = Form("eu,ca,in,kr"),
                     deepfake: bool = Form(False), monthly_users: int = Form(0),
                     visible_label: str = Form("auto"), label_lang: str = Form("en"),
                     composite: bool = Form(False), org: str = Depends(org_for)):
    if not video.available():
        raise HTTPException(501, "video support is not installed on this server (needs ffmpeg)")
    data = await _read(file)
    opts = MarkOptions(provider=provider, system=system, system_version=system_version, org=org,
                       jurisdictions=_juris(jurisdictions), deepfake=deepfake, monthly_users=monthly_users,
                       visible_label=None if visible_label == "auto" else visible_label.lower() == "true",
                       label_lang=label_lang, composite=composite)
    try:
        out, receipt = sigil.mark_video(data, opts)
    except ValueError as e:
        raise HTTPException(422, str(e))
    sigil.accounts.meter(org, "mark.video")
    rj = json.dumps(receipt.to_dict())
    return Response(out, media_type="video/mp4", headers={
        "X-Sigil-Content-Id": receipt.content_id,
        "X-Sigil-Receipt": base64.b64encode(rj.encode()).decode()})


def _audio_opts(provider, system, system_version, org, jurisdictions, deepfake, monthly_users, output_format,
                audible_disclosure, label_lang, disclosure_text, disclosure_repeat="") -> MarkOptions:
    """Audio mark options. ``audible_disclosure``: auto (rules decide) | true | false: a spoken notice
    prepended to the clip; ``disclosure_repeat``: repeat it about every N seconds (>= 30). Checked up
    front so a background job can't fail on it later."""
    want = None if audible_disclosure.lower() == "auto" else audible_disclosure.lower() == "true"
    try:
        text = speech.clean_text(disclosure_text)
        try:
            every = float(disclosure_repeat) if str(disclosure_repeat).strip() else None
        except ValueError:
            raise speech.SpeechError("disclosure_repeat must be a number of seconds")
        every = speech.check_repeat(every)
    except speech.SpeechError as e:
        raise HTTPException(422, str(e))
    if want and not speech.available():
        raise HTTPException(501, "audible disclosure is not installed on this server (needs espeak-ng)")
    return MarkOptions(provider=provider, system=system, system_version=system_version, org=org,
                       jurisdictions=_juris(jurisdictions), deepfake=deepfake, monthly_users=monthly_users,
                       output_format=output_format or None, visible_label=want, label_lang=label_lang,
                       disclosure_text=text, disclosure_repeat=every)


@app.post("/v1/mark/audio")
async def mark_audio(file: UploadFile = File(...), provider: str = Form(...), system: str = Form(...),
                     system_version: str = Form(""), jurisdictions: str = Form("eu,ca,in,kr"),
                     deepfake: bool = Form(False), monthly_users: int = Form(0),
                     output_format: str = Form(""), audible_disclosure: str = Form("auto"),
                     label_lang: str = Form("en"), disclosure_text: str = Form(""),
                     disclosure_repeat: str = Form(""), org: str = Depends(org_for)):
    if not audio.available():
        raise HTTPException(501, "audio support is not installed on this server (needs ffmpeg)")
    opts = _audio_opts(provider, system, system_version, org, jurisdictions, deepfake, monthly_users,
                       output_format, audible_disclosure, label_lang, disclosure_text, disclosure_repeat)
    data = await _read(file)
    try:
        out, receipt = sigil.mark_audio(data, opts)
    except ValueError as e:
        raise HTTPException(422, str(e))
    sigil.accounts.meter(org, "mark.audio")
    rj = json.dumps(receipt.to_dict())
    return Response(out, media_type=audio.MIME.get(audio.sniff(out) or "", "audio/wav"), headers={
        "X-Sigil-Content-Id": receipt.content_id,
        "X-Sigil-Receipt": base64.b64encode(rj.encode()).decode()})


async def _submit_job(kind: str, file: UploadFile, opts: MarkOptions) -> JSONResponse:
    runner = _jobs()
    jid, d = runner.new_job_dir()
    size = 0
    try:
        with open(d / "in", "wb") as f:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > JOB_MAX_BYTES:
                    raise HTTPException(413, f"file too large ({JOB_MAX_BYTES // (1024 * 1024)} MB max for jobs)")
                f.write(chunk)
        if size == 0:
            raise HTTPException(400, "empty file")
    except HTTPException:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
        raise
    job = runner.submit(jid, opts.org, kind, opts)
    return JSONResponse(job | {"status_url": f"/v1/jobs/{jid}", "result_url": f"/v1/jobs/{jid}/result"},
                        status_code=202, headers={"Location": f"/v1/jobs/{jid}"})


@app.post("/v1/jobs/mark/video", status_code=202)
async def job_mark_video(file: UploadFile = File(...), provider: str = Form(...), system: str = Form(...),
                         system_version: str = Form(""), jurisdictions: str = Form("eu,ca,in,kr"),
                         deepfake: bool = Form(False), monthly_users: int = Form(0),
                         visible_label: str = Form("auto"), label_lang: str = Form("en"),
                         composite: bool = Form(False), org: str = Depends(org_for)):
    if not video.available():
        raise HTTPException(501, "video support is not installed on this server (needs ffmpeg)")
    opts = MarkOptions(provider=provider, system=system, system_version=system_version, org=org,
                       jurisdictions=_juris(jurisdictions), deepfake=deepfake, monthly_users=monthly_users,
                       visible_label=None if visible_label == "auto" else visible_label.lower() == "true",
                       label_lang=label_lang, composite=composite)
    return await _submit_job("video", file, opts)


@app.post("/v1/jobs/mark/audio", status_code=202)
async def job_mark_audio(file: UploadFile = File(...), provider: str = Form(...), system: str = Form(...),
                         system_version: str = Form(""), jurisdictions: str = Form("eu,ca,in,kr"),
                         deepfake: bool = Form(False), monthly_users: int = Form(0),
                         output_format: str = Form(""), audible_disclosure: str = Form("auto"),
                         label_lang: str = Form("en"), disclosure_text: str = Form(""),
                         disclosure_repeat: str = Form(""), org: str = Depends(org_for)):
    if not audio.available():
        raise HTTPException(501, "audio support is not installed on this server (needs ffmpeg)")
    opts = _audio_opts(provider, system, system_version, org, jurisdictions, deepfake, monthly_users,
                       output_format, audible_disclosure, label_lang, disclosure_text, disclosure_repeat)
    return await _submit_job("audio", file, opts)


@app.get("/v1/jobs")
def list_jobs(org: str = Depends(org_for)):
    return {"jobs": _jobs().list(org)}


@app.get("/v1/jobs/{job_id}")
def get_job(job_id: str, org: str = Depends(org_for)):
    job = _jobs().get(job_id, org)
    if job is None:
        raise HTTPException(404, "no such job (finished jobs are deleted after a while)")
    return job


@app.get("/v1/jobs/{job_id}/result")
def job_result(job_id: str, org: str = Depends(org_for)):
    runner = _jobs()
    job = runner.get(job_id, org)
    if job is None:
        raise HTTPException(404, "no such job (finished jobs are deleted after a while)")
    if job["status"] == "failed":
        raise HTTPException(422, f"job failed: {job['error']}")
    res = runner.result(job_id, org)
    if res is None:
        raise HTTPException(409, f"job is {job['status']}; poll /v1/jobs/{job_id}")
    path, media_type, filename = res
    rj = json.dumps(job["receipt"])
    return FileResponse(path, media_type=media_type, filename=filename, headers={
        "X-Sigil-Content-Id": job["content_id"],
        "X-Sigil-Receipt": base64.b64encode(rj.encode()).decode()})


class TextIn(BaseModel):
    text: str
    provider: str
    system: str
    system_version: str = ""
    jurisdictions: str = "eu,ca,in,kr"
    disclose: bool = False
    label_lang: str = "en"


@app.post("/v1/mark/text")
def mark_text(body: TextIn, org: str = Depends(org_for)):
    opts = MarkOptions(provider=body.provider, system=body.system, system_version=body.system_version,
                       org=org, jurisdictions=_juris(body.jurisdictions), label_lang=body.label_lang)
    text, receipt = sigil.mark_text(body.text, opts, disclose=body.disclose)
    sigil.accounts.meter(org, "mark.text")
    return {"text": text, "receipt": receipt.to_dict()}


@app.post("/v1/verify")
async def verify(request: Request, response: Response, file: UploadFile | None = File(None),
                 text: str | None = Form(None), jurisdictions: str = Form("eu,ca,in,kr"),
                 deepfake: bool = Form(False), monthly_users: int = Form(0),
                 org: str | None = Depends(optional_org)):
    bucket, per_min = (f"org:{org}", VERIFY_RATE_KEYED) if org else (f"ip:{_client_ip(request)}", VERIFY_RATE_ANON)
    d = limiter.hit(bucket, per_min)
    rl = {"X-RateLimit-Limit": str(d.limit), "X-RateLimit-Remaining": str(d.remaining)}
    if not d.allowed:
        raise HTTPException(429, "rate limit exceeded; send an API key for a higher limit",
                            headers=rl | {"Retry-After": str(d.retry_after)})
    response.headers.update(rl)
    js = _juris(jurisdictions)
    if file is not None:
        data = await _read(file)
        if audio.sniff(data):
            if not audio.available():
                raise HTTPException(501, "audio support is not installed on this server (needs ffmpeg)")
            try:
                rep = sigil.verify_audio(data, policy.Context("audio", js, deepfake, monthly_users))
            except ValueError as e:
                raise HTTPException(422, f"could not read audio: {e}")
            sigil.accounts.meter(org or "public", "verify.audio")
            return rep
        if video.is_video(data):
            if not video.available():
                raise HTTPException(501, "video support is not installed on this server (needs ffmpeg)")
            try:
                rep = sigil.verify_video(data, policy.Context("video", js, deepfake, monthly_users))
            except ValueError as e:
                raise HTTPException(422, f"could not read video: {e}")
            sigil.accounts.meter(org or "public", "verify.video")
            return rep
        try:
            rep = sigil.verify_image(data, policy.Context("image", js, deepfake, monthly_users))
        except Exception as e:
            raise HTTPException(422, f"could not read image: {e}")
        sigil.accounts.meter(org or "public", "verify.image")
        return rep
    if text:
        rep = sigil.verify_text(text, policy.Context("text", js, deepfake, monthly_users))
        sigil.accounts.meter(org or "public", "verify.text")
        return rep
    raise HTTPException(400, "send a file or text")


class KeyIn(BaseModel):
    name: str = ""
    org: str | None = None  # admin token only; org keys always create keys for their own org


@app.post("/v1/keys", status_code=201)
def create_key(body: KeyIn, caller: str | None = Depends(key_admin)):
    if caller is None and not body.org:
        raise HTTPException(400, "org is required with the admin token")
    if caller is not None and body.org not in (None, caller):
        raise HTTPException(403, "an org key can only create keys for its own org")
    k = sigil.accounts.create_key(body.org or caller, body.name)
    sigil.registry.audit(k["org"], "key.create", detail={"key_id": k["id"], "name": body.name})
    return k | {"note": "Store this key now. Sigil keeps only its hash."}


@app.get("/v1/keys")
def list_keys(org: str | None = None, caller: str | None = Depends(key_admin)):
    return {"keys": sigil.accounts.list_keys(caller if caller is not None else org)}


@app.delete("/v1/keys/{key_id}")
def revoke_key(key_id: str, caller: str | None = Depends(key_admin)):
    if not sigil.accounts.revoke_key(key_id, caller):
        raise HTTPException(404, "no active key with that id")
    sigil.registry.audit(caller or "admin", "key.revoke", detail={"key_id": key_id})
    return {"revoked": key_id}


@app.get("/v1/usage")
def usage(period: str | None = None, org: str = Depends(org_for)):
    if period and not re.fullmatch(r"\d{4}-\d{2}", period):
        raise HTTPException(400, "period must be YYYY-MM")
    return sigil.accounts.usage(org, period)


@app.get("/v/{content_id}")
def public_record(content_id: str):
    r = sigil.registry.get(content_id)
    if not r:
        raise HTTPException(404, "no record")
    return {k: r[k] for k in ("content_id", "modality", "provider", "system", "system_version",
                              "created_at", "jurisdictions")} | {"ai_generated": True}


@app.get("/v1/evidence")
def evidence(org: str = Depends(org_for)):
    return JSONResponse(sigil.registry.evidence(org))


@app.get("/verify", response_class=HTMLResponse)
@app.get("/", response_class=HTMLResponse)
def verify_page():
    return (Path(__file__).parent / "static" / "verify.html").read_text()

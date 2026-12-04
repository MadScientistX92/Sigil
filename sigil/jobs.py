"""Background jobs for marking large video and audio files.

The synchronous ``/v1/mark/video`` and ``/v1/mark/audio`` endpoints hold the HTTP request open while the server
re-encodes the file (about real time for 720p video) and cap uploads at 25 MB. Jobs take bigger uploads (streamed
to disk, ``SIGIL_JOB_MAX_MB``, default 200), return ``202`` at once, and run in a small worker pool
(``SIGIL_JOB_WORKERS``, default 1, since each job already keeps ffmpeg busy). Clients poll ``GET /v1/jobs/{id}``
and download ``GET /v1/jobs/{id}/result``.

State lives in the same SQLite database as the registry; input and output files live under ``<data>/jobs/<id>/``.
On startup, jobs left ``queued`` or ``running`` by a restart are re-queued (at most ``MAX_ATTEMPTS`` runs in total).
Finished jobs and their files are deleted ``SIGIL_JOB_TTL_HOURS`` (default 24) after they finish.
"""
from __future__ import annotations

import json
import secrets
import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from .core import MarkOptions, Sigil

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, org TEXT, kind TEXT, status TEXT, created_at REAL, started_at REAL, finished_at REAL,
  attempts INTEGER NOT NULL DEFAULT 0, input_bytes INTEGER, options TEXT, content_id TEXT, receipt TEXT,
  media_type TEXT, filename TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS jobs_org ON jobs(org, created_at);
"""

KINDS = ("video", "audio")
MAX_ATTEMPTS = 2
PUBLIC_FIELDS = ("id", "kind", "status", "created_at", "started_at", "finished_at", "input_bytes",
                 "content_id", "error")


class JobRunner:
    def __init__(self, sigil: Sigil, workers: int = 1, ttl_hours: float = 24, clock=time.time):
        self.sigil = sigil
        # Own connection (same database file), every use under self._lock: the shared registry connection is
        # also used by request threads, and interleaved statements on one connection can return nothing.
        self.db = sqlite3.connect(str(sigil.data_dir / "sigil.db"), check_same_thread=False, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.root = sigil.data_dir / "jobs"
        self.ttl = ttl_hours * 3600
        self.clock = clock
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="sigil-job")
        with self._lock:
            self.db.executescript(SCHEMA)
        self._recover()

    # --- submit / query ---------------------------------------------------------------------
    def new_job_dir(self) -> tuple[str, Path]:
        """Reserve an id and a directory for the upload; the caller streams the input to ``dir / 'in'``."""
        jid = "job_" + secrets.token_hex(8)
        d = self.root / jid
        d.mkdir(parents=True)
        return jid, d

    def submit(self, jid: str, org: str, kind: str, opts: MarkOptions) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown job kind {kind!r}")
        size = (self.root / jid / "in").stat().st_size
        with self._lock:
            self.db.execute("INSERT INTO jobs (id, org, kind, status, created_at, input_bytes, options) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (jid, org, kind, "queued", self.clock(), size, json.dumps(asdict(opts))))
            self.db.commit()
        self.sigil.registry.audit(org, "job.submit", detail={"job_id": jid, "kind": kind, "bytes": size})
        self._pool.submit(self._run, jid)
        return self.get(jid, org)

    def _one(self, sql: str, args: tuple = ()):
        with self._lock:
            return self.db.execute(sql, args).fetchone()

    def _all(self, sql: str, args: tuple = ()):
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    def get(self, jid: str, org: str | None = None) -> dict | None:
        """Job status for its own org (``org=None`` skips the org check). Receipt included once done."""
        self.purge_expired()
        row = self._one("SELECT * FROM jobs WHERE id=?", (jid,))
        if row is None or (org is not None and row["org"] != org):
            return None
        out = {k: row[k] for k in PUBLIC_FIELDS}
        if row["receipt"]:
            out["receipt"] = json.loads(row["receipt"])
        if row["finished_at"] and row["status"] in ("done", "failed"):
            out["expires_at"] = row["finished_at"] + self.ttl
        return out

    def list(self, org: str, limit: int = 50) -> list[dict]:
        self.purge_expired()
        rows = self._all("SELECT id FROM jobs WHERE org=? ORDER BY created_at DESC LIMIT ?", (org, limit))
        return [self.get(r["id"]) for r in rows]

    def result(self, jid: str, org: str) -> tuple[Path, str, str] | None:
        """(path, media type, filename) of a finished job's output, or None if not done."""
        row = self._one("SELECT * FROM jobs WHERE id=? AND org=?", (jid, org))
        if row is None or row["status"] != "done":
            return None
        path = self.root / jid / row["filename"]
        return (path, row["media_type"], row["filename"]) if path.exists() else None

    def wait(self, jid: str, timeout: float = 120) -> dict:
        """Block until the job finishes (tests and the CLI)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            j = self.get(jid)
            if j is None or j["status"] in ("done", "failed"):
                return j
            time.sleep(0.05)
        raise TimeoutError(jid)

    def purge_expired(self) -> int:
        cutoff = self.clock() - self.ttl
        rows = self._all("SELECT id FROM jobs WHERE status IN ('done','failed') AND finished_at < ?", (cutoff,))
        for r in rows:
            shutil.rmtree(self.root / r["id"], ignore_errors=True)
        if rows:
            with self._lock:
                self.db.executemany("DELETE FROM jobs WHERE id=?", [(r["id"],) for r in rows])
                self.db.commit()
        return len(rows)

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait, cancel_futures=True)

    # --- worker -----------------------------------------------------------------------------
    def _set(self, jid: str, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self.db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), jid))
            self.db.commit()

    def _run(self, jid: str) -> None:
        row = self._one("SELECT * FROM jobs WHERE id=?", (jid,))
        if row is None or row["status"] not in ("queued", "running"):
            return
        self._set(jid, status="running", started_at=self.clock(), attempts=row["attempts"] + 1)
        d = self.root / jid
        opts = MarkOptions(**json.loads(row["options"]))
        opts.jurisdictions = tuple(opts.jurisdictions)
        try:
            data = (d / "in").read_bytes()
            if row["kind"] == "video":
                out, receipt = self.sigil.mark_video(data, opts)
                media_type, filename = "video/mp4", "marked.mp4"
            else:
                from . import audio
                out, receipt = self.sigil.mark_audio(data, opts)
                fmt = audio.sniff(out) or "WAV"
                media_type = audio.MIME.get(fmt, "audio/wav")
                filename = f"marked.{fmt.lower()}"
            (d / filename).write_bytes(out)
        except Exception as e:  # noqa: BLE001 - any failure is reported on the job, never raised
            msg = str(e) if isinstance(e, ValueError) else f"internal error ({type(e).__name__})"
            self._set(jid, status="failed", finished_at=self.clock(), error=msg)
            (d / "in").unlink(missing_ok=True)
            self.sigil.registry.audit(row["org"], "job.failed", detail={"job_id": jid, "error": msg})
            return
        (d / "in").unlink(missing_ok=True)
        self._set(jid, status="done", finished_at=self.clock(), content_id=receipt.content_id,
                  receipt=json.dumps(receipt.to_dict()), media_type=media_type, filename=filename)
        self.sigil.accounts.meter(row["org"], f"mark.{row['kind']}")
        self.sigil.registry.audit(row["org"], "job.done", receipt.content_id, {"job_id": jid})

    def _recover(self) -> None:
        """Re-queue jobs a restart interrupted; give up on ones that already used their attempts."""
        rows = self._all("SELECT id, attempts FROM jobs WHERE status IN ('queued','running')")
        for r in rows:
            if r["attempts"] >= MAX_ATTEMPTS or not (self.root / r["id"] / "in").exists():
                self._set(r["id"], status="failed", finished_at=self.clock(),
                          error="interrupted by a server restart; submit the file again")
            else:
                self._set(r["id"], status="queued")
                self._pool.submit(self._run, r["id"])

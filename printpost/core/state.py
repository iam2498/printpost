"""Atomic JSON state persistence for dedup, resume progress, job history, and lockouts."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from printpost.core.logging import DATA_DIR
from printpost.core.models import PrintJob

STATE_FILE = DATA_DIR / "state.json"
MAX_DONE_IDS = 2000
MAX_JOBS = 200


class StateStore:
    """Thread-safe persistent state surviving restarts, crashes, and printer outages."""

    def __init__(self, path: Path = STATE_FILE):
        self.path = path
        self._lock = threading.RLock()
        self._done_list: list[str] = []
        self._done_set: set[str] = set()
        self._progress: dict[str, int] = {}
        self._baselined: bool = False
        self._jobs: dict[str, dict] = {}
        self._lockouts: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        self._done_list = list(data.get("done", []))[-MAX_DONE_IDS:]
        self._done_set = set(self._done_list)
        self._progress = dict(data.get("progress", {}))
        self._baselined = bool(data.get("baselined", False))
        self._jobs = dict(data.get("jobs", {}))
        self._lockouts = dict(data.get("lockouts", {}))

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Keep only the newest MAX_JOBS jobs
        if len(self._jobs) > MAX_JOBS:
            ordered = sorted(
                self._jobs.items(),
                key=lambda kv: kv[1].get("updated_at", 0.0),
                reverse=True,
            )[:MAX_JOBS]
            self._jobs = dict(ordered)

        payload = {
            "done": self._done_list[-MAX_DONE_IDS:],
            "progress": self._progress,
            "baselined": self._baselined,
            "jobs": self._jobs,
            "lockouts": self._lockouts,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    @property
    def baselined(self) -> bool:
        with self._lock:
            return self._baselined

    def set_baselined(self) -> None:
        with self._lock:
            if not self._baselined:
                self._baselined = True
                self._save()

    def is_done(self, message_id: str) -> bool:
        with self._lock:
            return message_id in self._done_set

    def mark_done(self, message_id: str) -> None:
        with self._lock:
            if message_id not in self._done_set:
                self._done_list.append(message_id)
                self._done_set.add(message_id)
                if len(self._done_list) > MAX_DONE_IDS:
                    removed = self._done_list.pop(0)
                    self._done_set.discard(removed)
            self._progress.pop(message_id, None)
            self._save()

    def get_progress(self, message_id: str) -> int:
        with self._lock:
            return int(self._progress.get(message_id, 0))

    def set_progress(self, message_id: str, pages_done: int) -> None:
        with self._lock:
            self._progress[message_id] = pages_done
            self._save()

    def upsert_job(self, job: PrintJob) -> None:
        with self._lock:
            job.updated_at = time.time()
            self._jobs[job.job_id] = {
                "job_id": job.job_id,
                "message_id": job.message_id,
                "sender": job.sender,
                "subject": job.subject,
                "received_at": job.received_at,
                "files": job.files,
                "total_pages": job.total_pages,
                "copies": job.copies,
                "status": job.status,
                "backend": job.backend,
                "error": job.error,
                "tries": job.tries,
                "next_try": job.next_try,
                "pages_done": job.pages_done,
                "updated_at": job.updated_at,
            }
            self._save()

    def get_job(self, job_id: str) -> PrintJob | None:
        with self._lock:
            raw = self._jobs.get(job_id)
            return PrintJob(**raw) if raw else None

    def list_jobs(self) -> list[PrintJob]:
        with self._lock:
            items = [PrintJob(**raw) for raw in self._jobs.values()]
        items.sort(key=lambda j: j.received_at or j.updated_at, reverse=True)
        return items

    def pending_jobs(self) -> list[PrintJob]:
        return [j for j in self.list_jobs() if j.status in ("pending", "printing", "failed")]

    def get_lockouts(self) -> dict[str, dict]:
        with self._lock:
            return {k: dict(v) for k, v in self._lockouts.items()}

    def set_lockouts(self, lockouts: dict[str, dict]) -> None:
        with self._lock:
            self._lockouts = {k: dict(v) for k, v in lockouts.items()}
            self._save()

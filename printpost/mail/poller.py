"""Background mail poller with persistent retry, resume-without-duplicates, and sleep/wake."""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
import uuid
from typing import Callable

from printpost.core.config import AppConfig
from printpost.core.models import PrintJob, PrintOptions
from printpost.core.state import StateStore
from printpost.mail.imap_client import AuthError, ImapClient
from printpost.mail.parser import extract_attachments, extract_message_id, mail_age_seconds
from printpost.security.auth import (
    parse_sender,
    parse_subject_command,
    sender_domain,
    sender_is_allowed,
    verify_auth_results,
)
from printpost.security.lockout import LockoutTracker
from printpost.security.validator import PermanentValidationError, validate_attachments

log = logging.getLogger("printpost.poller")

CHECK_EVERY_SEC = 15
BACKOFF_SEC = [30, 60, 120, 300, 600, 900]
IS_WIN = sys.platform == "win32"


class MailPoller(threading.Thread):
    """Polls IMAP, verifies security, and dispatches jobs to PrintManager with backoff retry."""

    def __init__(
        self,
        get_cfg: Callable[[], AppConfig],
        state: StateStore,
        print_manager,
        on_status: Callable[[str, str], None] | None = None,
        on_notify: Callable[[str], None] | None = None,
        client_factory: Callable[[AppConfig], ImapClient] | None = None,
    ):
        super().__init__(daemon=True, name="MailPoller")
        self.get_cfg = get_cfg
        self.state = state
        self.print_manager = print_manager
        self.on_status = on_status or (lambda state_str, msg: None)
        self.on_notify = on_notify or (lambda msg: None)
        self.client_factory = client_factory or (lambda cfg: ImapClient(cfg))

        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.paused = False
        self._lock = threading.Lock()
        self._client: ImapClient | None = None
        self._uid_keys: dict[bytes, str] = {}
        self._reconnect_requested = False
        self._last_error: str = ""
        self._lockout = LockoutTracker(state)
        self.mail_connected = False

    def request_reconnect(self) -> None:
        with self._lock:
            self._reconnect_requested = True
        self.wake_event.set()

    def wake_now(self) -> None:
        self.wake_event.set()

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self.on_status("paused" if paused else "ok", "Paused" if paused else "Running")
        if not paused:
            self.wake_now()

    def retry_job(self, job_id: str) -> None:
        job = self.state.get_job(job_id)
        if not job:
            return
        job.status = "pending"
        job.next_try = 0.0
        job.error = ""
        self.state.upsert_job(job)
        self.wake_now()

    def cancel_job(self, job_id: str) -> None:
        job = self.state.get_job(job_id)
        if not job:
            return
        job.status = "cancelled"
        job.error = "Cancelled by user"
        self.state.upsert_job(job)
        self.state.mark_done(job.message_id)

    def _drop_client(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
        self._uid_keys.clear()
        self.mail_connected = False

    def run(self) -> None:
        log.info("MailPoller started")
        while not self.stop_event.is_set():
            if IS_WIN:
                try:
                    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
                except Exception:
                    pass

            with self._lock:
                if self._reconnect_requested:
                    self._drop_client()
                    self._reconnect_requested = False

            cfg = self.get_cfg()
            wait = CHECK_EVERY_SEC

            if self.paused or not cfg.is_configured():
                wait = 2
            else:
                try:
                    self.run_once(cfg)
                    self.mail_connected = True
                    if self._last_error:
                        log.info("Mail connection recovered")
                        self._last_error = ""
                    has_printer_err = any(
                        j.status == "pending" and j.tries >= 3 for j in self.state.pending_jobs()
                    )
                    if has_printer_err:
                        self.on_status("error", "Printer unreachable (retrying)")
                    else:
                        self.on_status("ok", "Running")
                except AuthError as exc:
                    self._drop_client()
                    self.on_status("error", "Mail login failed")
                    if str(exc) != self._last_error:
                        self.on_notify("Mail login failed. Please check App Password in Settings.")
                    self._last_error = str(exc)
                    wait = 300
                except Exception as exc:
                    self._drop_client()
                    err = f"{type(exc).__name__}: {exc}"
                    if err != self._last_error:
                        log.warning("Poll cycle error (will retry silently): %s", err)
                    self._last_error = err

            self.wake_event.wait(wait)
            self.wake_event.clear()

        self._drop_client()
        log.info("MailPoller stopped")

    def run_once(self, cfg: AppConfig, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if self._client is None:
            self._client = self.client_factory(cfg)
            self._client.connect()
            log.info("Connected to IMAP (%s)", self._client.folder)

        uids = self._client.search_recent_uids(cfg.expire_hours)
        for uid in uids:
            key = self._uid_keys.get(uid)
            if key is None:
                hdr = self._client.fetch_message_id_header(uid)
                key = extract_message_id(hdr, uid.decode(errors="replace"))
                self._uid_keys[uid] = key

            if self.state.is_done(key):
                continue

            existing = self._find_job_by_mid(key)
            if existing and existing.status == "pending" and existing.next_try > now:
                continue

            msg = self._client.fetch_full_message(uid)
            if msg is None:
                continue
            self._handle_message(key, msg, cfg, now)

        if not self.state.baselined:
            self.state.set_baselined()

    def _find_job_by_mid(self, message_id: str) -> PrintJob | None:
        for job in self.state.list_jobs():
            if job.message_id == message_id:
                return job
        return None

    def _handle_message(self, key: str, msg, cfg: AppConfig, now: float) -> None:
        age = mail_age_seconds(msg, now=now)
        if not self.state.baselined and (age is None or age > 600):
            self.state.mark_done(key)
            return

        sender = parse_sender(msg)
        if not sender_is_allowed(sender, cfg.allowed_senders):
            log.warning("Ignored mail from non-allowed sender: %s", sender or "<unknown>")
            self.state.mark_done(key)
            return

        auth_ok, auth_reason = verify_auth_results(msg, sender_domain(sender))
        if not auth_ok:
            log.warning("Ignored mail from %s: %s", sender, auth_reason)
            self.state.mark_done(key)
            return

        if cfg.lockout_enabled and self._lockout.is_locked(sender, now=now):
            log.warning("Ignored mail from locked-out sender: %s", sender)
            self.state.mark_done(key)
            return

        subject = " ".join(str(msg.get("Subject", "")).split())
        pin_ok, copies, pin_reason = parse_subject_command(subject, cfg.pin)
        if not pin_ok:
            log.warning("Rejected mail from %s (%s)", sender, pin_reason)
            if cfg.lockout_enabled and pin_reason == "Invalid PIN":
                if self._lockout.record_failure(sender, now=now):
                    self.on_notify(
                        f"Security: 5 wrong-PIN mails from {sender}. Ignored for 24 hours."
                    )
            self.state.mark_done(key)
            return

        if age is not None and age > cfg.expire_hours * 3600:
            job = self._find_job_by_mid(key)
            if job:
                job.status = "expired"
                job.error = f"Expired after {cfg.expire_hours}h"
                self.state.upsert_job(job)
            self.on_notify(f"Print job from {sender} expired after {cfg.expire_hours} hours.")
            self.state.mark_done(key)
            return

        items = extract_attachments(msg)
        try:
            items = validate_attachments(items, cfg, copies)
        except PermanentValidationError as exc:
            log.warning("Permanent validation error for %s: %s", sender, exc)
            self.on_notify(f"Cannot print mail from {sender}: {exc}")
            job = self._find_job_by_mid(key) or PrintJob(
                job_id=uuid.uuid4().hex[:12],
                message_id=key,
                sender=sender,
                subject=subject,
                received_at=now - (age or 0.0),
            )
            job.status = "failed"
            job.error = str(exc)
            job.copies = copies
            self.state.upsert_job(job)
            self.state.mark_done(key)
            return

        job = self._find_job_by_mid(key)
        if job is None:
            job = PrintJob(
                job_id=uuid.uuid4().hex[:12],
                message_id=key,
                sender=sender,
                subject=subject,
                received_at=now - (age or 0.0),
                files=[{"name": it.filename, "pages": it.pages} for it in items],
                total_pages=sum(it.pages for it in items),
                copies=copies,
            )
        job.status = "printing"
        job.pages_done = self.state.get_progress(key)
        self.state.upsert_job(job)

        options = PrintOptions(
            paper_size=cfg.paper_size,
            color=cfg.color,
            duplex=cfg.duplex,
            copies=copies,
            dpi=cfg.ipp_dpi,
            ipp_scaling=cfg.ipp_scaling,
        )

        def on_unit_done(done_count: int) -> None:
            self.state.set_progress(key, done_count)
            job.pages_done = done_count
            self.state.upsert_job(job)

        try:
            result = self.print_manager.print_job(
                cfg=cfg,
                items=items,
                options=options,
                already_done=job.pages_done,
                on_unit_done=on_unit_done,
            )
            if not result.success:
                raise RuntimeError(result.message or "All print backends failed")
            job.status = "printed"
            job.backend = result.backend
            job.error = ""
            self.state.upsert_job(job)
            self.state.mark_done(key)
            log.info("Printed job %s via %s (%s)", job.job_id, result.backend, sender)
        except PermanentValidationError as exc:
            job.status = "failed"
            job.error = str(exc)
            self.state.upsert_job(job)
            self.state.mark_done(key)
            self.on_notify(f"Cannot print mail from {sender}: {exc}")
        except Exception as exc:
            job.tries += 1
            delay = BACKOFF_SEC[min(job.tries - 1, len(BACKOFF_SEC) - 1)]
            job.status = "pending"
            job.next_try = now + delay
            job.error = str(exc)
            self.state.upsert_job(job)
            log.warning("Print failed (try %d, retry in %ds): %s", job.tries, delay, exc)
            if job.tries == 3:
                self.on_notify("Printer unreachable. Check printer power/Wi-Fi; job will keep retrying.")

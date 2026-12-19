"""Unit tests for MailPoller using a fake IMAP server: baseline, retry, resume without duplicates."""
from __future__ import annotations

import datetime
import io
from email.message import EmailMessage

from PIL import Image

from printpost.core.config import AppConfig
from printpost.core.models import BackendResult
from printpost.core.state import StateStore
from printpost.mail.imap_client import ImapClient
from printpost.mail.poller import MailPoller


class FakeIMAP:
    def __init__(self, messages: dict[bytes, bytes]):
        self.messages = messages
        self.selected = False

    def login(self, user, pw):
        return ("OK", [b"Logged in"])

    def list(self):
        return ("OK", [b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"'])

    def select(self, folder, readonly=True):
        self.selected = True
        return ("OK", [b"1"])

    def uid(self, cmd, *args):
        if cmd == "search":
            return ("OK", [b" ".join(self.messages.keys())])
        if cmd == "fetch":
            uid = args[0]
            raw = self.messages[uid]
            return ("OK", [(b"1 (BODY[] {10})", raw), b")"])
        return ("NO", [])

    def shutdown(self):
        pass


def _make_mail(mid: str, sender: str, subject: str, age_sec: int = 10, pages: int = 2) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["Subject"] = subject
    msg["Message-ID"] = mid
    msg["Authentication-Results"] = f"mx.google.com; dkim=pass header.d={sender.split('@')[1]}"
    dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age_sec)
    msg["Date"] = dt.strftime("%a, %d %b %Y %H:%M:%S +0000")
    msg.set_content("Print this")
    for i in range(pages):
        buf = io.BytesIO()
        Image.new("RGB", (20, 20), "white").save(buf, "PNG")
        msg.add_attachment(buf.getvalue(), maintype="image", subtype="png", filename=f"p{i}.png")
    return msg.as_bytes()


class FlakyPrintManager:
    """Fails after printing 1st unit on first attempt, then succeeds on resume."""

    def __init__(self):
        self.attempts = 0
        self.printed_units: list[int] = []

    def print_job(self, cfg, items, options, already_done=0, on_unit_done=None):
        self.attempts += 1
        total_units = sum(it.pages for it in items) * options.copies
        for idx in range(already_done, total_units):
            if self.attempts == 1 and idx == 1:
                raise RuntimeError("Printer went offline mid-job")
            self.printed_units.append(idx)
            if on_unit_done:
                on_unit_done(idx + 1)
        return BackendResult(success=True, backend="gdi", message="OK")


def test_poller_baseline_and_resume_without_duplicates(tmp_path):
    cfg = AppConfig(
        email="shop@gmail.com",
        app_password="abcd",
        printer_name="OfficePrinter",
        allowed_senders=["boss@company.com"],
        pin="4821",
    )
    state = StateStore(tmp_path / "state.json")

    old_mail = _make_mail("<old@1>", "boss@company.com", "PRINT 4821", age_sec=3600, pages=1)
    new_mail = _make_mail("<new@2>", "boss@company.com", "PRINT 4821", age_sec=10, pages=2)
    fake_imap = FakeIMAP({b"1": old_mail, b"2": new_mail})

    pm = FlakyPrintManager()
    poller = MailPoller(
        get_cfg=lambda: cfg,
        state=state,
        print_manager=pm,
        client_factory=lambda c: ImapClient(c, imap_factory=lambda h, p: fake_imap),
    )

    import time
    now = time.time()
    # 1st run: old_mail skipped by baseline; new_mail prints unit 0 then fails on unit 1
    poller.run_once(cfg, now=now)
    assert state.is_done("<old@1>")
    assert not state.is_done("<new@2>")
    assert pm.printed_units == [0]
    assert state.get_progress("<new@2>") == 1

    # Immediate re-poll before backoff expires should NOT retry yet
    poller.run_once(cfg, now=now + 5)
    assert pm.attempts == 1

    # After 30s backoff, retries and resumes from unit 1 (no duplicate unit 0!)
    poller.run_once(cfg, now=now + 31)
    assert state.is_done("<new@2>")
    assert pm.printed_units == [0, 1]
    jobs = state.list_jobs()
    assert jobs[0].status == "printed"
    assert jobs[0].backend == "gdi"

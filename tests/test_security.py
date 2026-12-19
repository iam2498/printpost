"""Unit tests for security: auth, PIN, lockout, DPAPI, and attachment validation."""
from __future__ import annotations

import io
from email.message import EmailMessage

import pytest
from PIL import Image

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem
from printpost.core.state import StateStore
from printpost.security.auth import (
    parse_sender,
    parse_subject_command,
    sender_is_allowed,
    verify_auth_results,
)
from printpost.security.dpapi import protect_str, unprotect_str
from printpost.security.lockout import LockoutTracker
from printpost.security.validator import PermanentValidationError, validate_attachments


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buf, "PNG")
    return buf.getvalue()


def test_dpapi_roundtrip():
    secret = "abcd-efgh-ijkl-mnop"
    blob = protect_str(secret)
    assert blob != secret
    assert unprotect_str(blob) == secret
    assert unprotect_str("") == ""


def test_sender_allowlist():
    allowed = ["Alice@Example.com", "*@office.in"]
    assert sender_is_allowed("alice@example.com", allowed)
    assert sender_is_allowed("bob@office.in", allowed)
    assert not sender_is_allowed("eve@evil.com", allowed)
    assert not sender_is_allowed("alice@example.com", [])


def test_authentication_results():
    msg = EmailMessage()
    msg["From"] = "Boss <boss@company.com>"
    msg["Authentication-Results"] = (
        "mx.google.com; dkim=pass header.i=@company.com header.s=s1; "
        "spf=pass (google.com: domain of boss@company.com designates 1.2.3.4 as permitted sender) "
        "smtp.mailfrom=boss@company.com"
    )
    sender = parse_sender(msg)
    assert sender == "boss@company.com"
    ok, reason = verify_auth_results(msg, "company.com")
    assert ok, reason

    # Spoofed domain
    spoof = EmailMessage()
    spoof["From"] = "boss@company.com"
    spoof["Authentication-Results"] = "mx.google.com; dkim=pass header.d=attacker.xyz; spf=fail"
    ok2, _ = verify_auth_results(spoof, "company.com")
    assert not ok2

    # Missing header
    no_hdr = EmailMessage()
    no_hdr["From"] = "boss@company.com"
    ok3, _ = verify_auth_results(no_hdr, "company.com")
    assert not ok3


def test_subject_pin_and_copies():
    ok, copies, _ = parse_subject_command("PRINT 4821 copies=3", "4821")
    assert ok and copies == 3

    ok, copies, _ = parse_subject_command("print 4821", "4821")
    assert ok and copies == 1

    ok, _, _ = parse_subject_command("PRINT 9999 copies=1", "4821")
    assert not ok

    ok, _, _ = parse_subject_command("Re: PRINT 4821", "4821")
    assert not ok


def test_lockout_tracker(tmp_path):
    state = StateStore(tmp_path / "state.json")
    tracker = LockoutTracker(state, max_attempts=5, window_seconds=3600, lockout_seconds=86400)
    sender = "attacker@example.com"
    t0 = 1_000_000.0
    for i in range(4):
        assert not tracker.record_failure(sender, now=t0 + i)
        assert not tracker.is_locked(sender, now=t0 + i)
    assert tracker.record_failure(sender, now=t0 + 10)
    assert tracker.is_locked(sender, now=t0 + 100)
    assert not tracker.is_locked(sender, now=t0 + 86411)


def test_validator_rejects_bad_files_and_limits():
    cfg = AppConfig(max_pages=2, max_copies=2, max_file_mb=1, max_files_per_mail=2)
    png = _make_png_bytes()

    # Valid
    items = validate_attachments([AttachmentItem("a.png", ".png", png)], cfg, copies=2)
    assert items[0].pages == 1

    # Exceeds max_pages (2 pages * 2 copies = 4 > 2)
    with pytest.raises(PermanentValidationError):
        validate_attachments(
            [AttachmentItem("a.png", ".png", png), AttachmentItem("b.png", ".png", png)],
            cfg,
            copies=2,
        )

    # Dangerous extension
    with pytest.raises(PermanentValidationError):
        validate_attachments([AttachmentItem("run.exe", ".exe", b"MZ")], cfg, copies=1)

    # Corrupt PDF
    with pytest.raises(PermanentValidationError):
        validate_attachments([AttachmentItem("bad.pdf", ".pdf", b"%PDF-corrupt")], cfg, copies=1)

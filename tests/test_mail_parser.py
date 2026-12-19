"""Unit tests for email parsing, Hindi/Gujarati filenames, and inline image skipping."""
from __future__ import annotations

from email.message import EmailMessage

from printpost.mail.parser import extract_attachments, extract_message_id, mail_age_seconds


def test_hindi_gujarati_filenames_and_inline_skip():
    msg = EmailMessage()
    msg["From"] = "user@example.com"
    msg["Subject"] = "PRINT 1234 copies=1"
    msg["Message-ID"] = "<abc123@example.com>"
    msg["Date"] = "Sat, 19 Dec 2026 09:00:00 +0000"
    msg.set_content("Please print")
    msg.add_alternative("<html><body><img src='cid:sig1'/></body></html>", subtype="html")

    # Inline signature image with Content-ID should be skipped
    msg.get_payload()[1].add_related(
        b"\x89PNG\r\n\x1a\n", maintype="image", subtype="png", cid="sig1", filename="logo.png"
    )
    # Real attachments with Hindi & Gujarati names
    msg.add_attachment(
        b"%PDF-1.4", maintype="application", subtype="pdf", filename="रसीद_बिल.pdf"
    )
    msg.add_attachment(
        b"\xff\xd8\xff", maintype="image", subtype="jpeg", filename="ફોટો.jpg"
    )

    items = extract_attachments(msg)
    names = [it.filename for it in items]
    assert names == ["रसीद_बिल.pdf", "ફોટો.jpg"]
    assert extract_message_id(msg, "1") == "<abc123@example.com>"
    assert mail_age_seconds(msg) is not None


def test_missing_date_returns_none():
    msg = EmailMessage()
    assert mail_age_seconds(msg) is None

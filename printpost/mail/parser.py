"""Safe email subject, date, and attachment parsing."""
from __future__ import annotations

import datetime
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path

from printpost.core.models import AttachmentItem

TYPE_TO_EXT = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/gif": ".gif",
    "image/tiff": ".tif",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


def mail_age_seconds(msg: Message, now: float | None = None) -> float | None:
    """Returns age of the email in seconds, or None if Date header is missing/invalid."""
    raw_date = msg.get("Date")
    if not raw_date:
        return None
    try:
        dt = parsedate_to_datetime(str(raw_date))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        now_dt = (
            datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc)
            if now is not None
            else datetime.datetime.now(datetime.timezone.utc)
        )
        return max(0.0, (now_dt - dt).total_seconds())
    except Exception:
        return None


def extract_message_id(msg: Message, fallback_uid: str) -> str:
    mid = "".join(str(msg.get("Message-ID", "")).split())
    return mid if mid else f"uid:{fallback_uid}"


def _walk_parts(part: Message, in_related: bool = False):
    if part.is_multipart():
        child_related = in_related or (part.get_content_type() or "").lower() == "multipart/related"
        for sub in part.get_payload() or []:
            yield from _walk_parts(sub, child_related)
    else:
        yield part, in_related


def extract_attachments(msg: Message) -> list[AttachmentItem]:
    """Extracts printable attachment parts, skipping HTML inline signature images."""
    items: list[AttachmentItem] = []
    for part, in_related in _walk_parts(msg):
        ctype = (part.get_content_type() or "").lower()
        if ctype.startswith("text/"):
            continue

        disp = (part.get_content_disposition() or "").lower()
        content_id = part.get("Content-ID")
        name = (part.get_filename() or "").strip()

        # Skip inline images embedded in HTML bodies (e.g. email signatures)
        if in_related and content_id and ctype.startswith("image/"):
            continue
        if disp == "inline" and content_id and ctype.startswith("image/"):
            continue

        suffix = Path(name).suffix.lower() if name else ""
        if not suffix:
            suffix = TYPE_TO_EXT.get(ctype, "")
        if not suffix:
            continue

        data = part.get_payload(decode=True)
        if data is None:
            data = b""
        filename = name or f"attachment{suffix}"
        items.append(AttachmentItem(filename=filename, suffix=suffix, data=data))
    return items

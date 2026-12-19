"""Persistent read-only IMAP client for Gmail and generic IMAP servers."""
from __future__ import annotations

import datetime
import email
import imaplib
import re
from email import policy
from email.message import Message

from printpost.core.config import AppConfig


class AuthError(Exception):
    """Raised when IMAP login fails due to bad credentials or revoked App Password."""


class ImapError(RuntimeError):
    """Raised on transient IMAP protocol or network errors."""


def find_all_mail_folder(imap: imaplib.IMAP4) -> str:
    """Finds Gmail's All Mail folder via the \\All attribute (language-independent)."""
    try:
        typ, lines = imap.list()
        if typ != "OK":
            return "INBOX"
        for line in lines or []:
            if not isinstance(line, bytes):
                continue
            text = line.decode("utf-8", "replace")
            if "\\All" in text:
                found = re.search(r'(?:"[^"]*"|NIL)\s+(.+)$', text)
                if found:
                    name = found.group(1).strip()
                    return name if name.startswith('"') else f'"{name}"'
    except Exception:
        pass
    return "INBOX"


class ImapClient:
    """Manages a single persistent read-only IMAP4_SSL connection."""

    def __init__(self, cfg: AppConfig, imap_factory=None):
        self.cfg = cfg
        self._imap_factory = imap_factory
        self.imap: imaplib.IMAP4 | None = None
        self.folder: str = "INBOX"

    def connect(self) -> None:
        host = "imap.gmail.com" if self.cfg.mailbox_type == "gmail" else self.cfg.imap_host.strip()
        port = 993 if self.cfg.mailbox_type == "gmail" else int(self.cfg.imap_port)
        if not host:
            raise ImapError("IMAP host is not configured")

        if self._imap_factory is not None:
            imap = self._imap_factory(host, port)
        else:
            imap = imaplib.IMAP4_SSL(host, port, timeout=25)

        try:
            imap.login(self.cfg.email.strip(), self.cfg.app_password)
        except imaplib.IMAP4.error as exc:
            text = str(exc)
            try:
                imap.shutdown()
            except Exception:
                pass
            if re.search(
                r"AUTHENTICATIONFAILED|Invalid credentials|Application-specific|WEBLOGIN",
                text,
                re.IGNORECASE,
            ):
                raise AuthError(text) from exc
            raise ImapError(text) from exc

        self.imap = imap
        self.folder = find_all_mail_folder(imap) if self.cfg.mailbox_type == "gmail" else "INBOX"

    def close(self) -> None:
        if self.imap is not None:
            try:
                self.imap.shutdown()
            except Exception:
                pass
            self.imap = None

    def ensure_connected(self) -> imaplib.IMAP4:
        if self.imap is None:
            self.connect()
        assert self.imap is not None
        return self.imap

    def search_recent_uids(self, expire_hours: int) -> list[bytes]:
        imap = self.ensure_connected()
        typ, _ = imap.select(self.folder, readonly=True)
        if typ != "OK":
            raise ImapError(f"Could not select folder {self.folder}")

        days = max(2, int(expire_hours) // 24 + 2)
        if self.cfg.mailbox_type == "gmail":
            typ, found = imap.uid("search", None, "X-GM-RAW", f'"subject:PRINT newer_than:{days}d"')
        else:
            since_dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
            since_str = since_dt.strftime("%d-%b-%Y")
            typ, found = imap.uid("search", None, f'(SINCE "{since_str}" SUBJECT "PRINT")')

        if typ != "OK":
            raise ImapError(f"IMAP search failed: {found}")
        return found[0].split() if found and found[0] else []

    def fetch_message_id_header(self, uid: bytes) -> Message:
        imap = self.ensure_connected()
        typ, data = imap.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
        if typ != "OK" or not data or not isinstance(data[0], tuple):
            return Message()
        return email.message_from_bytes(data[0][1])

    def fetch_full_message(self, uid: bytes) -> Message | None:
        imap = self.ensure_connected()
        typ, data = imap.uid("fetch", uid, "(BODY.PEEK[])")
        if typ != "OK" or not data or not isinstance(data[0], tuple):
            return None
        return email.message_from_bytes(data[0][1], policy=policy.default)


def test_imap_login(cfg: AppConfig) -> tuple[bool, str]:
    """Tests IMAP credentials and folder discovery for the Wizard/Settings UI."""
    client = ImapClient(cfg)
    try:
        client.connect()
        folder = client.folder
        try:
            client.imap.logout()  # type: ignore[union-attr]
        except Exception:
            pass
        return True, f"Login successful (folder: {folder})"
    except AuthError:
        return False, "Login failed: check Email, App Password, and IMAP enabled in Gmail."
    except Exception as exc:
        return False, f"Connection failed: {exc}"
    finally:
        client.close()

"""Email authentication, sender allowlist, and constant-time PIN verification."""
from __future__ import annotations

import hmac
import re
from email.message import Message
from email.utils import parseaddr

# Matches "PRINT <pin>" with optional "copies=<n>" (case-insensitive)
SUBJECT_CMD_RE = re.compile(
    r"^\s*PRINT\s+(?P<pin>\S+)(?:\s+copies=(?P<copies>\d+))?\s*$",
    re.IGNORECASE,
)

AUTH_CLAUSE_RE = re.compile(r"(dkim|spf)=([a-z0-9_-]+)([^;]*)", re.IGNORECASE)
DOMAIN_HINT_RE = re.compile(
    r"(?:header\.d|header\.from|smtp\.mailfrom)\s*=\s*(?:[^\s;@]+@)?([a-z0-9.-]+)",
    re.IGNORECASE,
)


def parse_sender(msg: Message) -> str:
    """Extracts normalized lowercase email address from From header."""
    _, addr = parseaddr(str(msg.get("From", "")))
    return addr.strip().lower()


def sender_domain(sender: str) -> str:
    return sender.split("@", 1)[1].lower() if "@" in sender else ""


def sender_is_allowed(sender: str, allowed_senders: list[str]) -> bool:
    """Checks sender against allowlist (exact email or *@domain wildcard)."""
    if not sender or not allowed_senders:
        return False
    s_dom = sender_domain(sender)
    for entry in allowed_senders:
        pat = entry.strip().lower()
        if not pat:
            continue
        if pat.startswith("*@") and s_dom and s_dom == pat[2:]:
            return True
        if sender == pat:
            return True
    return False


def _domain_matches(found_domain: str, expected_domain: str) -> bool:
    found_domain = found_domain.lower().strip(".")
    expected_domain = expected_domain.lower().strip(".")
    if not found_domain or not expected_domain:
        return False
    return found_domain == expected_domain or found_domain.endswith("." + expected_domain)


def verify_auth_results(msg: Message, expected_domain: str) -> tuple[bool, str]:
    """Checks Authentication-Results for dkim=pass or spf=pass aligned with sender domain."""
    headers = msg.get_all("Authentication-Results", [])
    if not headers:
        return False, "Missing Authentication-Results header"

    for raw in headers:
        text = " ".join(str(raw).split())
        for match in AUTH_CLAUSE_RE.finditer(text):
            mech = match.group(1).lower()
            result = match.group(2).lower()
            details = match.group(3) or ""
            if result != "pass":
                continue
            hints = DOMAIN_HINT_RE.findall(details)
            if not hints:
                # Some providers emit "spf=pass (google.com: domain of user@example.com ...)"
                if expected_domain and expected_domain.lower() in details.lower():
                    return True, f"{mech}=pass"
                continue
            if any(_domain_matches(h, expected_domain) for h in hints):
                return True, f"{mech}=pass"

    return False, f"No dkim=pass or spf=pass for domain {expected_domain}"


def parse_subject_command(subject: str, expected_pin: str) -> tuple[bool, int, str]:
    """Parses 'PRINT <PIN> [copies=N]' and verifies PIN in constant time."""
    normalized = " ".join((subject or "").split())
    match = SUBJECT_CMD_RE.fullmatch(normalized)
    if not match:
        return False, 1, "Subject does not match 'PRINT <PIN> copies=N'"

    given_pin = match.group("pin")
    if not expected_pin or not hmac.compare_digest(
        given_pin.encode("utf-8"), expected_pin.encode("utf-8")
    ):
        return False, 1, "Invalid PIN"

    copies_raw = match.group("copies")
    copies = int(copies_raw) if copies_raw is not None else 1
    if copies < 1:
        return False, 1, "Copies must be >= 1"

    return True, copies, "OK"

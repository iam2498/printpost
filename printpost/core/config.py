"""Application configuration management with DPAPI-encrypted secrets."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from printpost.core.logging import DATA_DIR, update_log_secrets
from printpost.security.dpapi import protect_str, unprotect_str

log = logging.getLogger("printpost.config")

CONFIG_FILE = DATA_DIR / "config.json"

DEFAULT_ALLOWED_TYPES = [".pdf", ".jpg", ".jpeg", ".png", ".webp"]


@dataclass
class AppConfig:
    # Mailbox
    mailbox_type: str = "gmail"          # "gmail" or "imap"
    email: str = ""
    app_password: str = ""               # stored encrypted as app_password_enc
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993

    # Printer
    printer_name: str = ""
    printer_backends: dict[str, str] = field(default_factory=dict)
    printer_ip: str = ""                 # optional manual IP override

    # Security
    allowed_senders: list[str] = field(default_factory=list)
    pin: str = ""                        # stored encrypted as pin_enc
    max_pages: int = 10
    max_copies: int = 5
    max_file_mb: int = 15
    max_files_per_mail: int = 5
    lockout_enabled: bool = True

    # Rules
    allowed_types: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_TYPES))
    allow_docx: bool = False
    paper_size: str = "a4"               # "a4", "letter", "auto"
    color: bool = False                  # False = grayscale, True = colour
    duplex: str = "none"                 # "none", "long", "short"
    expire_hours: int = 24
    ipp_dpi: int = 300
    ipp_scaling: str = "none"
    start_with_windows: bool = True

    def is_configured(self) -> bool:
        return bool(self.email.strip() and self.app_password and self.pin.strip() and self.printer_name.strip())

    def preferred_backend_for(self, printer_name: str | None = None) -> str:
        target = printer_name or self.printer_name
        return self.printer_backends.get(target, "")


def load_config(path: Path = CONFIG_FILE) -> AppConfig:
    cfg = AppConfig()
    if not path.exists():
        return cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("Could not read config.json (%s); using defaults", exc)
        return cfg

    for key, val in data.items():
        if key in ("app_password", "app_password_enc", "pin", "pin_enc"):
            continue
        if hasattr(cfg, key):
            setattr(cfg, key, val)

    for plain_key, enc_key in (("app_password", "app_password_enc"), ("pin", "pin_enc")):
        blob = data.get(enc_key, "")
        if blob:
            try:
                setattr(cfg, plain_key, unprotect_str(blob))
            except Exception:
                log.warning("Could not decrypt %s (different Windows user?); clearing field", plain_key)
                setattr(cfg, plain_key, "")

    update_log_secrets(cfg.app_password, cfg.pin)
    return cfg


def save_config(cfg: AppConfig, path: Path = CONFIG_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = asdict(cfg)
    app_pw = raw.pop("app_password", "")
    pin = raw.pop("pin", "")
    raw["app_password_enc"] = protect_str(app_pw)
    raw["pin_enc"] = protect_str(pin)

    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    update_log_secrets(app_pw, pin)


def redact_config(cfg: AppConfig) -> dict:
    data = asdict(cfg)
    data["app_password"] = "***" if cfg.app_password else ""
    data["pin"] = "***" if cfg.pin else ""
    return data

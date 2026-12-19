"""Shared data models for PrintPost."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class PrintOptions:
    paper_size: str = "a4"      # "a4", "letter", "auto"
    color: bool = False         # False = grayscale, True = colour
    duplex: str = "none"        # "none", "long", "short"
    copies: int = 1
    dpi: int = 300
    ipp_scaling: str = "none"


@dataclass
class BackendResult:
    success: bool
    backend: str
    message: str = ""


@dataclass
class AttachmentItem:
    filename: str
    suffix: str
    data: bytes
    pages: int = 1


@dataclass
class PrinterProfile:
    name: str
    port: str = ""
    is_default: bool = False
    preferred_backend: str = ""


@dataclass
class PrintJob:
    job_id: str
    message_id: str
    sender: str
    subject: str
    received_at: float
    files: list[dict] = field(default_factory=list)
    total_pages: int = 0
    copies: int = 1
    status: str = "pending"     # pending, printing, printed, failed, cancelled, expired
    backend: str = ""
    error: str = ""
    tries: int = 0
    next_try: float = 0.0
    pages_done: int = 0
    updated_at: float = 0.0

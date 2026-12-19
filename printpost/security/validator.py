"""Untrusted attachment validation, PDF integrity/encryption check, and limits."""
from __future__ import annotations

import io

import pypdfium2 as pdfium
from PIL import Image

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem

DANGEROUS_EXTS = {
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".msi",
    ".scr", ".com", ".dll", ".hta", ".docm", ".xlsm", ".pptm", ".zip", ".rar",
}


class PermanentValidationError(Exception):
    """Raised when an attachment or job violates policy and must not be retried."""


def allowed_extensions(cfg: AppConfig) -> set[str]:
    exts = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in cfg.allowed_types}
    if ".jpg" in exts:
        exts.add(".jpeg")
    if ".tif" in exts:
        exts.add(".tiff")
    if cfg.allow_docx:
        exts.add(".docx")
    return exts - DANGEROUS_EXTS


def count_pdf_pages(data: bytes) -> int:
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as exc:
        raise PermanentValidationError(
            f"PDF could not be opened (corrupt or password-protected): {exc}"
        ) from exc
    try:
        pages = len(pdf)
        if pages < 1:
            raise PermanentValidationError("PDF has 0 pages")
        return pages
    finally:
        pdf.close()


def verify_image_bytes(data: bytes) -> None:
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
    except Exception as exc:
        raise PermanentValidationError(f"Image is corrupt or unreadable: {exc}") from exc


def validate_attachments(
    items: list[AttachmentItem],
    cfg: AppConfig,
    copies: int,
) -> list[AttachmentItem]:
    """Validates file count, types, sizes, integrity, and page/copy limits."""
    if copies > cfg.max_copies:
        raise PermanentValidationError(
            f"Requested {copies} copies exceeds limit of {cfg.max_copies}"
        )
    if not items:
        raise PermanentValidationError("No printable attachments found")
    if len(items) > cfg.max_files_per_mail:
        raise PermanentValidationError(
            f"{len(items)} files exceeds max_files_per_mail ({cfg.max_files_per_mail})"
        )

    allowed = allowed_extensions(cfg)
    max_bytes = cfg.max_file_mb * 1024 * 1024
    total_pages = 0

    for item in items:
        ext = item.suffix.lower()
        if ext in DANGEROUS_EXTS or ext not in allowed:
            raise PermanentValidationError(f"File type '{ext}' is not allowed ({item.filename})")
        if len(item.data) == 0:
            raise PermanentValidationError(f"Attachment '{item.filename}' is empty")
        if len(item.data) > max_bytes:
            raise PermanentValidationError(
                f"Attachment '{item.filename}' exceeds {cfg.max_file_mb} MB limit"
            )

        if ext == ".pdf":
            item.pages = count_pdf_pages(item.data)
        elif ext == ".docx":
            # DOCX requires external conversion only if enabled; count as 1 unit here
            item.pages = 1
        else:
            verify_image_bytes(item.data)
            item.pages = 1
        total_pages += item.pages

    if total_pages * copies > cfg.max_pages:
        raise PermanentValidationError(
            f"Total {total_pages} page(s) x {copies} copies = {total_pages * copies}, "
            f"exceeds max_pages ({cfg.max_pages})"
        )
    return items

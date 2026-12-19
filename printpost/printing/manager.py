"""Strategy-based PrintManager with per-printer preference and ordered fallback."""
from __future__ import annotations

import logging
from typing import Callable

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem, BackendResult, PrintOptions
from printpost.printing.base import PrintBackend
from printpost.printing.gdi import GDIBackend
from printpost.printing.ipp import IPPBackend
from printpost.printing.renderer import build_calibration_pdf
from printpost.printing.spooler import SpoolerRawBackend
from printpost.printing.sumatrapdf import SumatraPDFBackend
from printpost.security.validator import PermanentValidationError

log = logging.getLogger("printpost.printing.manager")


class PrintManager:
    """Selects the printer's remembered backend first, then falls back in order."""

    def __init__(self, backends: list[PrintBackend] | None = None):
        self.backends: list[PrintBackend] = backends or [
            SumatraPDFBackend(),
            GDIBackend(),
            IPPBackend(),
            SpoolerRawBackend(),
        ]

    def ordered_backends(self, cfg: AppConfig, printer_name: str) -> list[PrintBackend]:
        preferred = cfg.preferred_backend_for(printer_name)
        if not preferred:
            return list(self.backends)
        first = [b for b in self.backends if b.name == preferred]
        rest = [b for b in self.backends if b.name != preferred]
        return first + rest

    def get_backend(self, name: str) -> PrintBackend | None:
        for b in self.backends:
            if b.name == name:
                return b
        return None

    def print_job(
        self,
        cfg: AppConfig,
        items: list[AttachmentItem],
        options: PrintOptions,
        already_done: int = 0,
        on_unit_done: Callable[[int], None] | None = None,
    ) -> BackendResult:
        printer_name = cfg.printer_name.strip()
        if not printer_name:
            return BackendResult(False, "", "No printer selected")

        errors: list[str] = []
        for backend in self.ordered_backends(cfg, printer_name):
            if not backend.is_available(cfg, printer_name):
                errors.append(f"{backend.name}: unavailable")
                continue
            try:
                res = backend.print_items(
                    cfg=cfg,
                    printer_name=printer_name,
                    items=items,
                    options=options,
                    already_done=already_done,
                    on_unit_done=on_unit_done,
                )
                if res.success:
                    return res
                errors.append(f"{backend.name}: {res.message}")
                log.warning("Backend %s failed for %s: %s", backend.name, printer_name, res.message)
            except PermanentValidationError:
                raise
            except Exception as exc:
                errors.append(f"{backend.name}: {exc}")
                log.warning("Backend %s raised error for %s: %s", backend.name, printer_name, exc)

        return BackendResult(False, "", " | ".join(errors))

    def print_calibration_page(
        self,
        cfg: AppConfig,
        printer_name: str,
        backend_name: str | None = None,
    ) -> BackendResult:
        """Prints the 10cm/5cm calibration page using a specific backend or ordered fallback."""
        label = backend_name or cfg.preferred_backend_for(printer_name) or "auto"
        pdf_bytes = build_calibration_pdf(printer_name, label)
        item = AttachmentItem(filename="PrintPost_Calibration.pdf", suffix=".pdf", data=pdf_bytes, pages=1)
        options = PrintOptions(paper_size="a4", color=False, duplex="none", copies=1, dpi=300)

        if backend_name:
            backend = self.get_backend(backend_name)
            if not backend or not backend.is_available(cfg, printer_name):
                return BackendResult(False, backend_name, f"{backend_name} is not available for {printer_name}")
            try:
                return backend.print_items(cfg, printer_name, [item], options)
            except Exception as exc:
                return BackendResult(False, backend_name, str(exc))

        temp_cfg = AppConfig(**{**cfg.__dict__, "printer_name": printer_name})
        return self.print_job(temp_cfg, [item], options)

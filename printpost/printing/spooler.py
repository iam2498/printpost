"""Backend D: Windows spooler raw fallback (for PDF-capable/raw queues)."""
from __future__ import annotations

import sys

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem, BackendResult, PrintOptions
from printpost.printing.base import PrintBackend, TransientPrintError
from printpost.printing.renderer import image_bytes_to_pdf_bytes

try:
    import win32print
except Exception:  # pragma: no cover
    win32print = None


class SpoolerRawBackend(PrintBackend):
    name = "spooler"
    display_name = "Windows Spooler (RAW Fallback)"

    def is_available(self, cfg: AppConfig, printer_name: str) -> bool:
        return sys.platform == "win32" and win32print is not None and bool(printer_name)

    def print_unit(
        self,
        cfg: AppConfig,
        printer_name: str,
        item: AttachmentItem,
        page_index: int | None,
        options: PrintOptions,
    ) -> BackendResult:
        if not self.is_available(cfg, printer_name):
            return BackendResult(False, self.name, "win32print unavailable")

        # Raw spooler sends full PDF/image-converted-to-PDF once per copy
        payload = item.data if item.suffix == ".pdf" else image_bytes_to_pdf_bytes(item.data, options)
        try:
            handle = win32print.OpenPrinter(printer_name)
            try:
                win32print.StartDocPrinter(handle, 1, (item.filename[:64], None, "RAW"))
                try:
                    win32print.StartPagePrinter(handle)
                    win32print.WritePrinter(handle, payload)
                    win32print.EndPagePrinter(handle)
                finally:
                    win32print.EndDocPrinter(handle)
            finally:
                win32print.ClosePrinter(handle)
            return BackendResult(True, self.name, "Sent to Windows spooler (RAW)")
        except Exception as exc:
            raise TransientPrintError(f"Spooler RAW failed: {exc}") from exc

    def print_items(
        self,
        cfg: AppConfig,
        printer_name: str,
        items: list[AttachmentItem],
        options: PrintOptions,
        already_done: int = 0,
        on_unit_done=None,
    ) -> BackendResult:
        # RAW sends the entire PDF per copy rather than single pages
        total_units = sum(it.pages for it in items)
        counter = 0
        for _ in range(options.copies):
            for item in items:
                if counter + item.pages <= already_done:
                    counter += item.pages
                    continue
                res = self.print_unit(cfg, printer_name, item, None, options)
                if not res.success:
                    return res
                counter += item.pages
                if on_unit_done:
                    on_unit_done(min(counter, total_units * options.copies))
        return BackendResult(True, self.name, "Sent to Windows spooler (RAW)")

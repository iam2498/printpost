"""Print backend interface and Windows printer enumeration."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem, BackendResult, PrinterProfile, PrintOptions

try:
    import win32print
except Exception:  # pragma: no cover
    win32print = None


class TransientPrintError(RuntimeError):
    """Raised when a printer is temporarily unreachable or busy (safe to retry)."""


class PrintBackend(ABC):
    name: str = ""
    display_name: str = ""

    @abstractmethod
    def is_available(self, cfg: AppConfig, printer_name: str) -> bool:
        """Returns True if this backend can attempt printing on the given printer."""

    @abstractmethod
    def print_unit(
        self,
        cfg: AppConfig,
        printer_name: str,
        item: AttachmentItem,
        page_index: int | None,
        options: PrintOptions,
    ) -> BackendResult:
        """Prints a single unit (one PDF page, one image, or full file if backend handles pages)."""

    def print_items(
        self,
        cfg: AppConfig,
        printer_name: str,
        items: list[AttachmentItem],
        options: PrintOptions,
        already_done: int = 0,
        on_unit_done: Callable[[int], None] | None = None,
    ) -> BackendResult:
        """Default unit-by-unit execution supporting resume-without-duplicates."""
        counter = 0
        for item in items:
            unit_count = item.pages
            if counter + unit_count * options.copies <= already_done:
                counter += unit_count * options.copies
                continue
            for _ in range(options.copies):
                for p_idx in range(unit_count):
                    if counter >= already_done:
                        res = self.print_unit(
                            cfg,
                            printer_name,
                            item,
                            p_idx if item.suffix == ".pdf" else None,
                            options,
                        )
                        if not res.success:
                            return res
                        if on_unit_done:
                            on_unit_done(counter + 1)
                    counter += 1
        return BackendResult(success=True, backend=self.name, message="Printed")


def list_windows_printers() -> list[PrinterProfile]:
    """Enumerates installed Windows printers with their port and default flag."""
    if win32print is None:
        return []
    default_name = ""
    try:
        default_name = win32print.GetDefaultPrinter()
    except Exception:
        pass

    profiles: list[PrinterProfile] = []
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    try:
        printers = win32print.EnumPrinters(flags, None, 2)
        for info in printers:
            name = info.get("pPrinterName", "")
            port = info.get("pPortName", "")
            if name:
                profiles.append(
                    PrinterProfile(
                        name=name,
                        port=port,
                        is_default=(name == default_name),
                    )
                )
    except Exception:
        pass
    return profiles


def get_printer_port(printer_name: str) -> str:
    if win32print is None or not printer_name:
        return ""
    try:
        handle = win32print.OpenPrinter(printer_name)
        try:
            info = win32print.GetPrinter(handle, 2)
            return str(info.get("pPortName", ""))
        finally:
            win32print.ClosePrinter(handle)
    except Exception:
        return ""

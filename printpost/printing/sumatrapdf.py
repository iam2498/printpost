"""Backend A: Bundled SumatraPDF CLI silent print."""
from __future__ import annotations

import logging
import subprocess
import sys
import tempfile
from pathlib import Path

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem, BackendResult, PrintOptions
from printpost.printing.base import PrintBackend, TransientPrintError
from printpost.printing.renderer import image_bytes_to_pdf_bytes

log = logging.getLogger("printpost.printing.sumatra")


def find_sumatrapdf_exe() -> Path | None:
    """Locates bundled SumatraPDF.exe in frozen onedir or repo assets."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
        candidates.extend([base / "SumatraPDF.exe", base / "_internal" / "assets" / "sumatra" / "SumatraPDF.exe"])
    repo_root = Path(__file__).resolve().parents[2]
    candidates.extend([
        repo_root / "assets" / "sumatra" / "SumatraPDF.exe",
        repo_root / "SumatraPDF.exe",
    ])
    for path in candidates:
        if path.is_file():
            return path
    return None


class SumatraPDFBackend(PrintBackend):
    name = "sumatrapdf"
    display_name = "SumatraPDF (Silent PDF)"

    def __init__(self, exe_path: Path | None = None):
        self._exe_path = exe_path

    def _exe(self) -> Path | None:
        return self._exe_path or find_sumatrapdf_exe()

    def is_available(self, cfg: AppConfig, printer_name: str) -> bool:
        return sys.platform == "win32" and bool(printer_name) and self._exe() is not None

    def print_unit(
        self,
        cfg: AppConfig,
        printer_name: str,
        item: AttachmentItem,
        page_index: int | None,
        options: PrintOptions,
    ) -> BackendResult:
        exe = self._exe()
        if exe is None:
            return BackendResult(False, self.name, "SumatraPDF.exe not bundled")

        pdf_bytes = item.data if item.suffix == ".pdf" else image_bytes_to_pdf_bytes(item.data, options)

        settings_parts: list[str] = ["fit"]
        if page_index is not None:
            p_num = page_index + 1
            settings_parts.append(f"{p_num}-{p_num}")
        if options.paper_size in ("a4", "letter"):
            settings_parts.append(f"paper={options.paper_size.upper()}")
        settings_parts.append("color" if options.color else "monochrome")
        if options.duplex == "long":
            settings_parts.append("duplexlong")
        elif options.duplex == "short":
            settings_parts.append("duplexshort")
        else:
            settings_parts.append("simplex")

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(pdf_bytes)
            tmp_path = Path(tmp.name)

        try:
            cmd = [
                str(exe),
                "-print-to",
                printer_name,
                "-print-settings",
                ",".join(settings_parts),
                "-silent",
                "-exit-when-done",
                str(tmp_path),
            ]
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=120,
                creationflags=0x08000000 if sys.platform == "win32" else 0,
            )
            if proc.returncode != 0:
                err = proc.stderr.decode(errors="replace").strip() or f"exit code {proc.returncode}"
                raise TransientPrintError(f"SumatraPDF failed: {err}")
            return BackendResult(True, self.name, "Printed via SumatraPDF")
        except subprocess.TimeoutExpired as exc:
            raise TransientPrintError("SumatraPDF timed out") from exc
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass

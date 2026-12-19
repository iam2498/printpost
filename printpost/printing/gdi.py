"""Backend B: Windows GDI printing with PHYSICALWIDTH/OFFSET and banded drawing."""
from __future__ import annotations

import logging
import sys

from PIL import ImageWin

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem, BackendResult, PrintOptions
from printpost.printing.base import PrintBackend, TransientPrintError
from printpost.printing.renderer import render_image_to_pil, render_pdf_page_to_pil

log = logging.getLogger("printpost.printing.gdi")

try:
    import win32con
    import win32print
    import win32ui
except Exception:  # pragma: no cover
    win32con = None
    win32print = None
    win32ui = None

# DeviceCaps indices
PHYSICALWIDTH = 110
PHYSICALHEIGHT = 111
PHYSICALOFFSETX = 112
PHYSICALOFFSETY = 113


class GDIBackend(PrintBackend):
    name = "gdi"
    display_name = "Windows GDI (Driver)"

    def is_available(self, cfg: AppConfig, printer_name: str) -> bool:
        return (
            sys.platform == "win32"
            and win32ui is not None
            and win32print is not None
            and bool(printer_name)
        )

    def print_unit(
        self,
        cfg: AppConfig,
        printer_name: str,
        item: AttachmentItem,
        page_index: int | None,
        options: PrintOptions,
    ) -> BackendResult:
        if not self.is_available(cfg, printer_name):
            return BackendResult(False, self.name, "Windows GDI (pywin32) unavailable")

        # Render at 300 DPI first, then fit to device printable area
        if item.suffix == ".pdf":
            pil_img, _, _ = render_pdf_page_to_pil(
                item.data, page_index or 0, dpi=options.dpi, color=options.color
            )
        else:
            pil_img = render_image_to_pil(item.data, color=options.color)

        dc = win32ui.CreateDC()
        try:
            dc.CreatePrinterDC(printer_name)
            phys_w = dc.GetDeviceCaps(PHYSICALWIDTH)
            phys_h = dc.GetDeviceCaps(PHYSICALHEIGHT)
            off_x = dc.GetDeviceCaps(PHYSICALOFFSETX)
            off_y = dc.GetDeviceCaps(PHYSICALOFFSETY)
            horz_res = dc.GetDeviceCaps(win32con.HORZRES)
            vert_res = dc.GetDeviceCaps(win32con.VERTRES)

            if phys_w <= 0 or phys_h <= 0:
                phys_w, phys_h = horz_res, vert_res

            # Auto-rotate landscape image/page to match portrait printable area
            if (pil_img.width > pil_img.height) != (phys_w > phys_h):
                pil_img = pil_img.rotate(90, expand=True)

            # Scale to fit printable area while preserving physical aspect ratio
            scale = min(horz_res / max(1, pil_img.width), vert_res / max(1, pil_img.height))
            target_w = max(1, int(pil_img.width * scale))
            target_h = max(1, int(pil_img.height * scale))

            # Center on physical page, clamped inside printable area
            dst_x = max(0, min(horz_res - target_w, (phys_w - target_w) // 2 - off_x))
            dst_y = max(0, min(vert_res - target_h, (phys_h - target_h) // 2 - off_y))

            rgb_img = pil_img.convert("RGB")

            dc.StartDoc(item.filename[:64])
            try:
                dc.StartPage()
                # Banded drawing in horizontal strips to keep GDI memory bounded on high-DPI drivers
                band_src_h = max(1, min(rgb_img.height, 512))
                y_src = 0
                while y_src < rgb_img.height:
                    h_chunk = min(band_src_h, rgb_img.height - y_src)
                    y_dst0 = dst_y + int(round(y_src * target_h / rgb_img.height))
                    y_dst1 = dst_y + int(round((y_src + h_chunk) * target_h / rgb_img.height))
                    if y_dst1 <= y_dst0:
                        y_dst1 = y_dst0 + 1
                    strip = rgb_img.crop((0, y_src, rgb_img.width, y_src + h_chunk))
                    dib = ImageWin.Dib(strip)
                    dib.draw(dc.GetHandleOutput(), (dst_x, y_dst0, dst_x + target_w, y_dst1))
                    y_src += h_chunk
                dc.EndPage()
                dc.EndDoc()
            except Exception:
                try:
                    dc.AbortDoc()
                except Exception:
                    pass
                raise
            return BackendResult(True, self.name, "Printed via Windows GDI")
        except Exception as exc:
            raise TransientPrintError(f"GDI print error: {exc}") from exc
        finally:
            try:
                dc.DeleteDC()
            except Exception:
                pass

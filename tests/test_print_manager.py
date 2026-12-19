"""Unit tests for PrintManager backend selection, fallback, and rendering edge cases."""
from __future__ import annotations

import io

from PIL import Image

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem, BackendResult, PrintOptions
from printpost.printing.base import PrintBackend
from printpost.printing.manager import PrintManager
from printpost.printing.renderer import build_calibration_pdf, render_image_to_pil


class FakeBackend(PrintBackend):
    def __init__(self, name: str, available: bool = True, should_fail: bool = False):
        self.name = name
        self.display_name = name.upper()
        self._available = available
        self._should_fail = should_fail
        self.called = 0

    def is_available(self, cfg: AppConfig, printer_name: str) -> bool:
        return self._available

    def print_unit(self, cfg, printer_name, item, page_index, options) -> BackendResult:
        self.called += 1
        if self._should_fail:
            raise RuntimeError(f"{self.name} boom")
        return BackendResult(True, self.name, "OK")


def test_preferred_backend_tried_first_and_fallback_works():
    b1 = FakeBackend("sumatrapdf", available=True, should_fail=True)
    b2 = FakeBackend("gdi", available=True, should_fail=False)
    b3 = FakeBackend("ipp", available=True, should_fail=False)

    cfg = AppConfig(printer_name="HP_LaserJet", printer_backends={"HP_LaserJet": "sumatrapdf"})
    pm = PrintManager(backends=[b3, b2, b1])

    buf = io.BytesIO()
    Image.new("RGB", (30, 30), "white").save(buf, "PNG")
    item = AttachmentItem("test.png", ".png", buf.getvalue(), pages=1)

    res = pm.print_job(cfg, [item], PrintOptions())
    assert res.success
    assert res.backend == "ipp" or res.backend == "gdi"
    assert b1.called == 1


def test_png_transparency_and_calibration_pdf():
    # Transparent PNG should flatten onto white, not black
    rgba = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
    buf = io.BytesIO()
    rgba.save(buf, "PNG")
    out = render_image_to_pil(buf.getvalue(), color=False)
    assert out.getpixel((5, 5)) == 255

    cal_pdf = build_calibration_pdf("TestPrinter", "gdi")
    assert cal_pdf.startswith(b"%PDF")

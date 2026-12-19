"""Document & image rendering (PDF -> PIL/JPEG, image -> PDF/PIL, calibration page)."""
from __future__ import annotations

import datetime
import io

import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont, ImageOps

from printpost.core.models import PrintOptions
from printpost.security.validator import PermanentValidationError

PAPER_INCHES = {
    "a4": (8.2677, 11.6929),      # 210 x 297 mm
    "letter": (8.5, 11.0),        # 215.9 x 279.4 mm
}


def target_paper_inches(paper_size: str, src_w_in: float | None = None, src_h_in: float | None = None) -> tuple[float, float]:
    if paper_size == "letter":
        return PAPER_INCHES["letter"]
    if paper_size == "auto" and src_w_in and src_h_in:
        return (min(src_w_in, src_h_in), max(src_w_in, src_h_in))
    return PAPER_INCHES["a4"]


def _flatten_alpha(im: Image.Image) -> Image.Image:
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, "white")
        bg.alpha_composite(rgba)
        return bg
    return im


def render_pdf_page_to_pil(
    pdf_data: bytes, page_index: int, dpi: int, color: bool
) -> tuple[Image.Image, float, float]:
    """Renders a single PDF page to a PIL Image and returns (image, width_in, height_in)."""
    try:
        pdf = pdfium.PdfDocument(pdf_data)
    except Exception as exc:
        raise PermanentValidationError(f"Could not open PDF: {exc}") from exc
    try:
        page = pdf[page_index]
        w_pt, h_pt = page.get_size()
        pil_img = page.render(scale=dpi / 72.0, grayscale=not color).to_pil()
        pil_img = pil_img.convert("RGB" if color else "L")
        return pil_img, w_pt / 72.0, h_pt / 72.0
    finally:
        pdf.close()


def render_image_to_pil(img_data: bytes, color: bool) -> Image.Image:
    """Opens an image, applies EXIF orientation, flattens transparency onto white."""
    try:
        with Image.open(io.BytesIO(img_data)) as im:
            im = ImageOps.exif_transpose(im)
            im = _flatten_alpha(im)
            return im.convert("RGB" if color else "L")
    except Exception as exc:
        raise PermanentValidationError(f"Could not decode image: {exc}") from exc


def image_bytes_to_pdf_bytes(img_data: bytes, options: PrintOptions) -> bytes:
    """Converts an image into a single-page PDF sized to the configured paper."""
    im = render_image_to_pil(img_data, color=options.color)
    if im.width > im.height:
        im = im.rotate(90, expand=True)
    w_in, h_in = target_paper_inches(options.paper_size)
    dpi = max(150, min(300, options.dpi))
    canvas_w, canvas_h = round(w_in * dpi), round(h_in * dpi)

    scale = min(canvas_w / max(1, im.width), canvas_h / max(1, im.height))
    resized = im.resize(
        (max(1, int(im.width * scale)), max(1, int(im.height * scale))),
        Image.Resampling.LANCZOS,
    )
    bg_color = (255, 255, 255) if options.color else 255
    canvas = Image.new("RGB" if options.color else "L", (canvas_w, canvas_h), bg_color)
    canvas.paste(resized, ((canvas_w - resized.width) // 2, (canvas_h - resized.height) // 2))

    out = io.BytesIO()
    canvas.convert("RGB").save(out, "PDF", resolution=float(dpi))
    return out.getvalue()


def fit_to_page_jpeg(
    im: Image.Image,
    w_in: float | None,
    h_in: float | None,
    options: PrintOptions,
) -> bytes:
    """Fits a PIL image onto the target paper size and encodes as JPEG for IPP."""
    dpi = options.dpi
    pw_in, ph_in = target_paper_inches(options.paper_size, w_in, h_in)
    width, height = round(pw_in * dpi), round(ph_in * dpi)

    if im.width > im.height:
        im = im.rotate(90, expand=True)
    if w_in is None or im.width > width or im.height > height:
        scale = min(width / max(1, im.width), height / max(1, im.height))
        if w_in is None or scale < 1:
            im = im.resize(
                (max(1, int(im.width * scale)), max(1, int(im.height * scale))),
                Image.Resampling.LANCZOS,
            )

    bg_color = (255, 255, 255) if options.color else 255
    canvas = Image.new("RGB" if options.color else "L", (width, height), bg_color)
    if w_in is None:
        canvas.paste(im, ((width - im.width) // 2, (height - im.height) // 2))
    else:
        y = 0 if abs(im.height - height) < 8 else (height - im.height) // 2
        canvas.paste(im, ((width - im.width) // 2, y))

    out = io.BytesIO()
    canvas.convert("RGB").save(out, "JPEG", quality=92, dpi=(dpi, dpi), subsampling=0)
    return out.getvalue()


def build_calibration_pdf(printer_name: str, backend_label: str) -> bytes:
    """Builds a 1-page A4 calibration PDF with exact 10 cm and 5 cm squares."""
    dpi = 300
    w_px = round(8.2677 * dpi)
    h_px = round(11.6929 * dpi)
    im = Image.new("RGB", (w_px, h_px), "white")
    draw = ImageDraw.Draw(im)

    try:
        font_lg = ImageFont.load_default(size=48)
        font_sm = ImageFont.load_default(size=32)
    except Exception:
        font_lg = font_sm = ImageFont.load_default()

    # Border
    draw.rectangle((40, 40, w_px - 40, h_px - 40), outline="black", width=4)
    draw.text((80, 80), "PrintPost Calibration Test Page", fill="black", font=font_lg)
    draw.text(
        (80, 150),
        f"Printer: {printer_name} | Method: {backend_label}",
        fill="black",
        font=font_sm,
    )
    draw.text(
        (80, 200),
        f"Time: {datetime.datetime.now():%Y-%m-%d %H:%M:%S}",
        fill="black",
        font=font_sm,
    )

    # 10 cm square (10 cm = 3.93701 in)
    sq10 = round(3.93701 * dpi)
    x0, y0 = 120, 320
    draw.rectangle((x0, y0, x0 + sq10, y0 + sq10), outline="black", width=6)
    draw.text((x0 + 20, y0 + 20), "10 cm x 10 cm", fill="black", font=font_sm)

    # 5 cm square (5 cm = 1.96850 in)
    sq5 = round(1.96850 * dpi)
    x1, y1 = 120, y0 + sq10 + 100
    draw.rectangle((x1, y1, x1 + sq5, y1 + sq5), outline="black", width=6)
    draw.text((x1 + 20, y1 + 20), "5 cm x 5 cm", fill="black", font=font_sm)

    draw.text(
        (80, y1 + sq5 + 80),
        "Check: Squares should measure 10 cm and 5 cm, not half-size or clipped.",
        fill="black",
        font=font_sm,
    )

    out = io.BytesIO()
    im.save(out, "PDF", resolution=float(dpi))
    return out.getvalue()

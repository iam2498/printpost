"""Backend C: Direct IPP 2.0 over network (auto-discovered from Windows port name)."""
from __future__ import annotations

import http.client
import logging
import re
import socket
import struct
import threading

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem, BackendResult, PrintOptions
from printpost.printing.base import PrintBackend, TransientPrintError, get_printer_port
from printpost.printing.renderer import (
    fit_to_page_jpeg,
    render_image_to_pil,
    render_pdf_page_to_pil,
)

log = logging.getLogger("printpost.printing.ipp")

IPP_PATHS = ["/ipp/print", "/ipp/printer", "/ipp"]


def ipp_attr(tag: int, name: str, value) -> bytes:
    if tag in (0x21, 0x23):
        data = struct.pack(">i", int(value))
    else:
        data = str(value).encode("utf-8")
    return struct.pack(">BH", tag, len(name)) + name.encode("ascii") + struct.pack(">H", len(data)) + data


def ipp_build(op: int, uri: str, op_attrs: bytes = b"", job_attrs: bytes = b"", data: bytes = b"") -> bytes:
    body = struct.pack(">BBHI", 2, 0, op, 1) + b"\x01"
    body += ipp_attr(0x47, "attributes-charset", "utf-8")
    body += ipp_attr(0x48, "attributes-natural-language", "en")
    body += ipp_attr(0x45, "printer-uri", uri)
    body += op_attrs
    if job_attrs:
        body += b"\x02" + job_attrs
    return body + b"\x03" + data


def ipp_parse(data: bytes) -> tuple[int, dict[str, list]]:
    if len(data) < 8:
        raise RuntimeError("Invalid/truncated IPP response")
    status = struct.unpack(">H", data[2:4])[0]
    pos, name, attrs = 8, None, {}
    try:
        while pos < len(data):
            tag = data[pos]
            pos += 1
            if tag == 0x03:
                break
            if tag < 0x10:
                continue
            nlen = struct.unpack(">H", data[pos:pos + 2])[0]
            pos += 2
            if nlen:
                name = data[pos:pos + nlen].decode("utf-8", errors="replace")
                pos += nlen
            vlen = struct.unpack(">H", data[pos:pos + 2])[0]
            pos += 2
            raw = data[pos:pos + vlen]
            pos += vlen
            if tag in (0x21, 0x23) and vlen == 4:
                val = struct.unpack(">i", raw)[0]
            elif tag == 0x22:
                val = bool(raw[0]) if raw else False
            else:
                val = raw.decode("utf-8", errors="replace")
            if name is not None:
                attrs.setdefault(name, []).append(val)
    except (struct.error, IndexError) as exc:
        raise RuntimeError(f"Malformed IPP response: {exc}") from exc
    return status, attrs


def ipp_post(host: str, port: int, path: str, body: bytes, timeout: float) -> tuple[int, dict]:
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("POST", path, body, {"Content-Type": "application/ipp"})
        resp = conn.getresponse()
        data = resp.read()
    finally:
        conn.close()
    if resp.status != 200:
        raise RuntimeError(f"HTTP {resp.status} ({host}:{port}{path})")
    return ipp_parse(data)


def ipp_get_attributes(host: str, port: int, path: str, wanted: list[str], timeout: float = 8.0):
    uri = f"ipp://{host}:{port}{path}"
    op = ipp_attr(0x42, "requesting-user-name", "PrintPost")
    for i, name in enumerate(wanted):
        op += ipp_attr(0x44, "requested-attributes" if i == 0 else "", name)
    return ipp_post(host, port, path, ipp_build(0x000B, uri, op), timeout)


def _tcp_open(host: str, port: int, timeout: float = 2.5) -> bool:
    try:
        socket.create_connection((host, port), timeout).close()
        return True
    except OSError:
        return False


def discover_printer_hosts(cfg: AppConfig, printer_name: str) -> list[str]:
    hosts: list[str] = []
    if cfg.printer_ip.strip():
        hosts.append(cfg.printer_ip.strip())
    port_name = get_printer_port(printer_name)
    found = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", port_name)
    if found:
        hosts.append(found.group(1))
    return list(dict.fromkeys(hosts))


class IPPBackend(PrintBackend):
    name = "ipp"
    display_name = "Direct IPP (Network)"

    def __init__(self, endpoint_override: tuple[str, int, str] | None = None):
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[str, int, str]] = {}
        self._override = endpoint_override

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def is_available(self, cfg: AppConfig, printer_name: str) -> bool:
        if self._override is not None:
            return True
        return bool(discover_printer_hosts(cfg, printer_name))

    def resolve_endpoint(self, cfg: AppConfig, printer_name: str, force: bool = False) -> tuple[str, int, str]:
        if self._override is not None:
            return self._override
        with self._lock:
            if not force and printer_name in self._cache:
                return self._cache[printer_name]

        hosts = discover_printer_hosts(cfg, printer_name)
        if not hosts:
            raise TransientPrintError("No IP address found for printer")

        errors: list[str] = []
        for host in hosts:
            for port in (631, 80):
                if not _tcp_open(host, port):
                    errors.append(f"{host}:{port} unreachable")
                    continue
                for path in IPP_PATHS:
                    try:
                        status, _ = ipp_get_attributes(host, port, path, ["printer-state"])
                        if status < 0x100:
                            ep = (host, port, path)
                            with self._lock:
                                self._cache[printer_name] = ep
                            return ep
                        errors.append(f"{host}:{port}{path} status 0x{status:04x}")
                    except Exception as exc:
                        errors.append(f"{host}:{port}{path} {exc}")
        raise TransientPrintError("IPP printer not found: " + " | ".join(errors))

    def send_jpeg(self, host: str, port: int, path: str, jpeg: bytes, job_name: str, options: PrintOptions) -> int:
        uri = f"ipp://{host}:{port}{path}"
        op = (
            ipp_attr(0x42, "requesting-user-name", "PrintPost")
            + ipp_attr(0x42, "job-name", job_name[:40])
            + ipp_attr(0x49, "document-format", "image/jpeg")
        )
        media = "na_letter_8.5x11in" if options.paper_size == "letter" else "iso_a4_210x297mm"
        full = (
            ipp_attr(0x21, "copies", 1)
            + ipp_attr(0x44, "media", media)
            + ipp_attr(0x23, "orientation-requested", 3)
        )
        if options.ipp_scaling:
            full += ipp_attr(0x44, "print-scaling", options.ipp_scaling)

        for job_attrs in (full, b""):
            status, attrs = ipp_post(host, port, path, ipp_build(0x0002, uri, op, job_attrs, jpeg), 90)
            if status < 0x100:
                job_id = attrs.get("job-id", [0])[0]
                return int(job_id) if isinstance(job_id, int) else 0
            if status == 0x040B and job_attrs:
                continue
            raise RuntimeError(f"IPP job rejected: 0x{status:04x} {attrs.get('status-message', '')}")
        raise RuntimeError("IPP job failed")

    def print_unit(
        self,
        cfg: AppConfig,
        printer_name: str,
        item: AttachmentItem,
        page_index: int | None,
        options: PrintOptions,
    ) -> BackendResult:
        if item.suffix == ".pdf":
            pil_img, w_in, h_in = render_pdf_page_to_pil(
                item.data, page_index or 0, dpi=options.dpi, color=options.color
            )
            jpeg = fit_to_page_jpeg(pil_img, w_in, h_in, options)
        else:
            pil_img = render_image_to_pil(item.data, color=options.color)
            jpeg = fit_to_page_jpeg(pil_img, None, None, options)

        try:
            host, port, path = self.resolve_endpoint(cfg, printer_name)
            job_id = self.send_jpeg(host, port, path, jpeg, item.filename, options)
            return BackendResult(True, self.name, f"IPP job-id={job_id} ({host})")
        except (OSError, http.client.HTTPException, RuntimeError) as exc:
            with self._lock:
                self._cache.pop(printer_name, None)
            raise TransientPrintError(str(exc)) from exc

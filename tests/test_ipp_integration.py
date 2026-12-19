"""Integration test for IPPBackend against a local fake HTTP/IPP printer server."""
from __future__ import annotations

import io
import struct
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from PIL import Image

from printpost.core.config import AppConfig
from printpost.core.models import AttachmentItem, PrintOptions
from printpost.printing.ipp import IPPBackend, ipp_attr


def _ipp_ok_response(job_id: int = 42) -> bytes:
    # IPP 2.0 response: version 2.0, status 0x0000 (successful-ok), request-id 1
    body = struct.pack(">BBHI", 2, 0, 0x0000, 1)
    body += b"\x01"  # operation-attributes-tag
    body += ipp_attr(0x47, "attributes-charset", "utf-8")
    body += ipp_attr(0x48, "attributes-natural-language", "en")
    body += b"\x04"  # job-attributes-tag
    body += ipp_attr(0x21, "job-id", job_id)
    body += b"\x03"  # end-of-attributes-tag
    return body


def test_ipp_backend_integration_with_fake_server():
    received_bodies: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            data = self.rfile.read(length)
            received_bodies.append(data)
            resp = _ipp_ok_response(job_id=77)
            self.send_response(200)
            self.send_header("Content-Type", "application/ipp")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        backend = IPPBackend(endpoint_override=("127.0.0.1", port, "/ipp/print"))
        cfg = AppConfig(printer_name="FakeNetPrinter")
        buf = io.BytesIO()
        Image.new("RGB", (100, 60), "white").save(buf, "JPEG")
        item = AttachmentItem("photo.jpg", ".jpg", buf.getvalue(), pages=1)

        res = backend.print_items(cfg, "FakeNetPrinter", [item], PrintOptions(copies=2))
        assert res.success
        assert res.backend == "ipp"
        assert len(received_bodies) == 2
        assert b"image/jpeg" in received_bodies[0]
    finally:
        server.shutdown()
        server.server_close()

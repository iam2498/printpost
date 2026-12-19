"""PrintPost - Gmail se aayi PDF/image ko seedha printer par print karta hai.

Ek hi file: settings window + tray icon + background listener.
  - Pehli baar chalao -> Settings window khulegi (Gmail, App Password, Secret, Printer IP).
  - Save karte hi background mein chalne lagta hai aur Windows ke saath apne aap start hota hai.
  - Printer band/unreachable ho to mail 24 ghante tak retry hoti rahegi (mail kabhi gum nahi hoti).
Settings / log / state: %APPDATA%\\PrintPost\\
"""
import base64
import ctypes
import datetime
import email
import hmac
import http.client
import imaplib
import importlib.util
import io
import json
import logging
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

APP = "PrintPost"
VERSION = "exe-2026-12-19"
IS_WIN = sys.platform == "win32"
FROZEN = bool(getattr(sys, "frozen", False))
DATA_DIR = Path(os.environ.get("APPDATA") or (Path.home() / ".printpost")) / APP
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = DATA_DIR / "printpost.log"
CONFIG_FILE = DATA_DIR / "config.json"

CHECK_EVERY = 15                    # seconds
BACKOFF = [30, 60, 120, 300, 600, 900]   # print fail hone par retry ka gap (seconds)
LOCK_PORT = 47661                   # sirf ek copy chale
SUBJECT_RE = re.compile(r"PrintPost copies=([1-5])", re.I)
SECRET_HEADER = "X-PrintPost-Key"
ALLOWED = {".pdf", ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
TYPE_TO_EXT = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
               "image/bmp": ".bmp", "image/gif": ".gif", "image/tiff": ".tif"}
A4_W_IN, A4_H_IN = 8.2677, 11.6929
IPP_PATHS = ["/ipp/print", "/ipp/printer", "/ipp"]

DEFAULTS = {"email": "", "app_password": "", "secret": "", "printer_ip": "", "max_pages": 5,
            "expire_hours": 24, "ipp_dpi": 300, "ipp_scaling": "none"}

log = logging.getLogger("printpost")


def setup_logging():
    handlers = [RotatingFileHandler(LOG_FILE, maxBytes=500_000, backupCount=2, encoding="utf-8")]
    if sys.stdout:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, handlers=handlers, format="%(asctime)s %(levelname)s %(message)s")


setup_logging()


def msgbox(text, title=APP, flags=0x10):
    if IS_WIN:
        try:
            ctypes.windll.user32.MessageBoxW(0, text, title, flags | 0x1000 | 0x40000)
            return
        except Exception:
            pass
    print(f"{title}: {text}")


# ---------------- packages (sirf .py chalate waqt; exe mein sab andar hai) ----------------
REQUIRED = [("pypdfium2", "pypdfium2"), ("PIL", "Pillow"), ("pystray", "pystray")]
if IS_WIN:
    REQUIRED.append(("win32print", "pywin32"))


def ensure_packages():
    if FROZEN:
        return
    for mod, pip in REQUIRED:
        if importlib.util.find_spec(mod) is not None:
            continue
        log.info("Package install ho raha hai: %s", pip)
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "install", pip],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=0x08000000 if IS_WIN else 0)
        except Exception as error:
            if mod != "pystray":      # tray icon optional hai, baaki zaroori
                raise
            log.warning("pystray install nahi hua (tray icon nahi dikhega): %s", error)


try:
    ensure_packages()
    import pypdfium2 as pdfium
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except Exception as _error:
    log.exception("Package problem")
    msgbox(f"Zaroori package nahi mila: {_error}\nInternet check karo aur dobara chalao.")
    sys.exit(1)

try:
    import win32crypt
except Exception:
    win32crypt = None
try:
    import win32print
except Exception:
    win32print = None
try:
    import pystray
except Exception:  # no display / not installed
    pystray = None


# ---------------- settings (App Password Windows DPAPI se encrypted) ----------------
def _protect(text):
    raw = text.encode("utf-8")
    if win32crypt and text:
        raw = win32crypt.CryptProtectData(raw, APP, None, None, None, 0)
    return base64.b64encode(raw).decode()


def _unprotect(blob):
    if not blob:
        return ""
    raw = base64.b64decode(blob)
    if win32crypt:
        raw = win32crypt.CryptUnprotectData(raw, None, None, None, 0)[1]
    return raw.decode("utf-8")


def load_config():
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return cfg
    for key in cfg:
        if key in data:
            cfg[key] = data[key]
    for key in ("app_password", "secret"):
        try:
            cfg[key] = _unprotect(data.get(key + "_enc", ""))
        except Exception:
            log.warning("%s decrypt nahi hua (shayad dusre Windows user se save hua tha) - settings dobara bharo", key)
            cfg[key] = ""
    return cfg


def save_config(cfg):
    data = {k: v for k, v in cfg.items() if k not in ("app_password", "secret")}
    data["app_password_enc"] = _protect(cfg["app_password"])
    data["secret_enc"] = _protect(cfg["secret"])
    CONFIG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def configured(cfg):
    return bool(cfg["email"] and cfg["app_password"])


# ---------------- state (kaun si mail ho chuki) ----------------
class State:
    def __init__(self):
        self.path = DATA_DIR / "state.json"
        self.lock = threading.Lock()
        data = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            pass
        self.done = list(data.get("done", []))
        self.done_set = set(self.done)
        self.progress = dict(data.get("progress", {}))
        self.baselined = bool(data.get("baselined", False))

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"done": self.done[-1000:], "progress": self.progress,
                                   "baselined": self.baselined}), encoding="utf-8")
        os.replace(tmp, self.path)

    def is_done(self, key):
        return key in self.done_set

    def mark_done(self, key):
        with self.lock:
            if key not in self.done_set:
                self.done.append(key)
                self.done_set.add(key)
            self.progress.pop(key, None)
            self._save()

    def set_progress(self, key, n):
        with self.lock:
            self.progress[key] = n
            self._save()

    def set_baselined(self):
        with self.lock:
            self.baselined = True
            self._save()


# ---------------- status / tray ----------------
class Status:
    def __init__(self):
        self.paused = False
        self.problem = ""
        self.last_print = ""
        self.pending = 0

    def text(self):
        if self.paused:
            return "Paused"
        parts = ["Problem: " + self.problem[:60] if self.problem else "Chal raha hai"]
        if self.pending:
            parts.append(f"pending: {self.pending}")
        if self.last_print:
            parts.append("last: " + self.last_print[:40])
        return " | ".join(parts)


STATUS = Status()
UI = queue.Queue()
TRAY = None


def make_icon(color):
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((4, 4, 60, 60), 12, fill=color)
    d.rectangle((22, 12, 42, 28), fill="white")
    d.rectangle((14, 26, 50, 44), fill="white")
    d.rectangle((22, 38, 42, 54), fill="white", outline=color, width=2)
    return im


def refresh_tray():
    if not TRAY:
        return
    color = "#e08a00" if STATUS.paused else ("#d32f2f" if STATUS.problem else "#1a9e4b")
    try:
        TRAY.icon = make_icon(color)
        TRAY.title = ("PrintPost - " + STATUS.text())[:120]
        TRAY.update_menu()
    except Exception:
        pass


def notify(text, title=APP):
    log.warning("NOTIFY: %s", text)
    if TRAY:
        try:
            TRAY.notify(text, title)
        except Exception:
            pass


# ---------------- errors ----------------
class AuthError(Exception):
    pass


class PermanentError(Exception):
    """Retry se kuch nahi badlega (kharab file, page limit...)."""


class TransientError(Exception):
    """Printer/network - baad mein retry karo."""


class PrinterUnavailable(RuntimeError):
    pass


# ---------------- IPP (printer ko seedha bhejna) ----------------
def ipp_attr(tag, name, value):
    if tag in (0x21, 0x23):
        data = struct.pack(">i", value)
    else:
        data = str(value).encode("utf-8")
    return struct.pack(">BH", tag, len(name)) + name.encode() + struct.pack(">H", len(data)) + data


def ipp_build(op, uri, op_attrs=b"", job_attrs=b"", data=b""):
    body = struct.pack(">BBHI", 2, 0, op, 1) + b"\x01"
    body += ipp_attr(0x47, "attributes-charset", "utf-8")
    body += ipp_attr(0x48, "attributes-natural-language", "en")
    body += ipp_attr(0x45, "printer-uri", uri)
    body += op_attrs
    if job_attrs:
        body += b"\x02" + job_attrs
    return body + b"\x03" + data


def ipp_parse(data):
    if len(data) < 8:
        raise RuntimeError("Printer ka IPP jawab galat/chhota hai")
    status = struct.unpack(">H", data[2:4])[0]
    pos, name, attrs = 8, None, {}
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
            name = data[pos:pos + nlen].decode(errors="replace")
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
        attrs.setdefault(name, []).append(val)
    return status, attrs


def ipp_post(host, port, path, body, timeout):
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


def ipp_get_attributes(host, port, path, wanted, timeout=8):
    uri = f"ipp://{host}:{port}{path}"
    op = ipp_attr(0x42, "requesting-user-name", APP)
    for i, name in enumerate(wanted):
        op += ipp_attr(0x44, "requested-attributes" if i == 0 else "", name)
    return ipp_post(host, port, path, ipp_build(0x000B, uri, op), timeout)


def tcp_open(host, port, timeout=3):
    try:
        socket.create_connection((host, port), timeout).close()
        return True
    except OSError:
        return False


def printer_hosts(cfg):
    """Pehle .env wala IP, phir Windows ke default printer ke port se IP (IP badal jaye to bhi chale)."""
    hosts = []
    if cfg.get("printer_ip"):
        hosts.append(cfg["printer_ip"].strip())
    if win32print:
        try:
            handle = win32print.OpenPrinter(win32print.GetDefaultPrinter())
            try:
                port = win32print.GetPrinter(handle, 2).get("pPortName", "")
            finally:
                win32print.ClosePrinter(handle)
            found = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", port)
            if found:
                hosts.append(found.group(1))
        except Exception:
            pass
    return list(dict.fromkeys(hosts))


_ep = {}


def ipp_endpoint(cfg, force=False):
    if _ep.get("ep") and not force:
        return _ep["ep"]
    hosts = printer_hosts(cfg)
    if not hosts:
        raise PrinterUnavailable("Printer IP settings mein nahi hai (aur Windows default printer se IP nahi mila)")
    errors = []
    for host in hosts:
        for port in (631, 80):
            if not tcp_open(host, port):
                errors.append(f"{host}:{port} jawab nahi deta")
                continue
            for path in IPP_PATHS:
                try:
                    status, _ = ipp_get_attributes(host, port, path, ["printer-state"])
                    if status < 0x100:
                        _ep["ep"] = (host, port, path)
                        log.info("IPP printer mila: %s:%s%s", host, port, path)
                        return _ep["ep"]
                    errors.append(f"{host}:{port}{path}: status 0x{status:04x}")
                except Exception as error:
                    errors.append(f"{host}:{port}{path}: {error}")
    raise PrinterUnavailable("Printer nahi mila: " + " | ".join(errors))


def ipp_send_job(host, port, path, jpeg, name, cfg):
    uri = f"ipp://{host}:{port}{path}"
    op = (ipp_attr(0x42, "requesting-user-name", APP)
          + ipp_attr(0x42, "job-name", name[:40])
          + ipp_attr(0x49, "document-format", "image/jpeg"))
    full = (ipp_attr(0x21, "copies", 1) + ipp_attr(0x44, "media", "iso_a4_210x297mm")
            + ipp_attr(0x23, "orientation-requested", 3))
    if cfg.get("ipp_scaling"):
        full += ipp_attr(0x44, "print-scaling", cfg["ipp_scaling"])
    for job_attrs in (full, b""):
        status, attrs = ipp_post(host, port, path, ipp_build(0x0002, uri, op, job_attrs, jpeg), 90)
        if status < 0x100:
            log.info("Printer ne job le liya (job-id %s)", attrs.get("job-id", ["?"])[0])
            return
        if status == 0x040B and job_attrs:
            log.warning("Printer ne kuch options nahi maane, bina options ke dobara bhej rahe hain")
            continue
        raise RuntimeError(f"Printer ne job reject kiya: IPP status 0x{status:04x} {attrs.get('status-message', '')}")


def send_jpeg(cfg, jpeg, name):
    try:
        host, port, path = ipp_endpoint(cfg)
        ipp_send_job(host, port, path, jpeg, name, cfg)
    except (OSError, http.client.HTTPException, RuntimeError) as error:
        _ep.clear()  # agla attempt printer ko dobara dhundhega (IP badla ho sakta hai)
        raise TransientError(str(error))


# ---------------- file -> A4 JPEG ----------------
def a4_jpeg(img, w_in, dpi):
    width, height = round(A4_W_IN * dpi), round(A4_H_IN * dpi)
    if img.width > img.height:
        img = img.rotate(90, expand=True)
    if w_in is None or img.width > width or img.height > height:
        scale = min(width / img.width, height / img.height)
        if w_in is None or scale < 1:
            img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
    canvas = Image.new("L", (width, height), 255)
    if w_in is None:
        canvas.paste(img, ((width - img.width) // 2, (height - img.height) // 2))
    else:
        canvas.paste(img, ((width - img.width) // 2, 0 if abs(img.height - height) < 8 else (height - img.height) // 2))
    out = io.BytesIO()
    canvas.convert("RGB").save(out, "JPEG", quality=92, dpi=(dpi, dpi), subsampling=0)
    return out.getvalue()


def count_pages(data, suffix):
    if suffix != ".pdf":
        return 1
    try:
        pdf = pdfium.PdfDocument(data)
        try:
            return len(pdf)
        finally:
            pdf.close()
    except Exception as error:
        raise PermanentError(f"PDF khul nahi rahi (kharab ya password-protected): {error}")


def render_jpegs(cfg, data, suffix):
    dpi = int(cfg["ipp_dpi"])
    jpegs = []
    try:
        if suffix == ".pdf":
            pdf = pdfium.PdfDocument(data)
            try:
                for page in pdf:
                    w_pt, _h_pt = page.get_size()
                    img = page.render(scale=dpi / 72, grayscale=True).to_pil().convert("L")
                    jpegs.append(a4_jpeg(img, w_pt / 72, dpi))
            finally:
                pdf.close()
        else:
            with Image.open(io.BytesIO(data)) as im:
                im = ImageOps.exif_transpose(im)
                if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                    rgba = im.convert("RGBA")
                    bg = Image.new("RGBA", rgba.size, "white")
                    bg.alpha_composite(rgba)
                    im = bg
                jpegs.append(a4_jpeg(im.convert("L"), None, dpi))
    except PermanentError:
        raise
    except Exception as error:
        raise PermanentError(f"File print layak nahi bani: {error}")
    return jpegs


def test_page_jpeg(cfg, lines):
    img = Image.new("L", (1200, 700), 255)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=56)
    except Exception:
        font = ImageFont.load_default()
    draw.rectangle((10, 10, 1189, 689), outline=0, width=6)
    for i, line in enumerate(lines):
        draw.text((60, 70 + i * 100), line, fill=0, font=font)
    return a4_jpeg(img, None, int(cfg["ipp_dpi"]))


def print_test_page(cfg):
    host, port, path = ipp_endpoint(cfg, force=True)
    jpeg = test_page_jpeg(cfg, ["PrintPost test page", datetime.datetime.now().strftime("%d-%m-%Y %H:%M"),
                                f"Printer: {host}"])
    send_jpeg(cfg, jpeg, "PrintPost test")
    return f"Test page printer ({host}) ko bhej diya. Kaagaz nikla?"


# ---------------- mail ----------------
def attachments(msg):
    for part in msg.walk():
        if part.is_multipart():
            continue
        name = part.get_filename() or ""
        suffix = Path(name).suffix.lower() or TYPE_TO_EXT.get(part.get_content_type(), "")
        if suffix in ALLOWED:
            yield (name or f"file{suffix}"), suffix, part


def mail_age_seconds(msg):
    try:
        date = parsedate_to_datetime(str(msg["Date"]))
        if date.tzinfo is None:
            date = date.replace(tzinfo=datetime.timezone.utc)
        return max(0.0, (datetime.datetime.now(datetime.timezone.utc) - date).total_seconds())
    except Exception:
        return 0.0


def print_files(cfg, state, key, files, copies):
    """Mail ki saari files print karo. Beech mein fail ho to retry par wahin se aage badhta hai (duplicate nahi)."""
    prepared, total = [], 0
    for name, suffix, part in files:
        data = part.get_payload(decode=True) or b""
        pages = count_pages(data, suffix)
        prepared.append((name, suffix, data, pages))
        total += pages
    if total * copies > int(cfg["max_pages"]):
        raise PermanentError(f"{total} page x {copies} copies = {total * copies}, limit {cfg['max_pages']} hai")
    already = state.progress.get(key, 0)
    counter = 0
    for name, suffix, data, pages in prepared:
        if counter + pages * copies <= already:
            counter += pages * copies
            continue
        jpegs = render_jpegs(cfg, data, suffix)
        for _ in range(copies):
            for jpeg in jpegs:
                if counter >= already:
                    send_jpeg(cfg, jpeg, name)
                    state.set_progress(key, counter + 1)
                counter += 1
        log.info("Printer ko bheja: %s (%d copies)", name, copies)
    return prepared


def find_all_mail(imap):
    typ, lines = imap.list()
    for line in lines or []:
        if not isinstance(line, bytes):
            continue
        text = line.decode("utf-8", "replace")
        if "\\All" in text:
            found = re.search(r'"[/.]"\s+(.+)$', text)
            if found:
                name = found.group(1).strip()
                return name if name.startswith('"') else f'"{name}"'
    return "INBOX"


def imap_connect(cfg):
    imap = imaplib.IMAP4_SSL("imap.gmail.com", timeout=25)
    try:
        imap.login(cfg["email"], cfg["app_password"])
    except imaplib.IMAP4.error as error:
        text = str(error)
        try:
            imap.shutdown()
        except Exception:
            pass
        if re.search(r"AUTHENTICATIONFAILED|Invalid credentials|Application-specific|WEBLOGIN", text, re.I):
            raise AuthError(text)
        raise
    return imap, find_all_mail(imap)


class Listener(threading.Thread):
    def __init__(self, get_cfg, state):
        super().__init__(daemon=True)
        self.get_cfg, self.state = get_cfg, state
        self.stop_event = threading.Event()
        self.imap = self.folder = None
        self.keys, self.tries, self.next_try = {}, {}, {}
        self.last_error, self.warned_nosecret, self.last_beat = None, False, 0.0
        self.reconnect = False

    def drop(self):
        if self.imap:
            try:
                self.imap.shutdown()
            except Exception:
                pass
        self.imap = self.folder = None
        self.keys.clear()

    def run(self):
        log.info("PrintPost start hua (version %s, python %s, data %s)", VERSION, sys.version.split()[0], DATA_DIR)
        while not self.stop_event.is_set():
            wait = CHECK_EVERY
            if IS_WIN:
                try:  # PC idle sleep mein na jaye
                    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
                except Exception:
                    pass
            cfg = self.get_cfg()
            if self.reconnect:
                self.drop()
                self.reconnect = False
            if STATUS.paused or not configured(cfg):
                wait = 2
            else:
                try:
                    self.cycle(cfg)
                    if self.last_error:
                        log.info("Sab theek ho gaya, check dobara chal raha hai.")
                    self.last_error = None
                    if STATUS.problem.startswith("Gmail"):
                        STATUS.problem = ""
                        refresh_tray()
                except AuthError as error:
                    self.drop()
                    STATUS.problem = "Gmail login fail"
                    refresh_tray()
                    if str(error) != self.last_error:
                        notify("Gmail login fail. App Password aur IMAP enabled check karo (Settings).")
                    self.last_error = str(error)
                    wait = 300
                except Exception as error:  # internet down, Gmail ne connection toda...
                    self.drop()
                    text = f"{type(error).__name__}: {error}"
                    if text != self.last_error:
                        log.warning("Check fail (agle round mein dobara): %s", text)
                    self.last_error = text
            self.stop_event.wait(wait)

    def cycle(self, cfg):
        if self.imap is None:
            self.imap, self.folder = imap_connect(cfg)
            log.info("Gmail connected (folder %s)", self.folder)
        imap = self.imap
        typ, _ = imap.select(self.folder, readonly=True)
        if typ != "OK":
            raise RuntimeError("Gmail folder select nahi hua")
        days = max(2, int(cfg["expire_hours"]) // 24 + 2)
        typ, found = imap.uid("search", None, "X-GM-RAW", f'"subject:PrintPost newer_than:{days}d"')
        uids = found[0].split() if found and found[0] else []
        for uid in uids:
            key = self.keys.get(uid)
            if key is None:
                _, data = imap.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                header = email.message_from_bytes(data[0][1]) if data and isinstance(data[0], tuple) else {}
                key = "".join(str(header.get("Message-ID", "")).split()) or f"uid:{uid.decode()}"
                self.keys[uid] = key
            if self.state.is_done(key) or self.next_try.get(key, 0) > time.time():
                continue
            _, data = imap.uid("fetch", uid, "(BODY.PEEK[])")
            if not data or not isinstance(data[0], tuple):
                continue
            self.handle(key, email.message_from_bytes(data[0][1], policy=policy.default), cfg)
        if not self.state.baselined:
            self.state.set_baselined()
        STATUS.pending = sum(1 for k in self.next_try if not self.state.is_done(k))
        if time.time() - self.last_beat > 1800:
            self.last_beat = time.time()
            log.info("Listener chal raha hai, Gmail check theek hai (har %d sec)", CHECK_EVERY)
        refresh_tray()

    def handle(self, key, msg, cfg):
        state = self.state
        age = mail_age_seconds(msg)
        if not state.baselined and age > 600:
            state.mark_done(key)   # pehli baar install: purani mail print nahi karni
            return
        subject = " ".join(str(msg.get("Subject", "")).split())
        match = SUBJECT_RE.fullmatch(subject)
        if not match:
            log.warning("Skip: subject galat -> %r (chahiye: 'PrintPost copies=1' se 5)", subject)
            state.mark_done(key)
            return
        sender = parseaddr(str(msg.get("From", "")))[1].lower()
        if sender != cfg["email"].strip().lower():
            log.warning("Skip: sender alag hai (%s)", sender)
            state.mark_done(key)
            return
        if cfg["secret"]:
            given = str(msg.get(SECRET_HEADER, "")).strip()
            if not hmac.compare_digest(given.encode(), cfg["secret"].encode()):
                notify("Bina/galat secret wali PrintPost mail ignore ki (koi bahari mail ho sakti hai).")
                state.mark_done(key)
                return
        elif not self.warned_nosecret:
            log.warning("Secret key set nahi hai - sirf sender check ho raha hai")
            self.warned_nosecret = True
        if age > int(cfg["expire_hours"]) * 3600:
            notify(f"Ek PrintPost mail {cfg['expire_hours']} ghante se purani thi, print nahi hui.")
            state.mark_done(key)
            return
        files = list(attachments(msg))
        if not files:
            log.warning("Skip: mail mein pdf/image attachment nahi mila")
            state.mark_done(key)
            return
        try:
            prepared = print_files(cfg, state, key, files, int(match[1]))
        except PermanentError as error:
            notify(f"Print nahi ho sakta: {error}")
            state.mark_done(key)
            return
        except Exception as error:  # printer unreachable etc. -> mail kabhi gum nahi hogi
            n = self.tries[key] = self.tries.get(key, 0) + 1
            delay = BACKOFF[min(n - 1, len(BACKOFF) - 1)]
            self.next_try[key] = time.time() + delay
            log.warning("Print fail (koshish %d): %s -> %d sec baad retry", n, error, delay)
            if n == 3:
                STATUS.problem = "Printer nahi mil raha"
                notify("Printer nahi mil raha. Printer ON/WiFi check karo, mail retry hoti rahegi.")
            return
        state.mark_done(key)
        self.tries.pop(key, None)
        self.next_try.pop(key, None)
        STATUS.last_print = f"{datetime.datetime.now():%H:%M} {prepared[0][0]}"
        if STATUS.problem.startswith("Printer"):
            STATUS.problem = ""
            notify("Printer wapas mil gaya, pending print ho gaya.")


# ---------------- tests (settings window ke liye) ----------------
def test_all(cfg):
    lines = []
    try:
        imap, folder = imap_connect(cfg)
        try:
            imap.logout()
        except Exception:
            pass
        lines.append(f"[OK] Gmail login theek hai (folder {folder})")
    except AuthError:
        lines.append("[FAIL] Gmail login fail: App Password / IMAP enabled check karo")
    except Exception as error:
        lines.append(f"[FAIL] Gmail: {error}")
    try:
        host, port, path = ipp_endpoint(cfg, force=True)
        _, attrs = ipp_get_attributes(host, port, path, ["printer-make-and-model", "printer-state"])
        lines.append(f"[OK] Printer mila: {attrs.get('printer-make-and-model', ['?'])[0]} ({host})")
    except Exception as error:
        lines.append(f"[FAIL] Printer: {error}")
    return "\n".join(lines)


def test_print(cfg):
    try:
        return "[OK] " + print_test_page(cfg)
    except Exception as error:
        return f"[FAIL] Test print: {error}"


# ---------------- Windows auto-start (admin nahi chahiye) ----------------
def set_autostart():
    if not IS_WIN:
        return
    try:
        import winreg
        if FROZEN:
            cmd = f'"{sys.executable}"'
        else:
            cmd = f'"{Path(sys.executable).with_name("pythonw.exe")}" "{Path(__file__).resolve()}"'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, APP, 0, winreg.REG_SZ, cmd)
    except Exception as error:
        log.warning("Auto-start set nahi hua: %s", error)


# ---------------- settings window ----------------
def settings_dialog(root, cfg, first_run=False):
    """Save par naya cfg lautata hai, cancel par None."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    win = tk.Toplevel(root)
    win.title("PrintPost Settings")
    win.resizable(False, False)
    win.attributes("-topmost", True)
    frame = ttk.Frame(win, padding=14)
    frame.grid()
    rows = [("Gmail address", "email", False), ("Gmail App Password", "app_password", True),
            ("Secret key (Netlify wali)", "secret", True), ("Printer IP (khali = auto)", "printer_ip", False),
            ("Max pages per mail", "max_pages", False), ("Mail kitne ghante tak retry", "expire_hours", False)]
    vars_ = {}
    for i, (label, key, hidden) in enumerate(rows):
        ttk.Label(frame, text=label).grid(row=i, column=0, sticky="w", pady=3, padx=(0, 10))
        var = tk.StringVar(value=str(cfg.get(key, "")))
        vars_[key] = var
        ttk.Entry(frame, textvariable=var, width=36, show="*" if hidden else "").grid(row=i, column=1, pady=3)
    out = tk.StringVar(value="Pehle 'Test' dabake dekho ki Gmail aur printer dono theek hain.")
    ttk.Label(frame, textvariable=out, wraplength=420, justify="left").grid(row=len(rows), column=0, columnspan=2,
                                                                            sticky="w", pady=10)
    result = {"cfg": None}

    def collect():
        new = dict(cfg)
        new["email"] = vars_["email"].get().strip()
        new["app_password"] = vars_["app_password"].get().replace(" ", "").strip()
        new["secret"] = vars_["secret"].get().strip()
        new["printer_ip"] = vars_["printer_ip"].get().strip()
        for key, default in (("max_pages", 5), ("expire_hours", 24)):
            try:
                new[key] = max(1, int(vars_[key].get()))
            except ValueError:
                new[key] = default
        return new

    def run_async(fn):
        box = []
        out.set("Check ho raha hai... (10-20 second lag sakte hain)")

        def work(values):
            try:
                box.append(fn(values))
            except Exception as error:
                box.append(f"[FAIL] {error}")

        threading.Thread(target=work, args=(collect(),), daemon=True).start()

        def poll():
            if box:
                out.set(box[0])
            else:
                win.after(250, poll)

        poll()

    def save():
        new = collect()
        if not new["email"] or not new["app_password"]:
            messagebox.showwarning(APP, "Gmail address aur App Password zaroori hain.", parent=win)
            return
        if not new["secret"] and not messagebox.askyesno(
                APP, "Secret key khali hai. Tab koi bhi bahari mail (spoof) print nikalwa sakta hai.\nPhir bhi save karein?",
                parent=win):
            return
        result["cfg"] = new
        win.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=len(rows) + 1, column=0, columnspan=2, sticky="e")
    ttk.Button(buttons, text="Test", command=lambda: run_async(test_all)).grid(row=0, column=0, padx=4)
    ttk.Button(buttons, text="Test print", command=lambda: run_async(test_print)).grid(row=0, column=1, padx=4)
    ttk.Button(buttons, text="Save & Start", command=save).grid(row=0, column=2, padx=4)
    ttk.Button(buttons, text="Cancel", command=win.destroy).grid(row=0, column=3, padx=4)
    win.protocol("WM_DELETE_WINDOW", win.destroy)
    root.wait_window(win)
    return result["cfg"]


# ---------------- single instance ----------------
def acquire_lock():
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", LOCK_PORT))
        sock.listen(2)
    except OSError:
        return None
    return sock


def lock_server(sock):
    while True:
        try:
            conn, _ = sock.accept()
            conn.close()
            UI.put("settings")
        except OSError:
            return


# ---------------- main ----------------
def main():
    global TRAY
    sock = acquire_lock()
    if sock is None:
        try:
            socket.create_connection(("127.0.0.1", LOCK_PORT), 2).close()   # chalu copy Settings kholegi
        except OSError:
            pass
        return
    threading.Thread(target=lock_server, args=(sock,), daemon=True).start()
    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()

    box = {"cfg": load_config()}
    state = State()
    if not configured(box["cfg"]):
        new = settings_dialog(root, box["cfg"], first_run=True)
        if not new:
            return
        save_config(new)
        box["cfg"] = new
    set_autostart()

    listener = Listener(lambda: box["cfg"], state)
    listener.start()

    if pystray:
        menu = pystray.Menu(
            pystray.MenuItem(lambda item: STATUS.text(), None, enabled=False),
            pystray.MenuItem(lambda item: "Resume" if STATUS.paused else "Pause", lambda i, x: UI.put("pause")),
            pystray.MenuItem("Settings", lambda i, x: UI.put("settings")),
            pystray.MenuItem("Test print", lambda i, x: UI.put("test")),
            pystray.MenuItem("Open log", lambda i, x: UI.put("log")),
            pystray.MenuItem("Exit", lambda i, x: UI.put("quit")))
        TRAY = pystray.Icon(APP, make_icon("#1a9e4b"), "PrintPost", menu)
        try:
            TRAY.run_detached()
        except Exception as error:
            log.warning("Tray icon nahi chala: %s", error)
            TRAY = None

    busy = {"settings": False}

    def pump():
        try:
            while True:
                action = UI.get_nowait()
                if action == "quit":
                    listener.stop_event.set()
                    if TRAY:
                        TRAY.stop()
                    root.destroy()
                    return
                if action == "pause":
                    STATUS.paused = not STATUS.paused
                    refresh_tray()
                elif action == "log" and IS_WIN:
                    os.startfile(LOG_FILE)
                elif action == "test":
                    threading.Thread(target=lambda: notify(test_print(box["cfg"])), daemon=True).start()
                elif action == "settings" and not busy["settings"]:
                    busy["settings"] = True
                    try:
                        new = settings_dialog(root, box["cfg"])
                        if new:
                            save_config(new)
                            box["cfg"] = new
                            _ep.clear()
                            listener.reconnect = True
                            listener.tries.clear()
                            listener.next_try.clear()
                    finally:
                        busy["settings"] = False
        except queue.Empty:
            pass
        root.after(200, pump)

    pump()
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as error:
        log.exception("Fatal error")
        msgbox(f"PrintPost crash ho gaya: {error!r}\nLog: {LOG_FILE}")

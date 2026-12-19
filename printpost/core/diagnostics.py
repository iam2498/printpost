"""Creates a support diagnostics .zip without any secrets."""
from __future__ import annotations

import json
import platform
import zipfile
from pathlib import Path

from printpost import APP_NAME, VERSION
from printpost.core.config import AppConfig, redact_config
from printpost.core.logging import DATA_DIR, LOG_FILE
from printpost.core.state import StateStore
from printpost.printing.base import list_windows_printers
from printpost.printing.manager import PrintManager


def create_diagnostics_zip(
    cfg: AppConfig,
    state: StateStore,
    print_manager: PrintManager,
    dest_path: Path | None = None,
) -> Path:
    """Bundles logs, redacted config, printer list, and backend status into a .zip."""
    if dest_path is None:
        dest_path = DATA_DIR / "PrintPost_Diagnostics.zip"
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    printers = list_windows_printers()
    backend_checks = {}
    for p in printers:
        backend_checks[p.name] = {
            b.name: b.is_available(cfg, p.name) for b in print_manager.backends
        }

    env_info = {
        "app": APP_NAME,
        "version": VERSION,
        "os": platform.platform(),
        "python": platform.python_version(),
        "printers": [p.__dict__ for p in printers],
        "backend_availability": backend_checks,
        "pending_jobs": [j.__dict__ for j in state.pending_jobs()],
    }

    with zipfile.ZipFile(dest_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("config_redacted.json", json.dumps(redact_config(cfg), indent=2, ensure_ascii=False))
        zf.writestr("environment.json", json.dumps(env_info, indent=2, ensure_ascii=False))
        for log_candidate in sorted(DATA_DIR.glob("printpost.log*")):
            if log_candidate.is_file():
                zf.write(log_candidate, arcname=f"logs/{log_candidate.name}")
        if not LOG_FILE.exists():
            zf.writestr("logs/README.txt", "No log file created yet.")

    return dest_path

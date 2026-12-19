# PrintPost Architecture

## Overview

PrintPost is a modular Windows desktop application (`PySide6` + `pypdfium2` + `Pillow` + `pywin32`) that polls a dedicated mailbox over IMAP and prints verified attachments to a chosen Windows printer using a strategy-based backend pipeline.

```text
+-------------------+      IMAP4_SSL (15s poll)     +------------------+
|  Dedicated Gmail  | <---------------------------- |   mail.poller    |
|  or IMAP Mailbox  |   (read-only, BODY.PEEK[])    +--------+---------+
+-------------------+                                        |
                                                             v
+-------------------+     DPAPI / Allowlist /       +------------------+
|   core.state      | <-- Auth-Results / PIN -----> |  security.auth   |
| (atomic JSON)     |     Lockout & Validator       +--------+---------+
+-------------------+                                        |
                                                             v
+-------------------+     Preferred + Fallback      +------------------+
|  printing.manager | ----------------------------> |  SumatraPDF /    |
|  (per-printer)    |   (unit-by-unit progress)     |  GDI / IPP / RAW |
+-------------------+                               +------------------+
```

## Key Design Decisions

1. **Security First**:
   - Secrets (`app_password`, `pin`) are encrypted at rest with Windows DPAPI (`CryptProtectData`) and scrubbed from logs via `SecretRedactingFilter`.
   - Emails must pass **all** checks: sender allowlist -> `Authentication-Results` (`dkim=pass` or `spf=pass` aligned with sender domain) -> constant-time PIN match in subject.
   - 5 wrong-PIN attempts from a sender within 1 hour trigger a 24-hour sender lockout.
2. **Zero Lost & Zero Duplicate Jobs**:
   - `StateStore` writes `state.json` atomically (`os.replace` over `.tmp`), tracking `done` Message-IDs, `baselined` flag, job history, and per-page/per-copy `progress`.
   - If a 10-page job fails on page 6, the next retry resumes at page 6.
3. **Resilient Printing**:
   - Each printer stores its confirmed backend from the 10 cm / 5 cm calibration test.
   - `PrintManager` tries the remembered backend first and falls back across `[SumatraPDF -> GDI -> IPP -> Spooler]`, recording the winning backend in job history.
4. **Sleep/Wake & Single Instance**:
   - `SetThreadExecutionState` prevents idle sleep; `WM_POWERBROADCAST` (`PBT_APMRESUMESUSPEND`) triggers immediate IMAP reconnect on wake.
   - Localhost TCP socket `47662` enforces single-instance and raises the existing Dashboard on re-launch.

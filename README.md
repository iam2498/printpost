# PrintPost — Print from Anywhere via Email (Windows 10/11)

**PrintPost** lets anyone turn a Windows 10/11 PC and its connected printer (USB, Wi-Fi/Network, or Shared) into a **"Print from Anywhere"** printer.  
Just send an email with a PDF or photo attached, and PrintPost prints it automatically—even if the printer was turned off when you sent the email.

---

## Key Features

- **Universal Printer Support (4 Print Backends + Auto-Detect):**
  1. **SumatraPDF** (silent PDF printing; images converted to PDF)
  2. **Windows GDI** (driver printing with `PHYSICALWIDTH`/`PHYSICALOFFSET` & banded drawing)
  3. **Direct IPP 2.0** (auto-discovers printer IP from Windows port)
  4. **Windows Spooler (RAW)** fallback  
  *Remembers the best backend per printer using a 10 cm / 5 cm calibration test page.*
- **Never Loses a Job (Offline Retry & Resume):**
  - If the printer is OFF or network is down, jobs retry with exponential backoff for up to 24 hours (configurable).
  - Multi-page jobs resume from the exact failed page without printing duplicates.
  - Survives PC reboots and sleep/wake (`WM_POWERBROADCAST` auto-reconnect).
- **Zero-Trust Email Security:**
  - **Allowed Sender List** (only approved email addresses can print)
  - **DKIM / SPF Verification** (`Authentication-Results` domain alignment check)
  - **Secret PIN in Subject** (constant-time check + optional 24h lockout after 5 wrong PINs in 1 hour)
  - **Encrypted Secrets:** Passwords & PIN are encrypted at rest with **Windows DPAPI** and scrubbed from logs.
  - **Untrusted Attachment Protection:** Rejects executables/macros and password-protected/corrupt PDFs without retry loops.
- **No Terminal Needed for End Users:**
  - 5-step First-Run Setup Wizard, System Tray icon (Green / Orange / Red), Dashboard with job history, Retry/Cancel, Test Page, and 1-click Diagnostics `.zip`.

---

## 1. Installation

### Option A: End-User Install (Recommended, No Admin Required)
1. Download `PrintPost-Setup-1.0.0.exe` (or extract `PrintPost-portable.zip`) from Releases / `dist\`.
2. Run the installer (installs per-user to `%LOCALAPPDATA%\Programs\PrintPost`) or double-click `PrintPost.exe`.
3. Optionally enable **Start with Windows** during install or in the Setup Wizard.

### Option B: Run from Source (Developers)
Requirements: **Windows 10/11** and **Python 3.12+**

```powershell
git clone https://github.com/iam2498/printpost.git
cd printpost
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python run.py
```

---

## 2. Gmail Setup (2-Step Verification + App Password)

PrintPost uses a dedicated Gmail (or IMAP) account to receive print requests:

1. Open your Google Account Security page: <https://myaccount.google.com/security>
2. Turn **ON** **2-Step Verification**.
3. Search for **App passwords** in Google Account settings, create one for **Mail** → **Windows Computer**, and copy the **16-character App Password**.
4. Open Gmail in a browser → **Settings (gear icon) → See all settings → Forwarding and POP/IMAP** → select **Enable IMAP** → **Save Changes**.

*(Note: You can also use any standard IMAP server by choosing **Other IMAP Server** in Step 1 of the Wizard.)*

---

## 3. First-Run Wizard Setup (5 Steps)

When you launch PrintPost for the first time, the Setup Wizard guides you through:

1. **Mailbox:** Choose **Gmail + App Password** (or Other IMAP), enter your email + App Password, and click **Test Login**.
2. **Printer:** Select your Windows printer and click **Auto-detect Best Method (Prints Test Page)**. PrintPost prints a calibration page with **10 cm** and **5 cm** squares and asks if it printed cleanly, then saves the winning backend for that printer.
3. **Security:** Enter **Allowed Sender Emails** (comma-separated, e.g. `you@gmail.com, staff@company.com`), set your **Print PIN** (e.g. `4821`), and configure max pages / copies / file size limits.
4. **Rules:** Pick allowed file types (`PDF`, `JPG`, `PNG`, `WEBP`), paper size (`A4`, `Letter`, `Auto`), Color/Grayscale, and Duplex.
5. **Summary:** Review your exact email format and copy the instructions to your phone.

---

## 4. How to Use (Email Format)

Send an email from any **Allowed Sender** address to your PrintPost mailbox:

- **To:** Your PrintPost Gmail/IMAP address
- **Subject:** `PRINT <PIN> copies=<N>`
  - Example (1 copy): `PRINT 4821` or `PRINT 4821 copies=1`
  - Example (2 copies): `PRINT 4821 copies=2`
- **Attachment:** PDF, JPG, PNG, or WEBP

### Tray Icon & Dashboard
- **Green Tray Icon:** Connected & listening (checks every 15 seconds)
- **Orange Tray Icon:** Paused
- **Red Tray Icon:** Mail login failed or printer unreachable for 3+ attempts
- Double-click the tray icon to open the **Dashboard** (live status, job history, **Retry / Cancel**, **Send Test Page**, and **Diagnostics (.zip)**).

---

## 5. Building the Windows `.exe` & Installer

*(Optional)* To bundle SumatraPDF as Backend A, place `SumatraPDF.exe` at `assets\sumatra\SumatraPDF.exe`.

Run `build.bat` (or double-click it):

```bat
build.bat
```

Outputs in `dist\`:
- `dist\PrintPost\PrintPost.exe` (`--onedir` bundle)
- `dist\PrintPost-portable.zip` (portable archive)
- `dist\PrintPost-Setup-1.0.0.exe` (created automatically if Inno Setup 6 is installed)

---

## 6. Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

- Unit & integration tests cover DPAPI encryption, sender allowlist, DKIM/SPF checks, PIN lockout, attachment validation, Hindi/Gujarati filenames, fake-IMAP retry/resume, backend fallback, and a local fake-IPP printer server.
- See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/MANUAL_QA_CHECKLIST.md](docs/MANUAL_QA_CHECKLIST.md) for architecture details and full manual QA scenarios.

---

## 7. Troubleshooting & Known Limitations

- **Outlook / Microsoft 365 OAuth:** Not currently supported (Microsoft disables basic IMAP passwords and requires OAuth2).
- **Windows SmartScreen Warning:** Unsigned builds may trigger *"Windows protected your PC"* on first run. Click **More info → Run anyway**.
- **Half-size or clipped prints:** Open **Settings** or re-run **Auto-detect Best Method** in the Wizard to switch between `SumatraPDF`, `Windows GDI`, `Direct IPP`, and `Windows Spooler`.
- **Where data is stored:** Settings, state, and rotating logs are stored in `%APPDATA%\PrintPost\` (`config.json`, `state.json`, `printpost.log`).

# PrintPost Manual QA Checklist

Test each scenario before releasing a new build:

## Environments & Printer Types
- [ ] **Windows 10 (22H2)** fresh user account (non-admin install via `PrintPost-Setup.exe`)
- [ ] **Windows 11 (23H2/24H2)** fresh user account (high-DPI 150% + Dark Mode + Light Mode)
- [ ] **USB Printer** (e.g., HP/Canon/Brother via USB001)
- [ ] **Network Printer** (TCP/IP port with Direct IPP and/or GDI)
- [ ] **Windows Shared Printer** (`\\SERVER\PrinterName`)

## Document & Image Edge Cases
- [ ] **1-page PDF** (A4 & Letter)
- [ ] **20-page PDF** (verify `max_pages` rejection when over limit; verify all 20 pages print when within limit)
- [ ] **Landscape PDF & Landscape Photo** (auto-rotated, not clipped)
- [ ] **Large phone photo with EXIF rotation** (prints upright, not sideways)
- [ ] **PNG with transparency** (transparent background renders white, not solid black)
- [ ] **Gujarati / Hindi filenames** (e.g. `રસીદ_बिल.pdf` — prints cleanly and displays properly in Dashboard)
- [ ] **Calibration Test Page** (10 cm and 5 cm squares measure accurately, not half-size)

## Reliability & Recovery
- [ ] **Printer OFF for 1 hour then ON**: job stays `pending` in Dashboard, retries with backoff, prints **exactly once** when printer comes back ON
- [ ] **Mid-job printer disconnect**: multi-page job resumes from the failed page without reprinting already-printed pages
- [ ] **PC Sleep / Wake**: put PC to sleep, send a print email, wake PC -> reconnects immediately and prints

## Security & Error Handling
- [ ] **Wrong App Password / Revoked App Password**: tray turns red, notification shown, no crash or popup storm
- [ ] **Non-allowed sender**: email is ignored and never printed
- [ ] **Spoofed sender (`dkim=fail` / `spf=fail`)**: email is ignored and logged
- [ ] **Wrong PIN 5 times in 1 hour**: sender is locked out for 24 hours and user is notified
- [ ] **Password-protected / corrupt PDF**: rejected immediately with tray notification (no retry loop)
- [ ] **Diagnostics `.zip`**: contains logs, redacted config (no password/PIN), and printer list

# Known Issues

## Blocked by missing external inputs

1. **Google Drive live authorization** — BLOCKED. The OAuth code is implemented, but no user-supplied OAuth client JSON, account consent, or credentials were available.
2. **Public HTTPS receipt links** — BLOCKED. The local service works; a public domain, hosting, and TLS certificate are required.
3. **Android real-device install test** — BLOCKED. The connected device reported `unauthorized`.
4. **NSIS installer** — BLOCKED. The installer script was updated, but `makensis.exe` was not installed.
5. **Production signing** — BLOCKED. The Android APK uses a debug key. No organization release key or certificate was supplied.
6. **Multi-account Drive quotas** — NOT IMPLEMENTED beyond per-account token files. Live quota reporting requires connected accounts.

## Remaining implementation limits

- Android offline queue covers student and payment creates; it is not a full local database for every module.
- Mobile generic records screens are read-oriented; full CRUD remains in the desktop app.
- Receipt and API service is local by default; LAN use requires `0.0.0.0` and firewall access.
- Android token storage uses `SharedPreferences`; Keystore-backed encryption is not implemented.
- Website `https://merodriving.com/` was not verified as belonging to Namaste Buddha Motor Driving Center.

## Production caution

Do not launch the new candidate EXE against the production database until a final manual login and payment test is performed. The original production binaries remain preserved in the verified backup.

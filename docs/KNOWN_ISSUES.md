# Known Issues

## Blocked by missing external inputs

1. **Google Drive live authorization** — BLOCKED. The OAuth code is implemented, but no user-supplied OAuth client JSON, account consent, or credentials were available. The code now verifies Google OIDC identity, creates the `NAMASTE BUDDHA` folder tree, supports upload/hash verification, and reports per-account quota; none of that can be labelled CONNECTED or BACKED UP until a real Drive round-trip passes.
2. **Public HTTPS receipt links** — BLOCKED. The local service works; a public domain, hosting, and TLS certificate are required.
3. **Android real-device install test** — BLOCKED. The connected device reported `unauthorized`.
4. **NSIS installer** — BLOCKED. The installer script was updated, but `makensis.exe` was not installed.
5. **Production signing** — BLOCKED. The Android APK uses a debug key. No organization release key or certificate was supplied.
6. **Multi-account Drive quotas** — NOT IMPLEMENTED beyond per-account token files. Live quota reporting requires connected accounts.

## Remaining implementation limits

- Local cross-device semantics are tested through the API and desktop SQLite; real Android disconnect/reconnect/conflict behavior remains NOT TESTED.
- Android offline queue covers student and payment creates; it is not a full local database for every module.
- Old `%APPDATA%\NamasteBuddhaERP` files remain only as rollback copies; the app now uses the project/data folder.
- The unsigned frozen EXE was being terminated by the OS after a few minutes; the launcher now prefers the signed `pythonw.exe` source runtime, with keep-alive and an EXE fallback.
- Mobile generic records screens are read-oriented; full CRUD remains in the desktop app.
- Receipt and API service is local by default; LAN use requires `0.0.0.0` and firewall access.
- Android token storage uses `SharedPreferences`; Keystore-backed encryption is not implemented.
- Website `https://merodriving.com/` was not verified as belonging to Namaste Buddha Motor Driving Center.

## Production caution

Do not launch the new candidate EXE against the production database until a final manual login and payment test is performed. The original production binaries remain preserved in the verified backup.

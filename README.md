# Namaste Buddha

Namaste Buddha is an offline-first desktop management application for Namaste Buddha Motor Driving Center. The visible software name is **Namaste Buddha** only; no ERP suffix and no version number are shown in the interface, window title, receipts, reports, or Android app.

## Run

Desktop candidate build:

```text
D:\NamasteBuddhaERP\dist\NamasteBuddha\NamasteBuddha.exe
```

The live development database is not part of this deployment package. On first launch, the app creates or migrates the local database under the project folder (for the desktop build, `erp.db`, `receipts`, `admission_forms`, `backups`, and `cloud_tokens` are kept in the project/data folder) and shows the secure first-run administrator setup if no account exists.

Android debug-signed candidate:

```text
D:\NamasteBuddhaERP\android\NamasteBuddha.apk
```

The Android app connects to the same local service used by the desktop app. The desktop app starts a receipt and mobile API service on `127.0.0.1:8787` by default. For a phone on the same LAN, configure the desktop bind address to `0.0.0.0`, allow the port through the Windows firewall, and set the receipt QR base URL to the PC LAN address.

See `docs/FINAL_STATUS_REPORT.md` for the exact implementation, testing, deployment, blocked, and not-implemented status.

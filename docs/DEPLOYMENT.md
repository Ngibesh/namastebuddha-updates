# Deployment

## Desktop

Launch:

```text
D:\NamasteBuddhaERP\dist\NamasteBuddha\NamasteBuddha.exe
```

The database and related local files are stored in the project/data folder. For the desktop build, the database is `erp.db`, with `receipts`, `admission_forms`, `backups`, `cloud_tokens`, and `reports` in the same data area.

On first run, create the administrator. Do not use a default password.

## Local receipt and mobile service

The desktop app starts the local service automatically. Defaults:

```text
Host: 127.0.0.1
Port: 8787
Health: http://127.0.0.1:8787/health
Receipt page: /receipts/{token}
Receipt image: /receipts/{token}/image.png
Receipt PDF: /receipts/{token}/download.pdf
```

For phones on the same network:

1. In desktop Settings > Printer & receipt, set bind address to `0.0.0.0`.
2. Set the QR base URL to the PC LAN address, for example `http://192.168.1.20:8787`.
3. Allow the port through Windows Firewall.
4. Restart the desktop app.
5. In the Android app, enter the same server address and sign in.

## Install package

Use the install package:

```text
D:\NamasteBuddhaERP\Namaste Install.zip
```

Extract it, then run `Install Namaste Buddha.bat` to copy the app to `C:\Namaste Buddha\NamasteBuddha` and create the desktop shortcut. Use `Uninstall Namaste Buddha.bat` to remove app files without deleting data.

For Android, install:

```text
D:\NamasteBuddhaERP\Namaste Install.apk
```

or the same APK at `android\NamasteBuddha.apk`.

The APK is debug-signed and signature-verified. It has not been installed on a real device in this environment.

## Cloud backup

Cloud folder backup is ready and testable. Choose a Drive, OneDrive, or Dropbox synced folder in Settings > Cloud Backup.

Google Drive API upload requires the user's own OAuth Desktop client JSON. No credentials, refresh tokens, or account tokens are bundled.

## Production gate

Before production use:

1. Launch the candidate EXE in a non-production environment.
2. Sign in with a test administrator.
3. Create a synthetic student, enrollment, payment, receipt, and backup.
4. Restore the backup.
5. Test Android login and receipt download over LAN.
6. Only then replace the production shortcut.

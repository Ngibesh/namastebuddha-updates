# Google Drive OAuth Setup

## Required from the administrator

1. Create a Google Cloud project.
2. Enable Google Drive API.
3. Create an OAuth Desktop client.
4. Save the client JSON in the project/data folder (default `google_client_secret.json`) or select it in Settings > Cloud Backup.
5. In the app, use Connect account for each account label.

## What the app does

- Opens Google OAuth with `drive.file` scope and offline access.
- Exchanges the code for tokens.
- Calls Google OIDC userinfo and stores only the verified email in the token file.
- Requests actual Drive quota via `/drive/v3/about`.
- Uploads backups to `NAMASTE BUDDHA/DATABASE_BACKUPS`.
- Verifies uploads by downloading and comparing SHA-256.

## Security notes

- Do not commit `google_client_secret.json` or `cloud_tokens/` to git.
- Do not use auto-generated or copied refresh tokens.
- Reauthorize if Google reports `invalid_grant`, revoked access, or a 401 during Drive calls.

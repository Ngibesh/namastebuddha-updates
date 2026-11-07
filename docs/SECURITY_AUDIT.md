# Security Audit

## Authentication

- Passwords use bcrypt. PBKDF2 remains as a fallback.
- Legacy SHA-256 password hashes are upgraded after successful login and force a password change.
- The app no longer resets the administrator on every startup.
- There are no prefilled login credentials.
- First-run setup requires the user to create the administrator.
- Five failed attempts lock an account for 15 minutes.
- Navigation, shortcuts, dashboard access, and forced password changes are guarded by the password-change flag.
- User accounts can be added, disabled, or have passwords reset. Disabling restores audit continuity; the user record is not deleted.
- At least one active Super Administrator must remain.

## Password policy

The policy requires a minimum of 10 characters with upper/lower case letters and a number.

## API sessions

- Mobile login creates a random bearer token.
- Only the token hash is stored in `api_sessions`.
- Tokens expire after 30 days.
- Logout deletes the server-side session.
- API endpoints require an Authorization header.

## Receipt endpoint

- Receipt tokens are random and unguessable.
- Receipt pages are served with no-store and noindex headers.
- Invalid tokens return 404 and do not expose receipts.

## Remaining hardening

- Android stores its bearer token in standard `SharedPreferences`; no Android Keystore-backed encryption is used.
- The local service binds to localhost by default. Enabling LAN binding requires firewall and network trust decisions.
- Google OAuth tokens require user-supplied client credentials and secure OS storage should be added before production rollout.
- The Android APK and desktop EXE are not production-signed with the organization's release key.

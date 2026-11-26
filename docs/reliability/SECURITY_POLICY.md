# Security Policy

## Credentials

- Cloudflare/R2 credentials are rotated. Values are supplied only as transient
  environment variables (`CF_API_TOKEN`, `CF_ACCOUNT_ID`) and removed after use.
- No credential value is written to source, docs, logs, JSON reports, the APK,
  or git. The collector explicitly flags `CF_API_TOKEN`, `CF_ACCOUNT_ID`, and
  `ONEDRIVE_CLIENT_SECRET` if present in its environment.
- `ops/token_found.txt` must remain absent; its presence is a hard-fail check.
- The script `ops/find_pasted_token.py` is never run.

## Authentication and authorization

- API requests pass through `_api_permission_gate` in `server.py`.
- Section visibility in `mobile.html` follows `data-perm` / `routeAllowed()` /
  `applyUserScope()`; unmarked permissions hide sections, including More.
- Never disable authentication to work around a failure.
- Issued-by attribution is **server-set** from the signed-in user; client
  payloads cannot spoof it.

## Data protection

- HTTPS/TLS for transport. OneDrive tokens are DPAPI-encrypted at rest
  (`onedrive_sync.py`), with fail-closed storage when DPAPI is unavailable.
- Student phone numbers, financial records, receipts and invoices are not
  placed in live notification payloads. `SyncEvent.safe_notification()` emits
  identifiers only; clients fetch detail through the authorized API.
- Incident records pass through `IncidentStore.sanitize()` which strips keys
  containing password/token/secret/api_key.
- Reversible encoding is not encryption; encryption does not replace
  authorization or backups.

## Logging

Do not log passwords, access tokens, private keys, full payment details, or
unnecessary student personal information. Background API checks stay silent;
login failures remain inline with a global reconnect path.

## Hard-fail security checks

Broken authentication, exposed credentials, or altered access control force
`CRITICAL` and cap the score at 69 regardless of other checks.

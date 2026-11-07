# Critical QA Addendum — Administrator Identity, Google Drive, and Cross-Device Validation

## A. Primary administrator identity

Implemented:

- The intended initial Super Administrator email is stored as the setting `primary_admin_email`:
  `ngibeshlamamoktan@gmail.com`.
- It is not used to grant privileges by itself.
- ERP access still requires a valid local administrator account and password.
- Google identity is verified through Google OIDC userinfo after OAuth.
- A Super Administrator can change the primary email only after:
  1. entering the current password,
  2. entering and confirming the new email,
  3. accepting a confirmation dialog,
  4. having the change written to the audit log,
  5. having all API sessions revoked,
  6. having local Google tokens for the old email disconnected.

Tested locally:

- Fresh database creates `primary_admin_email`.
- No Google account is connected without credentials.

Not tested:

- Real Google identity authorization.
- Email transfer between two real Google accounts.

## B. Google Drive connection acceptance test

Status: **BLOCKED / NOT CONNECTED**

No OAuth client JSON, account consent, or token was available in this environment.

| Acceptance step | Required evidence before marking TESTED/CONNECTED |
|---|---|
| Connect `ngibeshlamamoktan@gmail.com` | OAuth consent and verified Google userinfo |
| Verify returned identity | Google `email` and `email_verified` |
| Confirm Drive API authorization | Successful Drive API operation |
| Create root folder | `NAMASTE BUDDHA` exists in the account |
| Create subfolders | `DATABASE_BACKUPS`, `STUDENT_RECORDS`, `ADMISSION_FORMS`, `PAYMENT_RECEIPTS`, `EXPENSE_RECEIPTS`, `CERTIFICATES`, `REPORTS`, `COMPANY_ASSETS`, `APPLICATION_CONFIG`, `AUDIT_LOGS`, `VERSIONED_SNAPSHOTS` |
| Upload test file | Remote file exists |
| Download same file | Downloaded bytes available |
| Hash comparison | SHA-256 of source and round-trip file match |
| Delete test file | Remote deletion confirmed only after hash verification |
| Actual quota | `GET /drive/v3/about?fields=storageQuota` limit and usage |
| Second account | Separate OAuth identity and quota |
| Second-account upload/restore | Successful round-trip |
| Disconnect/reauthorize | Token removal and reconnect behavior |
| Expired/revoked token | Refresh/reconnect error path verified |

Implemented code:

- `GoogleDriveClient.verify_identity()`
- `GoogleDriveClient.storage_quota()`
- `GoogleDriveClient.ensure_backup_structure()`
- `GoogleDriveClient.upload_verified()`
- `GoogleDriveClient.download_raw()`
- `GoogleDriveClient.delete_file()`
- `GoogleDriveClient.disconnect()`
- `storage_overview()`

Do not mark Google Drive as connected or backed up until a real upload has been downloaded and hash-verified.

## C. Multi-account storage QA

Implemented:

- Per-account token files.
- Verified identity email per account.
- Per-account quota, usage, remaining bytes, and connection state through `storage_overview()`.
- Combined values are sums of verified quotas only.

Not implemented:

- Live per-account quota reporting.
- Backup priority scheduler.
- Google-pooled storage accounting. Do **not** represent multiple personal quotas as one pooled subscription.

## D. Cross-device QA

Local cross-device semantics test passed:

1. Student created directly in desktop SQLite.
2. Same student ID/admission number visible via mobile API.
3. Payment created via API.
4. Desktop ledger sees the same payment ID, receipt number, amount, and status.
5. Duplicate payment idempotency key returns the same payment.

Android device-level disconnect/reconnect/conflict test is **NOT TESTED** because the attached device is unauthorized.

## E. Final acceptance terminology

Use only these labels:

- **IMPLEMENTED**: code exists.
- **TESTED**: acceptance test was executed.
- **CONNECTED**: OAuth succeeded and a real API call worked.
- **SYNCHRONIZED**: same record ID/version compared across devices.
- **BACKED UP**: upload was downloaded and hash-verified.
- **RESTORED**: recovery produced the expected dataset.
- **DEPLOYED**: installed or published in the actual production environment.
- **BLOCKED**: missing credentials, device, hosting, or signing material.

Google Drive is currently **IMPLEMENTED** and **BLOCKED**, not connected, tested, backed up, or restored.

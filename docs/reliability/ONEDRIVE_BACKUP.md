# OneDrive Backup and Transfer

## Role

OneDrive is a **backup / document-transfer destination only**. It is not the
live database and must never be a shared file that multiple clients overwrite
every second. The authoritative store remains `erp.db` behind the API.

## Implementation

`onedrive_sync.py` provides:

- device-code OAuth flow with Microsoft Graph;
- DPAPI-encrypted token storage under `cloud_tokens/` (fail-closed if DPAPI is
  unavailable);
- SHA-256 verification of uploaded objects by downloading and comparing
  checksums;
- retry-friendly, idempotent upload helpers.

## Status values

`QUEUED`, `RUNNING`, `UPLOADED`, `VERIFIED`, `FAILED`, `RESTORE_TESTED`.

`VERIFIED` is only allowed after a checksum/integrity match. `RESTORE_TESTED`
requires an actual restore drill.

## Current status

| Item | Status | Evidence |
| --- | --- | --- |
| Client code and token storage | VERIFIED (source) | `onedrive_sync.py` |
| Live OneDrive connection | UNKNOWN | no token in this environment |
| End-to-end upload + checksum verification | UNVERIFIED | credentials not available |
| Restore drill | UNVERIFIED | not executed |
| Backup encryption at rest locally | PARTIAL | DPAPI protects tokens; backup file encryption not yet implemented |

## Required before production backup claims

1. Connect an authorized account via the supported API.
2. Run a scheduled backup of a verified SQLite snapshot.
3. Confirm remote checksum match and record `VERIFIED`.
4. Perform a restore drill into a separate file, then record `RESTORE_TESTED`.
5. Define retention and ensure secrets are excluded from configuration backups.

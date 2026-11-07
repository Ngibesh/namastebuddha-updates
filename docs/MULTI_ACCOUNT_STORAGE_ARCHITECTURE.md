# Multi-Account Storage Architecture

## Concept

Each Google account has an independent OAuth authorization, identity, quota, usage, and lifecycle. The app never treats personal quotas as pooled by Google. Combined totals shown in the app are sums of verified per-account values only.

## Data model

- `storage_accounts`: label, email, role, priority, enabled/auto flags, allocation limit, categories, status, errors, and timestamps.
- `drive_jobs`: category, file path/name, SHA-256, status, account label, Drive file ID, attempts, errors, source entity/ID, and timestamps.
- `cloud_config.json`: OAuth client path, account metadata, allocation strategy, and thresholds.
- `cloud_tokens/token_<label>.json`: per-account OAuth tokens (access/refresh, client ID/secret, verified email).

## Folder tree

Every connected account gets the same private structure under `NAMASTE BUDDHA`:

`DATABASE_BACKUPS`, `DATABASE_SNAPSHOTS`, `STUDENT_RECORDS`, `ADMISSION_FORMS`, `PAYMENT_RECEIPTS`, `EXPENSE_RECEIPTS`, `CERTIFICATES`, `REPORTS`, `COMPANY_ASSETS`, `APPLICATION_CONFIG`, `AUDIT_LOGS`, `VERSIONED_SNAPSHOTS`, `SYNC_ARCHIVES`.

## Safety rules

- No Google password is stored or requested.
- A file is only SYNCED after upload, download, and SHA-256 comparison.
- A full/revoked account does not block other accounts.
- Jobs remain queued locally when all accounts are unavailable.

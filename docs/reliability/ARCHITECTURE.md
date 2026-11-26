# Namaste Buddha ERP — Reliability Architecture

Status: **DRAFT / EVIDENCE-BASED** — describes the current source tree and the
target reliability design. It does not claim deployed or device-verified status.

## 1. Source of truth

| Component | Role | Authority |
| --- | --- | --- |
| `erp.db` (SQLite, WAL) | Primary transactional database | **Authoritative** for students, payments, attendance, courses |
| `server.py` | FastAPI-style authenticated API | Validates and commits writes; owns permission gate |
| `main.py` | Desktop Tkinter software | Client of the same database/API |
| `mobile.html` | Android APK / PWA / iOS-ready PWA UI | Client; offline queue target (see SYNC_PROTOCOL.md) |
| `database.py` | Additive migrations, schema v10 | Schema owner; idempotent, no destructive drops |
| Cloudflare Pages | Static update site / QR landing | Delivery only, not data |
| OneDrive | Backups and document transfer | **Not** the live database |

## 2. Pipeline

```
CLIENT (web / APK / PWA)
   |  mutation + idempotency key
   v
LOCAL OUTBOX (target; current durable shell in reliability.py)
   |  authenticated API request
   v
server.py  -> permission gate -> database transaction
   |                              |
   |                              +--> sync_outbox (durable, idempotency_key UNIQUE)
   v
event dispatcher (target) -> live delivery (WebSocket/SSE target, HTTP fallback)
   |
   v
clients fetch authorized detail; notification carries identifiers only
```

Backups: `erp.db` snapshot -> checksum -> OneDrive (encrypted) -> verify -> retention.
OneDrive is never used as a shared live file that devices overwrite.

## 3. Current implementation status

| Layer | State | Evidence |
| --- | --- | --- |
| Database integrity | VERIFIED | `PRAGMA integrity_check = ok` in `RELIABILITY_REPORT.json` |
| Additive schema v10 attribution | VERIFIED | columns present on 12 tables; hash in `BACKUP_VERIFICATION.md` |
| API permission gate | VERIFIED (source) | `_api_permission_gate` present in `server.py` |
| Reliability primitives | VERIFIED (unit) | `ops/test_reliability.py` — 8 tests, 0 failures |
| Durable `sync_outbox` table | VERIFIED (schema) | table with `idempotency_key UNIQUE` exists |
| Dry-run outbox worker (dedupe/retry/circuit) | VERIFIED (unit + dry run) | `ops/test_sync_worker.py` — 3 tests, 0 failures; `SYNC_DRY_RUN.json` |
| Admin reliability status | VERIFIED | admin 200 / staff 403 / anon 401 on both ports |
| Live WebSocket/SSE dispatcher | UNVERIFIED / TARGET | not wired to production in this batch |
| Offline-first device queue | UNVERIFIED / TARGET | shell only; no device persistence proof |
| Push notification delivery | UNVERIFIED | no physical-device delivery test |
| Native signed IPA | BLOCKED | Windows cannot sign with Xcode/Apple certs |
| Physical-device QA | UNVERIFIED | no device available in this environment |

## 4. Failure isolation

- A failed check is recorded with `status` and `evidence`; it never becomes a
  green score by default.
- Critical integrity/security failures cap the score at 69 and force `CRITICAL`.
- Circuit breaker (`reliability.py`) stops flooding a failing dependency; the
  local record is preserved, not discarded.
- Agents are deterministic advisory roles. Production writes require the
  approval gate described in `AGENT_ROLES.md`.

## 5. Honest limits

No system can guarantee zero crashes, zero errors, or one-second delivery on
every network/device. Targets are stated as targets; measured values come only
from `docs/reliability/RELIABILITY_REPORT.json` and named test logs.

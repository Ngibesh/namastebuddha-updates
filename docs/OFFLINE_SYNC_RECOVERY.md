# Offline Sync Recovery

## Offline behavior

- Desktop continues using local SQLite.
- Android queues student and payment creates in local preferences.
- Payments include idempotency keys.
- `sync_outbox` and `drive_jobs` remain durable across restarts.

## Reconnect behavior

1. Detect online/API health.
2. Reauthenticate if a token expired.
3. Poll `/api/events`.
4. Process queued creates and Drive jobs.
5. Mark jobs synchronized only after SHA-256 verification.
6. Retry failed jobs with backoff until evaluator limit (5 attempts) is reached.

Financial payments are never re-posted as new payments on retry; idempotency keys prevent duplicate financial events.

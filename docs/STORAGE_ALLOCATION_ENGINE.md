# Storage Allocation Engine

Strategies:

- `least-used-first`: lowest usage percentage wins.
- `priority-based` / `primary-first`: priority wins, then usage.
- `capacity-aware`: most remaining bytes wins.
- Manual account: administrator chooses one account.

Thresholds are editable: warning 75%, critical 90%, stop 95% by default. An account at or above the stop threshold is skipped for automatic allocation.

Before upload the engine checks:

1. Account connected and enabled.
2. Category scope.
3. Actual Drive availability.
4. Allocation limit.
5. File size against remaining quota.

If no account is eligible, the job stays `RETRY_SCHEDULED` and is not lost.

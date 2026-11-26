# Android Sync Architecture

The Android application combines a native Java security/storage/replay core with the shared `mobile.html` ERP interface. It uses the same FastAPI/SQLite service as the desktop application. The interface is a WebView; the offline, cryptographic, scheduling, and update components are native Java.

## Online and offline layers

- Online requests use the discovered ERP origin. Method A is private LAN HTTP; Method B is public HTTPS through the current quick tunnel.
- `OfflineStore` persists scoped reads, queued mutations, snapshots, seed data, and overlays in transactional SQLite schema v4 with WAL mode.
- Stable idempotency keys protect retried creates. Queue-linked overlays stay visible until exact server acknowledgement.
- `NativeErp` and `ReplayEngine` durably replay only routes with proven server idempotency: student, enrollment, payment, and billing creates.
- Dirty forms suppress realtime/replay refreshes. Signed-out, local-only, hidden, or invalid-scope sessions fail closed instead of mixing users' cached data.
- Web seed refresh runs every 60 seconds, web queue replay every 15 seconds while online, and authenticated native snapshots every 30 seconds. Android also has a 15-minute periodic fallback plus an immediate one-shot job.

## OneDrive device relay

The canonical file protocol uses HMAC-signed envelopes/journals, immutable request IDs, per-device enrolment, expiry/revocation checks, acknowledgements, idempotency conflict detection, and durable SQLite staging/apply. Paths are under `Namaste Buddha ERP/DEVICE_RELAY/v1`.

Backend delta schema 2 adds signed generation and page metadata for complete multipage baselines and ordered deltas. Envelopes, journals, acknowledgements, receipts, and signing domains remain v1-compatible. Update/delete entries require a positive `base_revision`.

Current limits:

- Outbound Android journals must not claim update/delete support until their focused v2 contract tests pass.
- Baseline selection must validate one complete generation, common bindings, exact page indexes/count, and a single final-page completion marker.
- Financial safeguards remain mandatory: recorded advances/deposits and immutable payment events cannot be rewritten by an offline projection.
- Live synchronization requires an owner-authorized OneDrive account and verified device enrolment. Local file copies do not prove a connected relay.

## Security and updates

- Session tokens and protected offline values use Android Keystore AES-GCM with encrypted migration.
- The JavaScript bridge is origin-scoped and uses nonce/document-scoped prompt promises.
- Public origins require HTTPS. Private LAN/loopback HTTP is allowed only for Method A and remains untrusted without certificates.
- OTA updates are accepted only after version, URL, size, SHA-256, and signing-certificate continuity checks. Candidate selection is atomic.
- `NamasteNative.updateAppVerified` downloads and launches the verified package installer; Android still requires the user's on-phone Install tap.
- Build 48 removed the invalid `.apk.idsig` install sidecar. Only `.apk` is installable.

## Verification

Focused host tests cover wire contracts, encrypted state, replay, OTA/discovery, and backend relay integration. Browser mobile suites cover section/permission parity. They do not replace Android device installation, offline reconnect, conflict, notification, printer, or biometric tests.

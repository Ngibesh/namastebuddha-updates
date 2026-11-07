# Android Sync Architecture

The Android app is a native Java client using the same FastAPI service as the desktop app. It sign in with the same user accounts, polls dashboard events, and queues offline creates. Payments carry idempotency keys and receipt tokens. Receipt images/PDFs are downloaded from the same service.

The Android app does not update its own application code when data changes. Data sync is separate from APK release management.

package com.namastebuddha.app;

import com.namastebuddha.app.core.Clock;
import com.namastebuddha.app.core.DurableMutationQueue;
import com.namastebuddha.app.core.NativeIdentity;
import com.namastebuddha.app.core.QueuedMutation;
import com.namastebuddha.app.core.relay.DeviceEnvelope;
import com.namastebuddha.app.core.relay.GraphRelayTransport;
import com.namastebuddha.app.core.relay.Journal;
import com.namastebuddha.app.core.relay.JournalEntry;
import com.namastebuddha.app.core.relay.OneDriveOAuth;
import com.namastebuddha.app.core.relay.RelayEnrollment;
import com.namastebuddha.app.core.relay.RelayEnrollmentClient;
import com.namastebuddha.app.core.relay.RelayJournalFactory;
import com.namastebuddha.app.core.relay.RelayPermissions;
import com.namastebuddha.app.core.relay.RelayState;
import com.namastebuddha.app.core.relay.RelaySyncEngine;
import com.namastebuddha.app.core.relay.RelayTransport;
import com.namastebuddha.app.core.relay.RelayTransport.RelayTransportException;
import com.namastebuddha.app.core.relay.WireJson;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Production Android coordinator joining encrypted identity, OAuth, Graph and durable relay state. */
public final class OneDriveRelayCoordinator {
    private static OneDriveRelayCoordinator instance;
    private final NativeErp.VerifiedCredentialSupplier credentials;
    private final TokenStore tokens;
    private final RelayDeviceIdStore deviceIds;
    private final RelayState state;
    private final RelayStateAdapter stateAdapter;
    private final EnrollmentGateway enrollment;
    private final OAuthGateway oauth;
    private final TransportFactory transports;
    private final Clock clock;
    private final Object challengeLock = new Object();
    private volatile Challenge challenge;

    private OneDriveRelayCoordinator(android.content.Context context) {
        this(new NativeCredentialSupplier(context), new OneDriveTokenStore(context),
                new RelayStateAdapter(RelayStateStore.get(context)), new RelayDeviceIdStore(context));
    }

    private OneDriveRelayCoordinator(NativeErp.VerifiedCredentialSupplier credentials, TokenStore tokens,
                                     RelayState state, RelayDeviceIdStore deviceIds) {
        this.credentials = credentials;
        this.tokens = tokens;
        this.state = state;
        this.stateAdapter = state instanceof RelayStateAdapter ? (RelayStateAdapter) state : null;
        this.deviceIds = deviceIds;
        this.enrollment = new EnrollmentGateway() {
            @Override public String mobileClientId(NativeIdentity identity) throws Exception {
                return new RelayEnrollmentClient(identity.origin()).mobileClientId(identity.token());
            }
            @Override public Map<String, Object> verifiedUser(NativeIdentity identity) throws Exception {
                return new RelayEnrollmentClient(identity.origin()).verifiedUser(identity.token());
            }
            @Override public byte[] enroll(NativeIdentity identity, String deviceId) throws Exception {
                return new RelayEnrollmentClient(identity.origin()).enroll(identity.token(), deviceId);
            }
        };
        this.oauth = new OAuthGateway() {
            @Override public OneDriveOAuth.OAuthTokens authorize(String clientId, OneDriveOAuth.DeviceCodeCallback callback)
                    throws Exception {
                return OneDriveOAuth.authorize(clientId, callback);
            }
        };
        this.transports = new TransportFactory() {
            @Override public RelayTransport create(GraphRelayTransport.TokenProvider tokens) {
                return new GraphRelayTransport(tokens);
            }
        };
        this.clock = new Clock() {
            @Override public long now() { return System.currentTimeMillis(); }
        };
    }

    OneDriveRelayCoordinator(NativeErp.VerifiedCredentialSupplier credentials, TokenStore tokens,
                             RelayState state, EnrollmentGateway enrollment, OAuthGateway oauth,
                             TransportFactory transports, Clock clock) {
        if (credentials == null || tokens == null || state == null || enrollment == null
                || oauth == null || transports == null || clock == null) {
            throw new NullPointerException("relay coordinator dependency");
        }
        this.credentials = credentials;
        this.tokens = tokens;
        this.state = state;
        this.stateAdapter = state instanceof RelayStateAdapter ? (RelayStateAdapter) state : null;
        this.deviceIds = null;
        this.enrollment = enrollment;
        this.oauth = oauth;
        this.transports = transports;
        this.clock = clock;
    }

    public static synchronized OneDriveRelayCoordinator get(android.content.Context context) {
        if (instance == null) instance = new OneDriveRelayCoordinator(context.getApplicationContext());
        return instance;
    }

    public Map<String, Object> status(NativeIdentity identity) {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        result.put("connected", false); result.put("enrolled", false); result.put("https_required", true);
        result.put("challenge_uri", ""); result.put("challenge_code", "");
        if (identity == null) return result;
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            NativeIdentity current = credentials.current();
            String expectedUserId = credentials.verifiedUserId();
            if (current == null || !current.sameIdentity(identity) || expectedUserId == null) return result;
            Challenge pending = challenge;
            if (pending != null && pending.identity.sameIdentity(identity)
                    && pending.userId.equals(expectedUserId)) {
                result.put("challenge_uri", pending.uri);
                result.put("challenge_code", pending.code);
            }
            try {
                result.put("connected", tokens.load(identity.origin(), expectedUserId, identity.scope()) != null);
                RelayState.Credentials stored = state.credentials(identity.scope());
                result.put("enrolled", stored != null && expectedUserId.equals(stored.userId()));
                result.put("device_id", stored == null ? "" : stored.deviceId());
                result.put("cursor", state.cursor(identity.scope()));
                result.put("pending_journals", state.pendingJournals(identity.scope()).size());
            } catch (RuntimeException exc) {
                result.put("status_error", "secure_store_unavailable");
            }
        }
        return result;
    }

    public void connect(NativeIdentity identity, String expectedUserId) throws Exception {
        requireIdentity(identity, expectedUserId);
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            requireCurrent(identity, expectedUserId);
        }
        String clientId = enrollment.mobileClientId(identity);
        final Object attempt = new Object();
        try {
            OneDriveOAuth.OAuthTokens authorized = oauth.authorize(clientId,
                    new OneDriveOAuth.DeviceCodeCallback() {
                        @Override public void display(String uri, String code) {
                            synchronized (challengeLock) {
                                challenge = new Challenge(attempt, identity, expectedUserId, uri, code);
                            }
                        }
                    });
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                requireCurrent(identity, expectedUserId);
                tokens.save(identity.origin(), expectedUserId, identity.scope(), clientId, authorized, clock.now());
            }
        } finally {
            clearChallenge(attempt);
        }
    }

    public void enroll(NativeIdentity identity, String expectedUserId) throws Exception {
        requireIdentity(identity, expectedUserId);
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            Map<String, Object> user = enrollment.verifiedUser(identity);
            String liveUser = String.valueOf(RelayEnrollment.userId(user.get("id")));
            if (!expectedUserId.equals(liveUser)) throw new SecurityException("ERP identity changed before enrollment");
            if (!state.pendingJournals(identity.scope()).isEmpty()) throw new IllegalStateException("pending_journals");
            if (tokens.load(identity.origin(), expectedUserId, identity.scope()) == null) {
                throw new IllegalStateException("not_connected");
            }
            if (deviceIds == null || stateAdapter == null) throw new IllegalStateException("relay_device_store_unavailable");
            String deviceId = deviceIds.deviceId(identity.scope());
            RelayEnrollment enrolled = RelayEnrollment.parse(this.enrollment.enroll(identity, deviceId), deviceId,
                    expectedUserId, RelayPermissions.fromUser(user), clock.now() / 1000L);
            requireCurrent(identity, expectedUserId);
            stateAdapter.saveCredentials(identity.scope(), new RelayStateStore.CredentialRecord(enrolled.deviceId(),
                    enrolled.userId(), enrolled.keyId(), enrolled.issuedAt(), enrolled.expiresAt(),
                    enrolled.uploadSecret(), enrolled.ackKeyId(), enrolled.ackIssuedAt(),
                    enrolled.ackExpiresAt(), enrolled.ackSecret(), enrolled.envelopeJson()));
            enrolled.wipe();
        }
    }

    public RelaySyncEngine.Report replay(NativeIdentity identity, String expectedUserId,
                                         DurableMutationQueue queue) throws Exception {
        requireIdentity(identity, expectedUserId);
        RelayState.Credentials stored;
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            requireCurrent(identity, expectedUserId);
            stored = state.credentials(identity.scope());
        }
        if (stored == null) {
            RelaySyncEngine.Report report = new RelaySyncEngine.Report();
            report.stop("not_enrolled"); return report;
        }
        if (!expectedUserId.equals(stored.userId())) {
            stored.wipe();
            throw new SecurityException("Stored relay credential user binding changed");
        }
        try {
            final String userId = expectedUserId;
            OneDriveTokenStore.TokenRecord connected = tokens.load(identity.origin(), userId, identity.scope());
            requireTokenBinding(identity, userId, connected);
            // A reachable ERP revalidates the cached identity; only transport/server unavailability is deferred.
            revalidateErpIdentity(identity, userId);
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                requireCurrent(identity, userId);
            }
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                requireCurrent(identity, userId);
                if (stateAdapter != null) {
                    stateAdapter.setMutationQueue(queue instanceof EncryptedMutationQueue ? (EncryptedMutationQueue) queue : null);
                }
                prepareJournals(identity.scope(), queue, stored);
            }
            RelayTransport transport = transports.create(new GraphRelayTransport.TokenProvider() {
                @Override public String getToken() throws Exception {
                    synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                        requireCurrent(identity, userId);
                    }
                    OneDriveTokenStore.TokenRecord current = tokens.load(identity.origin(), userId, identity.scope());
                    requireTokenBinding(identity, userId, current);
                    if (!connected.clientId().equals(current.clientId())) {
                        throw new SecurityException("OneDrive client binding changed during relay sync");
                    }
                    return tokens.accessToken(identity.origin(), userId, identity.scope(), current.clientId());
                }
            });
            return new RelaySyncEngine(state, transport, clock).synchronize(identity.scope(), userId);
        } finally { stored.wipe(); }
    }

    private void revalidateErpIdentity(NativeIdentity identity, String expectedUserId) throws Exception {
        try {
            Map<String, Object> user = enrollment.verifiedUser(identity);
            String liveUser = String.valueOf(RelayEnrollment.userId(user.get("id")));
            if (!expectedUserId.equals(liveUser)) throw new SecurityException("ERP identity changed before relay sync");
        } catch (RelayTransportException unavailable) {
            if (!isErpUnavailable(unavailable)) throw unavailable;
        }
    }

    private static boolean isErpUnavailable(RelayTransportException error) {
        if ("network_error".equals(error.code()) || "server_error".equals(error.code())) return true;
        Integer status = error.status();
        return status != null && (status >= 500 || status == 408 || status == 429);
    }

    private static void requireTokenBinding(NativeIdentity identity, String userId,
                                            OneDriveTokenStore.TokenRecord token) {
        if (token == null || !identity.origin().equals(token.origin())
                || !userId.equals(token.userId()) || !identity.scope().equals(token.scope())) {
            throw new SecurityException("OneDrive credential binding is invalid");
        }
    }

    public void assertMutationDroppable(NativeIdentity identity, String expectedUserId, String idempotencyKey) {
        if (identity == null || expectedUserId == null || idempotencyKey == null
                || !idempotencyKey.matches("[A-Za-z0-9._-]{1,120}")) {
            throw new IllegalArgumentException("Invalid relay drop binding");
        }
        synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
            requireCurrent(identity, expectedUserId);
            if (!identity.origin().startsWith("https://")) return;
            List<RelayState.OutboundJournal> journals = state.pendingJournals(identity.scope());
            if (journals.isEmpty()) return;
            RelayState.Credentials credentials = state.credentials(identity.scope());
            if (credentials == null) throw new IllegalStateException("relay_state_unavailable");
            try {
                if (!expectedUserId.equals(credentials.userId())) throw new SecurityException("Relay user binding changed");
                for (RelayState.OutboundJournal outbound : journals) {
                    if (outbound == null) throw new IllegalStateException("relay_state_unavailable");
                    try {
                        Object parsed = WireJson.parse(outbound.signedJson(),
                                com.namastebuddha.app.core.relay.RelayLimits.MAX_MESSAGE_BYTES);
                        if (!(parsed instanceof Map)) throw new IllegalStateException("relay_state_unavailable");
                        Map<?, ?> wrapper = (Map<?, ?>) parsed;
                        Object version = wrapper.get("schema_version");
                        if (!(version instanceof Number) || !"1".equals(version.toString())) {
                            throw new IllegalStateException("relay_state_unavailable");
                        }
                        DeviceEnvelope envelope = DeviceEnvelope.fromMap(wrapper.get("envelope"))
                                .verify(credentials.uploadSecret());
                        Journal journal = Journal.fromMap(wrapper.get("journal"))
                                .verify(credentials.uploadSecret(), envelope);
                        if (!outbound.journalId().equals(journal.journalId())
                                || outbound.sequence() != journal.sequence()
                                || !credentials.deviceId().equals(journal.deviceId())) {
                            throw new IllegalStateException("relay_state_unavailable");
                        }
                        for (JournalEntry entry : journal.entries()) {
                            if (idempotencyKey.equals(entry.idempotencyKey())) {
                                // A journal may already be remote even if the local upload marker was lost.
                                throw new IllegalStateException(NativeErp.DROP_JOURNALED);
                            }
                        }
                    } catch (IllegalStateException locked) {
                        if (NativeErp.DROP_JOURNALED.equals(locked.getMessage())) throw locked;
                        throw new IllegalStateException("relay_state_unavailable", locked);
                    } catch (RuntimeException invalid) {
                        throw new IllegalStateException("relay_state_unavailable", invalid);
                    }
                }
            } finally {
                credentials.wipe();
            }
        }
    }

    private void prepareJournals(String scope, DurableMutationQueue queue, RelayState.Credentials credentials) {
        Object parsed = WireJson.parse(credentials.envelopeJson(), com.namastebuddha.app.core.relay.RelayLimits.MAX_ENVELOPE_BYTES);
        DeviceEnvelope envelope = DeviceEnvelope.fromMap(parsed).verify(credentials.uploadSecret());
        List<QueuedMutation> candidates = new ArrayList<QueuedMutation>();
        for (QueuedMutation item : queue.snapshot()) {
            if (item.status() == QueuedMutation.Status.BLOCKED || item.nextAttemptAtEpochMs() > clock.now()) continue;
            candidates.add(item);
            if (candidates.size() == 100) break;
        }
        List<QueuedMutation> selected = new ArrayList<QueuedMutation>();
        List<JournalEntry> entries = new ArrayList<JournalEntry>();
        for (QueuedMutation item : candidates) {
            try {
                RelayJournalFactory.Conversion conversion = RelayJournalFactory.convert(java.util.Collections.singletonList(item)).get(0);
                selected.add(item); entries.add(conversion.entry());
            } catch (RuntimeException exc) {
                QueuedMutation blocked = item.outcome(item.request().attemptCount(), QueuedMutation.Status.BLOCKED,
                        0L, "relay_payload_unsupported");
                if (!queue.defer(item, blocked)) throw new IllegalStateException("queue_changed");
            }
        }
        if (selected.isEmpty()) return;
        String journalId = RelayJournalFactory.journalId(selected);
        if (state.journal(scope, journalId) != null) return;
        long sequence = state.nextJournalSequence(scope);
        String createdAt = Instant.ofEpochMilli(selected.get(0).request().createdAtEpochMs()).toString();
        Journal journal = new Journal(envelope, journalId, sequence, createdAt, entries).sign(credentials.uploadSecret());
        Map<String, Object> wrapper = new LinkedHashMap<String, Object>();
        wrapper.put("schema_version", 1); wrapper.put("envelope", envelope.toMap()); wrapper.put("journal", journal.toMap());
        byte[] raw = WireJson.encodeBytes(wrapper, com.namastebuddha.app.core.relay.RelayLimits.MAX_MESSAGE_BYTES);
        if (!state.putJournal(scope, new RelayState.OutboundJournal(journalId, sequence, createdAt, raw,
                "pending", 0, 0L, null, 0L))) throw new IllegalStateException("journal_persistence_failed");
    }

    public void logout(String scope) {
        tokens.clear(scope);
        if (stateAdapter != null) stateAdapter.clearCredentials(scope);
    }

    private static void requireIdentity(NativeIdentity identity, String expectedUserId) {
        if (identity == null || expectedUserId == null || !expectedUserId.matches("[0-9A-Za-z._:-]{1,128}")) {
            throw new SecurityException("Relay identity is invalid");
        }
        if (!identity.origin().startsWith("https://")) throw new SecurityException("Relay requires HTTPS");
    }

    private void requireCurrent(NativeIdentity identity, String expectedUserId) {
        NativeIdentity current = credentials.current();
        if (current == null || !current.sameIdentity(identity)
                || !expectedUserId.equals(credentials.verifiedUserId())) {
            throw new SecurityException("Relay identity changed");
        }
    }

    private void clearChallenge(Object attempt) {
        synchronized (challengeLock) {
            Challenge current = challenge;
            if (current != null && current.attempt == attempt) challenge = null;
        }
    }

    interface TokenStore {
        OneDriveTokenStore.TokenRecord load(String origin, String userId, String scope);
        OneDriveTokenStore.TokenRecord save(String origin, String userId, String scope, String clientId,
                                            OneDriveOAuth.OAuthTokens tokens, long now);
        String accessToken(String origin, String userId, String scope, String clientId) throws Exception;
        void clear(String scope);
    }

    interface EnrollmentGateway {
        String mobileClientId(NativeIdentity identity) throws Exception;
        Map<String, Object> verifiedUser(NativeIdentity identity) throws Exception;
        byte[] enroll(NativeIdentity identity, String deviceId) throws Exception;
    }

    interface OAuthGateway {
        OneDriveOAuth.OAuthTokens authorize(String clientId, OneDriveOAuth.DeviceCodeCallback callback) throws Exception;
    }

    interface TransportFactory {
        RelayTransport create(GraphRelayTransport.TokenProvider tokens);
    }

    private static final class Challenge {
        private final Object attempt;
        private final NativeIdentity identity;
        private final String userId, uri, code;
        private Challenge(Object attempt, NativeIdentity identity, String userId, String uri, String code) {
            this.attempt = attempt; this.identity = identity; this.userId = userId; this.uri = uri; this.code = code;
        }
    }
}

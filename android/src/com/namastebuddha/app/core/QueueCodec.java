package com.namastebuddha.app.core;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;

import com.namastebuddha.app.core.DurableMutationQueue.QueueException;

/**
 * JSON-array/object codec that migrates legacy WebView rows into native records without rewriting their keys.
 * Malformed individual records are retained by a bounded raw-quarantine metadata list. The list contains
 * only canonical raw JSON (up to 4 KiB per item, 32 items/128 KiB total), never exception text.
 * It is encrypted at rest by EncryptedMutationQueue and survives every re-encode. Whole-document corruption,
 * duplicate native keys, persisted native credentials and document/count/byte-limit violations fail closed.
 */
public final class QueueCodec {
    public static final int MAX_ITEMS = 500;
    public static final int MAX_DOCUMENT_BYTES = 4 * 1024 * 1024;
    public static final int MAX_QUARANTINE_ITEMS = 32;
    public static final int MAX_QUARANTINE_RECORD_BYTES = 4 * 1024;
    public static final int MAX_QUARANTINE_BYTES = 128 * 1024;
    private static final String NATIVE_VERSION = "nativeVersion";
    private static final String QUARANTINE_METADATA = "nativeQuarantineV1";

    private QueueCodec() { }

    @SuppressWarnings("unchecked")
    public static List<QueuedMutation> decodeNative(String raw) {
        Document document = readDocument(raw);
        List<QueuedMutation> nativeItems = new ArrayList<QueuedMutation>();
        HashSet<String> keys = new HashSet<String>();
        HashSet<String> quarantined = new HashSet<String>(document.quarantine);
        for (Object item : document.items) {
            if (!(item instanceof Map)) continue;
            Map<String, Object> object = (Map<String, Object>) item;
            if (!object.containsKey(NATIVE_VERSION)) continue;
            String rawRecord = quarantineRecord(item);
            if (quarantined.contains(rawRecord)) continue;
            rejectPersistedCredentials(object.get("headers"));
            QueuedMutation decoded;
            try { decoded = decodeNativeItem(object); }
            catch (QueueException malformed) { continue; }
            if (!keys.add(decoded.idempotencyKey())) throw new QueueException("Duplicate native queue key");
            nativeItems.add(decoded);
        }
        return java.util.Collections.unmodifiableList(nativeItems);
    }

    public static boolean hasLegacyItems(String raw) {
        for (Object item : readDocument(raw).items) {
            if (!(item instanceof Map) || !((Map<?, ?>) item).containsKey(NATIVE_VERSION)) return true;
        }
        return false;
    }

    /** Decodes pending web outbox rows; credentials and arbitrary headers are deliberately never copied. */
    public static List<QueuedMutation> decodeLegacy(String raw) {
        Document document = readDocument(raw);
        List<QueuedMutation> legacyItems = new ArrayList<QueuedMutation>();
        HashSet<String> keys = new HashSet<String>();
        HashSet<String> quarantined = new HashSet<String>(document.quarantine);
        for (Object item : document.items) {
            if (!(item instanceof Map)) continue;
            Map<String, Object> object = (Map<String, Object>) item;
            if (object.containsKey(NATIVE_VERSION)) continue;
            String rawRecord = quarantineRecord(item);
            if (quarantined.contains(rawRecord)) continue;
            QueuedMutation decoded;
            try { decoded = decodeLegacyItem(object); }
            catch (QueueException malformed) {
                rejectPersistedCredentials(object.get("headers"));
                continue;
            }
            if (decoded == null) continue;
            if (!keys.add(decoded.idempotencyKey())) throw new QueueException("Duplicate legacy queue key");
            legacyItems.add(decoded);
        }
        return java.util.Collections.unmodifiableList(legacyItems);
    }

    /** Replaces the whole outbox with validated native records while retaining document metadata. */
    public static String encode(List<QueuedMutation> entries, String existingRaw) {
        return encodeDocument(entries, readDocument(existingRaw));
    }

    /** Merges a verified same-user scope without dropping either side's bounded quarantine. */
    public static String merge(String destinationRaw, String sourceRaw) {
        if (sourceRaw == null || sourceRaw.isEmpty()) return destinationRaw;
        Document destination = readDocument(destinationRaw);
        Document source = readDocument(sourceRaw);
        collectMalformedRecords(destination);
        collectMalformedRecords(source);
        List<QueuedMutation> merged = new ArrayList<QueuedMutation>(decodeNative(destinationRaw));
        for (QueuedMutation legacy : decodeLegacy(destinationRaw)) mergeQueueItem(merged, legacy);
        for (QueuedMutation item : decodeNative(sourceRaw)) mergeQueueItem(merged, item);
        for (QueuedMutation legacy : decodeLegacy(sourceRaw)) mergeQueueItem(merged, legacy);
        HashSet<String> quarantined = new HashSet<String>(destination.quarantine);
        for (String record : source.quarantine) addQuarantine(destination.quarantine, quarantined, record);
        return encodeDocument(merged, destination);
    }

    private static String encodeDocument(List<QueuedMutation> entries, Document document) {
        if (entries == null || entries.size() > MAX_ITEMS) throw new QueueException("Native queue item limit exceeded");
        List<Object> output = new ArrayList<Object>();
        List<String> keys = new ArrayList<String>();
        for (QueuedMutation entry : entries) {
            if (entry == null || !keys.add(entry.idempotencyKey())) throw new QueueException("Duplicate native queue key");
            output.add(encodeNativeItem(entry));
        }
        if (output.size() > MAX_ITEMS) throw new QueueException("Queue item limit exceeded");
        collectMalformedRecords(document);
        Map<String, Object> root = new LinkedHashMap<String, Object>(document.metadata);
        if (!root.containsKey("v")) root.put("v", Long.valueOf(1L));
        if (!document.quarantine.isEmpty()) root.put(QUARANTINE_METADATA, document.quarantine);
        root.put("items", output);
        String encoded = JsonValues.stringify(root);
        if (JsonValues.utf8Size(encoded) > MAX_DOCUMENT_BYTES) throw new QueueException("Queue byte limit exceeded");
        return encoded;
    }

    public static String emptyDocument() {
        return encodeDocument(new ArrayList<QueuedMutation>(), readDocument(null));
    }

    private static void mergeQueueItem(List<QueuedMutation> entries, QueuedMutation incoming) {
        for (QueuedMutation existing : entries) {
            if (!existing.idempotencyKey().equals(incoming.idempotencyKey())) continue;
            if (!sameQueueContent(existing.request(), incoming.request())) {
                throw new QueueException("Idempotency key was reused for different content during scope migration");
            }
            return;
        }
        entries.add(incoming);
    }

    private static boolean sameQueueContent(NativeRequest first, NativeRequest second) {
        return first.idempotencyKey().equals(second.idempotencyKey())
                && first.method().equals(second.method()) && first.path().equals(second.path())
                && first.createdAtEpochMs() == second.createdAtEpochMs()
                && (first.jsonBody() == null ? second.jsonBody() == null : first.jsonBody().equals(second.jsonBody()));
    }

    private static QueuedMutation decodeLegacyItem(Map<String, Object> item) {
        String status = string(item.get("status"), "Queue status");
        if ("ACKNOWLEDGED".equals(status) || "SERVER_COMMITTED".equals(status)) return null;
        String key = item.get("key") instanceof String ? (String) item.get("key")
                : "nb-" + string(item.get("id"), "Queue id");
        Object rawBody = item.get("body");
        if (rawBody != null && !(rawBody instanceof String)) throw new QueueException("Invalid queue body");
        long createdAt = legacyCreatedAt(item.get("createdAt"));
        long attempts = integer(item.get("attempts"), 0L);
        if (attempts > NativeRequest.MAX_ATTEMPTS) throw new QueueException("Invalid queue attempt count");
        long nextAt = integer(item.get("nextAt"), 0L);
        Object rawError = item.get("error");
        if (rawError != null && !(rawError instanceof String)) throw new QueueException("Invalid queue error");
        try {
            NativeRequest request = NativeRequest.persisted(key, (String) rawBody,
                    string(item.get("method"), "Queue method"), string(item.get("path"), "Queue path"),
                    createdAt, (int) attempts);
            QueuedMutation.Status mapped;
            if ("NEEDS_REVIEW".equals(status)) mapped = QueuedMutation.Status.BLOCKED;
            else if ("RETRYING".equals(status)) mapped = QueuedMutation.Status.RETRY_WAIT;
            else if ("LOCAL_PENDING".equals(status) || "SENDING".equals(status)) mapped = QueuedMutation.Status.PENDING;
            else throw new QueueException("Invalid legacy queue status");
            return new QueuedMutation(request, mapped, nextAt, rawError == null ? "" : (String) rawError);
        } catch (IllegalArgumentException exc) {
            throw new QueueException("Invalid legacy queue record", exc);
        }
    }

    private static QueuedMutation decodeNativeItem(Map<String, Object> item) {
        if (integer(item.get(NATIVE_VERSION), -1L) != 1L) throw new QueueException("Unsupported native queue version");
        rejectPersistedCredentials(item.get("headers"));
        String key = string(item.get("key"), "Queue key");
        String method = string(item.get("method"), "Queue method");
        String path = string(item.get("path"), "Queue path");
        Object rawBody = item.get("body");
        if (rawBody != null && !(rawBody instanceof String)) throw new QueueException("Invalid queue body");
        long createdAt = integer(item.get("createdAt"), -1L);
        long attemptValue = integer(item.get("attempts"), -1L);
        if (attemptValue > NativeRequest.MAX_ATTEMPTS) throw new QueueException("Invalid queue attempt count");
        int attempts = (int) attemptValue;
        long nextAt = integer(item.get("nextAt"), 0L);
        String status = string(item.get("status"), "Queue status");
        Object rawError = item.get("error");
        if (rawError != null && !(rawError instanceof String)) throw new QueueException("Invalid queue error");
        String error = rawError == null ? "" : (String) rawError;
        try {
            NativeRequest request = NativeRequest.persisted(key, (String) rawBody, method, path, createdAt, attempts);
            return new QueuedMutation(request, QueuedMutation.Status.fromWire(status), nextAt, error);
        } catch (IllegalArgumentException exc) {
            throw new QueueException("Invalid native queue record", exc);
        }
    }

    private static Map<String, Object> encodeNativeItem(QueuedMutation entry) {
        NativeRequest request = entry.request();
        Map<String, Object> item = new LinkedHashMap<String, Object>();
        item.put(NATIVE_VERSION, Long.valueOf(1L));
        item.put("id", request.idempotencyKey());
        item.put("key", request.idempotencyKey());
        item.put("method", request.method());
        item.put("path", request.path());
        item.put("body", request.jsonBody());
        item.put("createdAt", Long.valueOf(request.createdAtEpochMs()));
        item.put("attempts", Long.valueOf(request.attemptCount()));
        item.put("nextAt", Long.valueOf(entry.nextAttemptAtEpochMs()));
        item.put("status", entry.status().wireName());
        item.put("error", entry.lastError());
        return item;
    }

    private static void collectMalformedRecords(Document document) {
        HashSet<String> quarantined = new HashSet<String>(document.quarantine);
        HashSet<String> nativeKeys = new HashSet<String>();
        HashSet<String> legacyKeys = new HashSet<String>();
        for (Object item : document.items) {
            String rawRecord = quarantineRecord(item);
            if (!(item instanceof Map)) {
                addQuarantine(document.quarantine, quarantined, rawRecord);
                continue;
            }
            Map<String, Object> object = (Map<String, Object>) item;
            if (object.containsKey(NATIVE_VERSION)) {
                rejectPersistedCredentials(object.get("headers"));
                QueuedMutation decoded;
                try { decoded = decodeNativeItem(object); }
                catch (QueueException malformed) {
                    addQuarantine(document.quarantine, quarantined, rawRecord);
                    continue;
                }
                if (!nativeKeys.add(decoded.idempotencyKey())) throw new QueueException("Duplicate native queue key");
            } else {
                QueuedMutation decoded;
                try { decoded = decodeLegacyItem(object); }
                catch (QueueException malformed) {
                    rejectPersistedCredentials(object.get("headers"));
                    addQuarantine(document.quarantine, quarantined, rawRecord);
                    continue;
                }
                if (decoded != null && !legacyKeys.add(decoded.idempotencyKey())) {
                    throw new QueueException("Duplicate legacy queue key");
                }
            }
        }
    }

    private static void addQuarantine(List<String> quarantine, HashSet<String> seen, String rawRecord) {
        int bytes = JsonValues.utf8Size(rawRecord);
        if (bytes > MAX_QUARANTINE_RECORD_BYTES
                || bytes > MAX_QUARANTINE_BYTES - quarantineBytes(quarantine)
                || (!seen.contains(rawRecord) && quarantine.size() >= MAX_QUARANTINE_ITEMS)) {
            throw new QueueException("Native queue quarantine limit exceeded");
        }
        if (seen.add(rawRecord)) quarantine.add(rawRecord);
    }

    private static int quarantineBytes(List<String> quarantine) {
        int bytes = 0;
        for (String rawRecord : quarantine) bytes += JsonValues.utf8Size(rawRecord);
        return bytes;
    }

    private static String quarantineRecord(Object item) {
        return JsonValues.stringify(item);
    }

    private static List<String> readQuarantine(Object raw) {
        List<String> quarantine = new ArrayList<String>();
        if (raw == null) return quarantine;
        if (!(raw instanceof List)) throw new QueueException("Invalid native queue quarantine metadata");
        HashSet<String> seen = new HashSet<String>();
        int bytes = 0;
        for (Object value : (List<?>) raw) {
            if (!(value instanceof String) || !seen.add((String) value)) {
                throw new QueueException("Invalid native queue quarantine metadata");
            }
            String rawRecord = (String) value;
            int recordBytes = JsonValues.utf8Size(rawRecord);
            if (recordBytes > MAX_QUARANTINE_RECORD_BYTES) {
                throw new QueueException("Malformed native queue record exceeds quarantine limit");
            }
            try {
                Object parsed = JsonValues.parse(rawRecord);
                if (!rawRecord.equals(JsonValues.stringify(parsed))) {
                    throw new QueueException("Invalid native queue quarantine metadata");
                }
                if (parsed instanceof Map) rejectPersistedCredentials(((Map<?, ?>) parsed).get("headers"));
            } catch (RuntimeException invalid) {
                throw new QueueException("Invalid native queue quarantine metadata", invalid);
            }
            bytes += recordBytes;
            if (quarantine.size() >= MAX_QUARANTINE_ITEMS || bytes > MAX_QUARANTINE_BYTES) {
                throw new QueueException("Native queue quarantine limit exceeded");
            }
            quarantine.add(rawRecord);
        }
        return quarantine;
    }

    private static Document readDocument(String raw) {
        Map<String, Object> metadata = new LinkedHashMap<String, Object>();
        List<Object> items = new ArrayList<Object>();
        if (raw != null && !raw.isEmpty()) {
            if (JsonValues.utf8Size(raw) > MAX_DOCUMENT_BYTES) throw new QueueException("Queue byte limit exceeded");
            Object parsed;
            try { parsed = JsonValues.parse(raw); }
            catch (RuntimeException exc) { throw new QueueException("Queue document is not valid JSON", exc); }
            if (parsed instanceof Map) {
                Map<?, ?> object = (Map<?, ?>) parsed;
                for (Map.Entry<?, ?> entry : object.entrySet()) {
                    if (!"items".equals(entry.getKey())) metadata.put((String) entry.getKey(), entry.getValue());
                }
                Object rawItems = object.get("items");
                if (rawItems != null) {
                    if (!(rawItems instanceof List)) throw new QueueException("Queue items must be an array");
                    for (Object item : (List<?>) rawItems) items.add(item);
                }
            } else if (parsed instanceof List) {
                for (Object item : (List<?>) parsed) items.add(item);
            } else throw new QueueException("Queue document must be an object or array");
        }
        if (items.size() > MAX_ITEMS) throw new QueueException("Queue item limit exceeded");
        List<String> quarantine = readQuarantine(metadata.get(QUARANTINE_METADATA));
        HashSet<String> nativeRawKeys = new HashSet<String>();
        HashSet<String> legacyRawKeys = new HashSet<String>();
        for (Object item : items) {
            if (!(item instanceof Map)) continue;
            Map<?, ?> object = (Map<?, ?>) item;
            Object key = object.get("key");
            if (object.containsKey(NATIVE_VERSION)) {
                if (key instanceof String && !nativeRawKeys.add((String) key)) {
                    throw new QueueException("Duplicate native queue key");
                }
            } else {
                Object status = object.get("status");
                if ("ACKNOWLEDGED".equals(status) || "SERVER_COMMITTED".equals(status)) continue;
                if (!(key instanceof String) && object.get("id") instanceof String) key = "nb-" + object.get("id");
                if (key instanceof String && !legacyRawKeys.add((String) key)) {
                    throw new QueueException("Duplicate legacy queue key");
                }
            }
        }
        return new Document(metadata, items, quarantine);
    }

    private static void rejectPersistedCredentials(Object headers) {
        if (!(headers instanceof Map)) return;
        for (Object key : ((Map<?, ?>) headers).keySet()) {
            if (!(key instanceof String)) throw new QueueException("Invalid persisted queue header");
            String lower = ((String) key).toLowerCase(Locale.ROOT);
            if ("authorization".equals(lower) || "proxy-authorization".equals(lower) || "cookie".equals(lower)) {
                throw new QueueException("Refusing credentials in native queue record");
            }
        }
    }

    private static long legacyCreatedAt(Object value) {
        if (value instanceof Long || value instanceof Integer) return ((Number) value).longValue();
        if (!(value instanceof String)) throw new QueueException("Invalid queue creation time");
        String raw = (String) value;
        if (!raw.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\\.[0-9]{3}Z")) {
            throw new QueueException("Invalid queue creation time");
        }
        java.text.SimpleDateFormat format = new java.text.SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.ROOT);
        format.setTimeZone(TimeZone.getTimeZone("UTC"));
        format.setLenient(false);
        try {
            java.text.ParsePosition position = new java.text.ParsePosition(0);
            java.util.Date parsed = format.parse(raw, position);
            if (parsed == null || position.getIndex() != raw.length() || parsed.getTime() < 0) {
                throw new QueueException("Invalid queue creation time");
            }
            return parsed.getTime();
        } catch (IllegalArgumentException exc) {
            throw new QueueException("Invalid queue creation time", exc);
        }
    }

    private static String string(Object value, String label) {
        if (!(value instanceof String) || ((String) value).isEmpty()) throw new QueueException("Invalid " + label);
        return (String) value;
    }

    private static long integer(Object value, long defaultValue) {
        if (value == null) return defaultValue;
        if (!(value instanceof Long) && !(value instanceof Integer)) throw new QueueException("Invalid queue integer");
        long number = ((Number) value).longValue();
        if (number < 0 && defaultValue >= 0) throw new QueueException("Invalid negative queue integer");
        return number;
    }

    private static final class Document {
        final Map<String, Object> metadata;
        final List<Object> items;
        final List<String> quarantine;
        Document(Map<String, Object> metadata, List<Object> items, List<String> quarantine) {
            this.metadata = metadata;
            this.items = items;
            this.quarantine = quarantine;
        }
    }
}

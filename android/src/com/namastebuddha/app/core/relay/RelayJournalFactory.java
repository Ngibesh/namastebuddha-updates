package com.namastebuddha.app.core.relay;

import com.namastebuddha.app.core.NativeRequest;
import com.namastebuddha.app.core.QueuedMutation;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Lossless deterministic conversion of supported native API mutations to relay journal entries. */
public final class RelayJournalFactory {
    private RelayJournalFactory() { }

    public static final class Conversion {
        private final JournalEntry entry;
        private final String queueKey;
        Conversion(JournalEntry entry, String queueKey) { this.entry = entry; this.queueKey = queueKey; }
        public JournalEntry entry() { return entry; }
        public String queueKey() { return queueKey; }
    }

    public static String entityFor(NativeRequest request) {
        if (request == null || !"POST".equals(request.method())) return null;
        if ("/api/students".equals(request.path())) return "student";
        if ("/api/enrollments".equals(request.path())) return "enrollment";
        if ("/api/payments".equals(request.path())) return "payment";
        if ("/api/billing".equals(request.path())) return "billing";
        return null;
    }

    public static List<Conversion> convert(List<QueuedMutation> queue) {
        if (queue == null || queue.isEmpty() || queue.size() > RelayLimits.MAX_JOURNAL_ENTRIES) {
            throw RelayException.validation("Journal queue batch is invalid");
        }
        List<Conversion> result = new ArrayList<Conversion>();
        Set<String> keys = new HashSet<String>();
        for (QueuedMutation item : queue) {
            if (item == null || !keys.add(item.idempotencyKey())) throw RelayException.validation("Duplicate queue key");
            result.add(convert(item));
        }
        return Collections.unmodifiableList(result);
    }

    public static String journalId(List<QueuedMutation> queue) {
        List<String> keys = new ArrayList<String>();
        for (QueuedMutation item : queue) keys.add(item.idempotencyKey());
        Collections.sort(keys);
        return "relay-" + hash(keys.toString());
    }

    private static Conversion convert(QueuedMutation item) {
        NativeRequest request = item.request();
        String entity = entityFor(request);
        if (entity == null || request.jsonBody() == null) throw RelayException.validation("Queue route is not relay-compatible");
        Object parsed = WireJson.parse(request.jsonBody(), NativeRequest.MAX_BODY_BYTES);
        Map<String, Object> source = WireSupport.mapping(parsed, RelayLimits.MAX_PAYLOAD_BYTES);
        Map<String, Object> payload = new LinkedHashMap<String, Object>();
        for (Map.Entry<String, Object> field : source.entrySet()) {
            String name = field.getKey();
            if ("idempotency_key".equals(name)) continue;
            if (supported(entity, name)) {
                Object value = field.getValue();
                if (moneyField(entity, name) && value != null) value = money(value);
                payload.put(name, value);
            } else if (meaningful(field.getValue())) {
                throw RelayException.validation("Queue payload contains fields unsupported by relay v1");
            }
        }
        if ("payment".equals(entity) || "billing".equals(entity)) {
            Object date = payload.get("date");
            if (date == null || date instanceof String && ((String) date).isEmpty()) {
                payload.put("date", Instant.ofEpochMilli(request.createdAtEpochMs()).toString().substring(0, 10));
            }
        }
        String entryId = "entry-" + hash(item.idempotencyKey());
        return new Conversion(new JournalEntry(entryId, entity, "create", payload,
                item.idempotencyKey(), null), item.idempotencyKey());
    }

    private static boolean supported(String entity, String name) {
        if ("student".equals(entity)) return set("admission_no", "name", "admission_date", "father_name", "phone",
                "email", "address", "license_category").contains(name);
        if ("enrollment".equals(entity)) return set("student_id", "course_id", "start_date", "fee", "discount").contains(name);
        if ("payment".equals(entity)) return set("student_id", "amount", "date", "course_id", "method", "receipt_no").contains(name);
        return set("invoice_no", "student_id", "amount", "date", "discount", "tax", "method").contains(name);
    }

    private static boolean moneyField(String entity, String name) {
        return ("amount".equals(name) || "fee".equals(name) || "discount".equals(name) || "tax".equals(name))
                && ("payment".equals(entity) || "billing".equals(entity) || "enrollment".equals(entity));
    }

    private static String money(Object value) {
        if (value instanceof String) return (String) value;
        if (value instanceof Number) return new BigDecimal(value.toString()).setScale(2, RoundingMode.HALF_UP).toPlainString();
        throw RelayException.validation("Money value is invalid");
    }

    private static boolean meaningful(Object value) {
        if (value == null || Boolean.FALSE.equals(value)) return false;
        if (value instanceof String) return !((String) value).trim().isEmpty();
        if (value instanceof Number) return ((Number) value).doubleValue() != 0.0;
        return true;
    }

    private static String hash(String value) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
            StringBuilder out = new StringBuilder();
            for (int i = 0; i < 16; i++) out.append(String.format("%02x", digest[i] & 0xff));
            return out.toString();
        } catch (Exception exc) { throw new IllegalStateException("SHA-256 unavailable", exc); }
    }

    private static Set<String> set(String... values) { return new HashSet<String>(Arrays.asList(values)); }
}

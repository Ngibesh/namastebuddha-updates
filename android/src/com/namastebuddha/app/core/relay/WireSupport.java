package com.namastebuddha.app.core.relay;

import java.math.BigInteger;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** Shared strict validation and defensive-copy helpers for immutable wire models. */
final class WireSupport {
    static final Pattern IDENTIFIER = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\\Z");
    static final Pattern HASH = Pattern.compile("sha256:[0-9a-f]{64}\\Z");
    static final Pattern SIGNATURE = Pattern.compile("[0-9a-f]{64}\\Z");
    static final Pattern TIMESTAMP = Pattern.compile(
            "[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\\Z");
    static final Pattern DATE = Pattern.compile("[0-9]{4}-[0-9]{2}-[0-9]{2}\\Z");
    static final Pattern MONEY = Pattern.compile("(?:0|[1-9][0-9]{0,11})\\.[0-9]{2}\\Z");
    static final Set<String> ACK_STATUSES = Collections.unmodifiableSet(new HashSet<String>(
            Arrays.asList("applied", "duplicate", "conflict", "quarantined", "rejected")));
    static final Set<String> DELTA_ENTITIES = Collections.unmodifiableSet(new HashSet<String>(
            Arrays.asList("student", "enrollment", "payment", "billing")));

    private WireSupport() { }

    @SuppressWarnings("unchecked")
    static Map<String, Object> mapping(Object value, int maxBytes) {
        if (value instanceof String) value = WireJson.parse((String) value, maxBytes);
        else if (value instanceof byte[]) value = WireJson.parse((byte[]) value, maxBytes);
        if (!(value instanceof Map)) throw RelayException.validation("Wire value must be a JSON object");
        Map<String, Object> map = (Map<String, Object>) value;
        WireJson.encode(map, maxBytes);
        return map;
    }

    static void fields(Map<String, Object> value, Set<String> required, Set<String> optional) {
        Set<String> allowed = new HashSet<String>(required);
        allowed.addAll(optional);
        for (Object key : value.keySet()) {
            if (!(key instanceof String) || !allowed.contains(key)) {
                throw RelayException.validation("Unknown wire field");
            }
        }
        if (!value.keySet().containsAll(required)) throw RelayException.validation("Missing wire field");
    }

    static String identifier(Object value, String name) {
        if (!(value instanceof String) || !IDENTIFIER.matcher((String) value).matches()) {
            throw RelayException.validation(name + " has an invalid identifier format");
        }
        return (String) value;
    }

    static String text(Object value, String name, int maximum) {
        if (!(value instanceof String)) throw RelayException.validation(name + " must be text");
        String text = (String) value;
        if (text.isEmpty() || !text.equals(stripPython(text)) || codePointLength(text) > maximum) {
            throw RelayException.validation(name + " must be a bounded trimmed string");
        }
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            if (c < 32 || c == 127) throw RelayException.validation(name + " contains control characters");
        }
        return text;
    }

    static String hash(Object value, String name) {
        if (!(value instanceof String) || !HASH.matcher((String) value).matches()) {
            throw RelayException.validation(name + " must be a SHA-256 content identifier");
        }
        return (String) value;
    }

    static String signature(Object value, String name) {
        if (!(value instanceof String) || !SIGNATURE.matcher((String) value).matches()) {
            throw RelayException.validation(name + " must be a lowercase HMAC-SHA256 digest");
        }
        return (String) value;
    }

    static Object signatureValue(Map<String, Object> value) {
        return value.containsKey("signature") ? value.get("signature") : "";
    }

    static long integer(Object value, String name, long minimum, long maximum) {
        long number;
        if (value instanceof Long) number = (Long) value;
        else if (value instanceof Integer) number = (Integer) value;
        else if (value instanceof Short) number = (Short) value;
        else if (value instanceof Byte) number = (Byte) value;
        else if (value instanceof BigInteger) {
            BigInteger integer = (BigInteger) value;
            if (integer.compareTo(BigInteger.valueOf(minimum)) < 0
                    || integer.compareTo(BigInteger.valueOf(maximum)) > 0) {
                throw RelayException.validation(name + " is outside its allowed range");
            }
            number = integer.longValue();
        } else throw RelayException.validation(name + " must be an integer");
        if (number < minimum || number > maximum) throw RelayException.validation(name + " is outside its allowed range");
        return number;
    }

    static long databaseId(Object value, String name) {
        return integer(value, name, 1, RelayLimits.MAX_DATABASE_ID);
    }

    static boolean bool(Object value, String name) {
        if (!(value instanceof Boolean)) throw RelayException.validation(name + " must be a boolean");
        return (Boolean) value;
    }

    static String timestamp(Object value, String name) {
        String text = stringMatch(value, TIMESTAMP, name + " must be a UTC timestamp");
        timestampSeconds(text, name);
        return text;
    }

    static String date(Object value, String name) {
        String text = stringMatch(value, DATE, name + " must be an ISO date");
        validDate(text, name);
        return text;
    }

    static String money(Object value, String name, boolean positive) {
        String text = stringMatch(value, MONEY, name + " must be a bounded two-decimal string");
        if (positive && "0.00".equals(text)) throw RelayException.validation(name + " must be greater than zero");
        return text;
    }

    static String userId(Object value) {
        if (value instanceof BigInteger || value instanceof Long || value instanceof Integer
                || value instanceof Short || value instanceof Byte) {
            return Long.toString(databaseId(value, "user_id"));
        }
        return text(value, "user_id", RelayLimits.MAX_ID_LENGTH);
    }

    static String createOperation(String entity, Object operation) {
        return operation(entity, operation);
    }

    static String operation(String entity, Object operation) {
        if (!(entity instanceof String) || !(operation instanceof String)
                || !DELTA_ENTITIES.contains(entity)
                || !Arrays.asList("create", "update", "delete").contains(operation)) {
            throw RelayException.authorization("Entity/operation is not allowlisted");
        }
        return (String) operation;
    }

    static Map<String, Object> immutableMap(Map<?, ?> value) {
        if (value == null) throw RelayException.validation("Missing JSON object");
        Map<String, Object> copy = new LinkedHashMap<String, Object>();
        for (Map.Entry<?, ?> entry : value.entrySet()) {
            if (!(entry.getKey() instanceof String)) throw RelayException.validation("JSON object key is missing");
            copy.put((String) entry.getKey(), immutableValue(entry.getValue()));
        }
        return Collections.unmodifiableMap(copy);
    }

    static List<Object> immutableList(List<?> value) {
        if (value == null) throw RelayException.validation("Missing JSON array");
        List<Object> copy = new ArrayList<Object>(value.size());
        for (Object item : value) copy.add(immutableValue(item));
        return Collections.unmodifiableList(copy);
    }

    static Object mutableValue(Object value) {
        if (value instanceof Map) return mutableMap((Map<?, ?>) value);
        if (value instanceof List) {
            List<Object> result = new ArrayList<Object>();
            for (Object item : (List<?>) value) result.add(mutableValue(item));
            return result;
        }
        if (value instanceof byte[]) return ((byte[]) value).clone();
        return value;
    }

    static Map<String, Object> mutableMap(Map<?, ?> value) {
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        for (Map.Entry<?, ?> entry : value.entrySet()) {
            if (!(entry.getKey() instanceof String)) throw RelayException.validation("JSON object key is not a string");
            result.put((String) entry.getKey(), mutableValue(entry.getValue()));
        }
        return result;
    }

    static List<Map<String, Object>> mutableMaps(List<? extends Map<String, Object>> value) {
        List<Map<String, Object>> result = new ArrayList<Map<String, Object>>(value.size());
        for (Map<String, Object> item : value) result.add(mutableMap(item));
        return result;
    }

    static long timestampSeconds(String value, String name) {
        int year = digits(value, 0, 4);
        int month = digits(value, 5, 7);
        int day = digits(value, 8, 10);
        int hour = digits(value, 11, 13);
        int minute = digits(value, 14, 16);
        int second = digits(value, 17, 19);
        validDate(value.substring(0, 10), name);
        if (hour > 23 || minute > 59 || second > 59) {
            throw RelayException.validation(name + " is not a valid timestamp");
        }
        return daysFromCivil(year, month, day) * 86_400L + hour * 3_600L + minute * 60L + second;
    }

    static boolean pythonRowIdEquals(Object value, long entityId) {
        if (value instanceof BigInteger || value instanceof Long || value instanceof Integer
                || value instanceof Short || value instanceof Byte) {
            try {
                return integer(value, "row id", Long.MIN_VALUE, Long.MAX_VALUE) == entityId;
            } catch (RelayException exc) {
                return false;
            }
        }
        if (value instanceof Double) {
            double number = (Double) value;
            return !Double.isNaN(number) && number == entityId;
        }
        if (value instanceof Float) {
            float number = (Float) value;
            return !Float.isNaN(number) && number == entityId;
        }
        // Python considers True == 1; preserve that wire behavior while entity_id itself stays strict.
        return Boolean.TRUE.equals(value) && entityId == 1;
    }

    private static Object immutableValue(Object value) {
        if (value instanceof Map) return immutableMap((Map<?, ?>) value);
        if (value instanceof List) return immutableList((List<?>) value);
        if (value instanceof byte[]) return ((byte[]) value).clone();
        return value;
    }

    private static String stringMatch(Object value, Pattern pattern, String message) {
        if (!(value instanceof String) || !pattern.matcher((String) value).matches()) {
            throw RelayException.validation(message);
        }
        return (String) value;
    }

    private static int codePointLength(String value) {
        return value.codePointCount(0, value.length());
    }

    private static String stripPython(String value) {
        int start = 0;
        int end = value.length();
        while (start < end) {
            int cp = value.codePointAt(start);
            if (!pythonWhitespace(cp)) break;
            start += Character.charCount(cp);
        }
        while (end > start) {
            int cp = value.codePointBefore(end);
            if (!pythonWhitespace(cp)) break;
            end -= Character.charCount(cp);
        }
        return value.substring(start, end);
    }

    private static boolean pythonWhitespace(int cp) {
        return cp == 0x20 || cp >= 0x09 && cp <= 0x0d || cp >= 0x1c && cp <= 0x1f
                || cp == 0x85 || cp == 0xa0 || cp == 0x1680 || cp >= 0x2000 && cp <= 0x200a
                || cp == 0x2028 || cp == 0x2029 || cp == 0x202f || cp == 0x205f || cp == 0x3000;
    }

    private static void validDate(String value, String name) {
        int year = digits(value, 0, 4);
        int month = digits(value, 5, 7);
        int day = digits(value, 8, 10);
        boolean leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
        int[] days = {31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
        if (year < 1 || month < 1 || month > 12 || day < 1 || day > days[month - 1]) {
            throw RelayException.validation(name + " is not a valid date");
        }
    }

    private static int digits(String value, int start, int end) {
        int result = 0;
        for (int i = start; i < end; i++) result = result * 10 + value.charAt(i) - '0';
        return result;
    }

    private static long daysFromCivil(int year, int month, int day) {
        int adjustedYear = year - (month <= 2 ? 1 : 0);
        int era = (adjustedYear >= 0 ? adjustedYear : adjustedYear - 399) / 400;
        int yearOfEra = adjustedYear - era * 400;
        int shiftedMonth = month + (month > 2 ? -3 : 9);
        int dayOfYear = (153 * shiftedMonth + 2) / 5 + day - 1;
        int dayOfEra = yearOfEra * 365 + yearOfEra / 4 - yearOfEra / 100 + dayOfYear;
        return (long) era * 146097L + dayOfEra - 719468L;
    }
}

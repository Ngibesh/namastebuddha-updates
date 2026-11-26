package com.namastebuddha.app.core.relay;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Immutable validation for create and narrowly scoped update/delete relay payloads. */
public final class Payloads {
    private static final Set<String> ENTITIES = Collections.unmodifiableSet(new HashSet<String>(
            Arrays.asList("student", "enrollment", "payment", "billing")));

    private Payloads() { }

    public static Map<String, Object> validate(String entity, Object payload) {
        return validate(entity, payload, RelayLimits.MAX_PAYLOAD_BYTES);
    }

    static Map<String, Object> validate(String entity, Object payload, int maxBytes) {
        return validate(entity, "create", payload, maxBytes);
    }

    public static Map<String, Object> validate(String entity, String operation, Object payload) {
        return validate(entity, operation, payload, RelayLimits.MAX_PAYLOAD_BYTES);
    }

    static Map<String, Object> validate(String entity, String operation, Object payload, int maxBytes) {
        if (entity == null || !ENTITIES.contains(entity)) {
            throw RelayException.authorization("Unknown payload entity");
        }
        operation = WireSupport.operation(entity, operation);
        Map<String, Object> source = WireSupport.mapping(payload, maxBytes);
        Set<String> required;
        Set<String> optional;
        if ("create".equals(operation)) {
            required = required(entity);
            optional = optional(entity);
        } else {
            required = set("id");
            optional = "update".equals(operation) ? mutable(entity) : Collections.<String>emptySet();
            if ("update".equals(operation) && source.size() == 1) {
                throw RelayException.validation("Update must contain at least one mutable field");
            }
        }
        WireSupport.fields(source, required, optional);
        List<String> names = new ArrayList<String>(source.keySet());
        Collections.sort(names, new Comparator<String>() {
            @Override public int compare(String left, String right) {
                return WireJson.compareCodePoints(left, right);
            }
        });
        Map<String, Object> result = new LinkedHashMap<String, Object>();
        for (String name : names) {
            Object value = source.get(name);
            if ("id".equals(name)) WireSupport.databaseId(value, name);
            else if ("student".equals(entity)) validateStudentField(name, value);
            else if ("enrollment".equals(entity)) validateEnrollmentField(name, value);
            else if ("payment".equals(entity)) validatePaymentField(name, value);
            else validateBillingField(name, value);
            result.put(name, value);
        }
        Map<String, Object> immutable = WireSupport.immutableMap(result);
        WireJson.encode(immutable, maxBytes);
        return immutable;
    }

    private static Set<String> required(String entity) {
        if ("student".equals(entity)) return set("admission_no", "name", "admission_date");
        if ("enrollment".equals(entity)) return set("student_id", "course_id", "start_date");
        if ("payment".equals(entity)) return set("student_id", "amount", "date");
        return set("invoice_no", "student_id", "amount", "date");
    }

    private static Set<String> optional(String entity) {
        if ("student".equals(entity)) {
            return set("father_name", "phone", "email", "address", "license_category");
        }
        if ("enrollment".equals(entity)) return set("fee", "discount");
        if ("payment".equals(entity)) return set("course_id", "method", "receipt_no");
        return set("discount", "tax", "method");
    }

    private static Set<String> mutable(String entity) {
        if ("student".equals(entity)) {
            return set("admission_no", "name", "father_name", "phone", "email", "address",
                    "license_category", "admission_date");
        }
        if ("enrollment".equals(entity)) return set("course_id", "start_date", "fee", "discount");
        if ("payment".equals(entity)) return set("date", "method");
        return set("amount", "discount", "tax", "date", "method");
    }

    private static void validateStudentField(String name, Object value) {
        if ("admission_no".equals(name)) identifier(value, name, 64);
        else if ("name".equals(name) || "father_name".equals(name)) text(value, name, 200);
        else if ("admission_date".equals(name)) WireSupport.date(value, name);
        else if ("phone".equals(name)) text(value, name, 32);
        else if ("email".equals(name)) text(value, name, 254);
        else if ("address".equals(name)) text(value, name, 500);
        else if ("license_category".equals(name)) text(value, name, 64);
        else throw RelayException.validation("Unknown student payload field");
    }

    private static void validateEnrollmentField(String name, Object value) {
        if ("student_id".equals(name) || "course_id".equals(name)) WireSupport.databaseId(value, name);
        else if ("start_date".equals(name)) WireSupport.date(value, name);
        else if ("fee".equals(name) || "discount".equals(name)) WireSupport.money(value, name, false);
        else throw RelayException.validation("Unknown enrollment payload field");
    }

    private static void validatePaymentField(String name, Object value) {
        if ("student_id".equals(name) || "course_id".equals(name)) WireSupport.databaseId(value, name);
        else if ("amount".equals(name)) WireSupport.money(value, name, true);
        else if ("date".equals(name)) WireSupport.date(value, name);
        else if ("method".equals(name)) text(value, name, 32);
        else if ("receipt_no".equals(name)) identifier(value, name, 64);
        else throw RelayException.validation("Unknown payment payload field");
    }

    private static void validateBillingField(String name, Object value) {
        if ("invoice_no".equals(name)) identifier(value, name, 64);
        else if ("student_id".equals(name)) WireSupport.databaseId(value, name);
        else if ("amount".equals(name)) WireSupport.money(value, name, true);
        else if ("date".equals(name)) WireSupport.date(value, name);
        else if ("discount".equals(name) || "tax".equals(name)) WireSupport.money(value, name, false);
        else if ("method".equals(name)) text(value, name, 32);
        else throw RelayException.validation("Unknown billing payload field");
    }

    private static void identifier(Object value, String name, int maximum) {
        String identifier = WireSupport.identifier(value, name);
        if (identifier.length() > maximum) throw RelayException.validation(name + " exceeds its length limit");
    }

    private static void text(Object value, String name, int maximum) {
        WireSupport.text(value, name, maximum);
    }

    private static Set<String> set(String... values) {
        return new HashSet<String>(Arrays.asList(values));
    }
}

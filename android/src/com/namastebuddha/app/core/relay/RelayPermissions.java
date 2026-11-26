package com.namastebuddha.app.core.relay;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Map;

/** Maps live ERP permissions to explicit operation-scoped signed envelope grants. */
public final class RelayPermissions {
    private RelayPermissions() { }

    public static List<EntityPermission> fromUser(Map<String, Object> user) throws Exception {
        if (user == null) throw RelayException.authorization("Missing ERP user");
        String userId = String.valueOf(WireSupport.userId(user.get("id")));
        if (userId.isEmpty()) throw RelayException.authorization("Missing ERP user id");
        Object role = user.get("role");
        boolean admin = role instanceof String && "admin".equalsIgnoreCase((String) role);
        Map<String, Object> grants = user.get("permissions") instanceof Map
                ? RelayJson.objectValue(user.get("permissions")) : Collections.<String, Object>emptyMap();
        List<EntityPermission> result = new ArrayList<EntityPermission>();
        for (String entity : Arrays.asList("billing", "enrollment", "payment", "student")) {
            boolean allowed = admin;
            String[] keys = keys(entity);
            for (String key : keys) {
                Object value = grants.get(key);
                if (Boolean.TRUE.equals(value) || value instanceof Number && ((Number) value).intValue() != 0) allowed = true;
            }
            if (allowed) {
                result.add(new EntityPermission(entity, "create"));
                result.add(new EntityPermission(entity, "update"));
                result.add(new EntityPermission(entity, "delete"));
            }
        }
        if (result.isEmpty()) throw RelayException.authorization("User has no relay permissions");
        return result;
    }

    private static String[] keys(String entity) {
        if ("student".equals(entity)) return new String[]{"admissions"};
        if ("enrollment".equals(entity)) return new String[]{"enrollments", "students"};
        if ("payment".equals(entity)) return new String[]{"payments"};
        return new String[]{"billing"};
    }
}

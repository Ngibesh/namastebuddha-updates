package com.namastebuddha.app.core.relay;

/** Stable, non-sensitive failure categories for relay wire validation. */
public final class RelayException extends IllegalArgumentException {
    private static final long serialVersionUID = 1L;
    private final String code;

    RelayException(String message, String code) {
        super(message);
        this.code = code;
    }

    public String code() {
        return code;
    }

    static RelayException validation(String message) {
        return new RelayException(message, "validation_error");
    }

    static RelayException integrity(String message) {
        return new RelayException(message, "integrity_error");
    }

    static RelayException authentication(String message) {
        return new RelayException(message, "authentication_error");
    }

    static RelayException invalidSecret(String message) {
        return new RelayException(message, "invalid_secret");
    }

    static RelayException authorization(String message) {
        return new RelayException(message, "authorization_error");
    }
}

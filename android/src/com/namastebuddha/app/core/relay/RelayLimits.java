package com.namastebuddha.app.core.relay;

/** Wire bounds copied from the canonical Python relay protocol. */
public final class RelayLimits {
    public static final int SCHEMA_VERSION = 1;
    public static final int MAX_MESSAGE_BYTES = 512 * 1024;
    public static final int MAX_ENVELOPE_BYTES = 16 * 1024;
    public static final int MAX_PAYLOAD_BYTES = 16 * 1024;
    public static final int MAX_JOURNAL_ENTRIES = 100;
    public static final int MAX_JSON_DEPTH = 8;
    public static final int MAX_ID_LENGTH = 128;
    public static final int MAX_TEXT_LENGTH = 256;
    public static final int MAX_DATABASE_ID = 2_147_483_647;
    public static final int MIN_SECRET_BYTES = 32;
    public static final int MAX_SECRET_BYTES = 256;
    public static final long MAX_SEQUENCE = 9_223_372_036_854_775_807L;
    public static final long MAX_UNIX_SECONDS = 253_402_300_799L;
    public static final int MAX_DELTA_CHANGES = 100;
    public static final int MAX_DELTA_CHANGE_BYTES = 64 * 1024;
    public static final int DELTA_SCHEMA_VERSION = 2;
    public static final int MAX_DELTA_PAGE_COUNT = 500;

    private RelayLimits() { }
}

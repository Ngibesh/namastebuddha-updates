package com.namastebuddha.app.core.relay;

import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Canonical immutable relay paths; no caller-supplied path reaches Graph unvalidated. */
public final class RelayPaths {
    public static final String ROOT = "Namaste Buddha ERP/DEVICE_RELAY/v1";
    public static final String INBOX = ROOT + "/inbox";
    public static final String ACKNOWLEDGEMENTS = ROOT + "/acknowledgements";
    public static final String DELTAS = ROOT + "/deltas";
    private static final int SEQUENCE_WIDTH = 20;
    private static final Pattern IDENTIFIER = Pattern.compile("[A-Za-z0-9][A-Za-z0-9._-]{0,127}");
    private static final Pattern INBOX_NAME = Pattern.compile("([0-9]{20})-([A-Za-z0-9][A-Za-z0-9._-]{0,127})\\.json");
    private static final Pattern ACK_NAME = Pattern.compile("([A-Za-z0-9][A-Za-z0-9._-]{0,127})\\.json");
    private static final Pattern DELTA_NAME = Pattern.compile(
            "([0-9]{20})-([0-9]{20})-([bd])-([0-9a-f]{16})\\.json");

    private RelayPaths() { }

    public static String inbox(String deviceId, long sequence, String journalId) {
        identifier(deviceId);
        identifier(journalId);
        sequence(sequence);
        return INBOX + "/" + deviceId + "/" + padded(sequence) + "-" + journalId + ".json";
    }

    public static String acknowledgement(String deviceId, String journalId) {
        identifier(deviceId);
        identifier(journalId);
        return ACKNOWLEDGEMENTS + "/" + deviceId + "/" + journalId + ".json";
    }

    public static String delta(String deviceId, long fromRevision, long toRevision,
                               boolean baseline, String contentId) {
        identifier(deviceId);
        revision(fromRevision);
        revision(toRevision);
        if (toRevision < fromRevision) throw RelayException.validation("to_revision precedes from_revision");
        if (baseline && fromRevision != 0) throw RelayException.validation("Baseline must start at revision zero");
        if (!baseline && toRevision <= fromRevision) {
            throw RelayException.validation("Ordered delta must advance the revision");
        }
        if (contentId == null || !contentId.matches("sha256:[0-9a-f]{64}")) {
            throw RelayException.validation("Delta content ID is invalid");
        }
        return DELTAS + "/" + deviceId + "/" + padded(fromRevision) + "-" + padded(toRevision)
                + "-" + (baseline ? "b" : "d") + "-" + contentId.substring(7, 23) + ".json";
    }

    public static InboxLocation parseInbox(String path) {
        String rest = childPath(path, INBOX);
        String[] parts = rest.split("/", -1);
        if (parts.length != 2) throw RelayException.validation("Inbox path is invalid");
        identifier(parts[0]);
        Matcher match = INBOX_NAME.matcher(parts[1]);
        if (!match.matches()) throw RelayException.validation("Inbox filename is invalid");
        long value = parsePadded(match.group(1));
        String journalId = match.group(2);
        String expected = inbox(parts[0], value, journalId);
        if (!expected.equals(path)) throw RelayException.validation("Inbox path is not canonical");
        return new InboxLocation(parts[0], value, journalId, expected);
    }

    public static AckLocation parseAcknowledgement(String path) {
        String rest = childPath(path, ACKNOWLEDGEMENTS);
        String[] parts = rest.split("/", -1);
        if (parts.length != 2) throw RelayException.validation("Acknowledgement path is invalid");
        identifier(parts[0]);
        Matcher match = ACK_NAME.matcher(parts[1]);
        if (!match.matches()) throw RelayException.validation("Acknowledgement filename is invalid");
        String journalId = match.group(1);
        String expected = acknowledgement(parts[0], journalId);
        if (!expected.equals(path)) throw RelayException.validation("Acknowledgement path is not canonical");
        return new AckLocation(parts[0], journalId, expected);
    }

    public static DeltaLocation parseDelta(String path) {
        String rest = childPath(path, DELTAS);
        String[] parts = rest.split("/", -1);
        if (parts.length != 2) throw RelayException.validation("Delta path is invalid");
        identifier(parts[0]);
        Matcher match = DELTA_NAME.matcher(parts[1]);
        if (!match.matches()) throw RelayException.validation("Delta filename is invalid");
        long from = parsePadded(match.group(1));
        long to = parsePadded(match.group(2));
        boolean baseline = "b".equals(match.group(3));
        String digest = match.group(4);
        String expected = delta(parts[0], from, to, baseline, "sha256:" + digest + repeat('0', 48));
        if (!expected.equals(path)) throw RelayException.validation("Delta path is not canonical");
        return new DeltaLocation(parts[0], from, to, baseline, digest, expected);
    }

    public static String inboxFolder(String deviceId) {
        identifier(deviceId);
        return INBOX + "/" + deviceId;
    }

    public static String deltaFolder(String deviceId) {
        identifier(deviceId);
        return DELTAS + "/" + deviceId;
    }

    private static String childPath(String path, String folder) {
        if (path == null || path.isEmpty() || path.length() > 1024 || path.contains("\\")) {
            throw RelayException.validation("Relay path is invalid");
        }
        String prefix = folder + "/";
        if (!path.startsWith(prefix)) throw RelayException.validation("Path is outside the relay folder");
        return path.substring(prefix.length());
    }

    private static void identifier(String value) {
        if (value == null || !IDENTIFIER.matcher(value).matches()) {
            throw RelayException.validation("Relay identifier is invalid");
        }
    }

    private static void sequence(long value) {
        if (value < 1 || value > RelayLimits.MAX_SEQUENCE) throw RelayException.validation("Sequence is invalid");
    }

    private static void revision(long value) {
        if (value < 0 || value > RelayLimits.MAX_SEQUENCE) throw RelayException.validation("Revision is invalid");
    }

    private static long parsePadded(String value) {
        try {
            long parsed = Long.parseLong(value);
            if (padded(parsed).equals(value)) return parsed;
        } catch (NumberFormatException ignored) { }
        throw RelayException.validation("Padded relay number is invalid");
    }

    private static String padded(long value) {
        String text = Long.toString(value);
        return repeat('0', SEQUENCE_WIDTH - text.length()) + text;
    }

    private static String repeat(char value, int count) {
        char[] out = new char[count];
        java.util.Arrays.fill(out, value);
        return new String(out);
    }

    public static final class InboxLocation {
        private final String deviceId, journalId, path;
        private final long sequence;
        private InboxLocation(String deviceId, long sequence, String journalId, String path) {
            this.deviceId = deviceId;
            this.sequence = sequence;
            this.journalId = journalId;
            this.path = path;
        }
        public String deviceId() { return deviceId; }
        public long sequence() { return sequence; }
        public String journalId() { return journalId; }
        public String path() { return path; }
    }

    public static final class AckLocation {
        private final String deviceId, journalId, path;
        private AckLocation(String deviceId, String journalId, String path) {
            this.deviceId = deviceId;
            this.journalId = journalId;
            this.path = path;
        }
        public String deviceId() { return deviceId; }
        public String journalId() { return journalId; }
        public String path() { return path; }
    }

    public static final class DeltaLocation {
        private final String deviceId, path, digest;
        private final long fromRevision, toRevision;
        private final boolean baseline;
        private DeltaLocation(String deviceId, long fromRevision, long toRevision,
                              boolean baseline, String digest, String path) {
            this.deviceId = deviceId;
            this.fromRevision = fromRevision;
            this.toRevision = toRevision;
            this.baseline = baseline;
            this.digest = digest;
            this.path = path;
        }
        public String deviceId() { return deviceId; }
        public long fromRevision() { return fromRevision; }
        public long toRevision() { return toRevision; }
        public boolean baseline() { return baseline; }
        public String digest() { return digest; }
        public String path() { return path; }
    }
}

package com.namastebuddha.app;

import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.speech.tts.TextToSpeech;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.GeneralSecurityException;
import java.util.Locale;

/** Foreground watcher for one explicitly confirmed ERP origin. No discovery failover. */
public class AlertService extends Service {
    public static final String PREFS = "namaste_buddha";
    public static final String KEY_SERVER = "server_url";
    private static final String TAG = "NamasteAlerts";
    private static final long INTERVAL_MS = 15000;
    private static final long MAX_RESPONSE_BYTES = 1024 * 1024;
    static final String ACTION_STOP = "com.namastebuddha.app.STOP_ALERTS";

    private volatile boolean running = true;
    private volatile int currentStartId = -1;
    private Thread worker;
    private volatile HttpURLConnection activeConnection;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final SharedPreferences.OnSharedPreferenceChangeListener preferenceListener =
            new SharedPreferences.OnSharedPreferenceChangeListener() {
                @Override public void onSharedPreferenceChanged(SharedPreferences prefs, String key) {
                    if (MainActivity.NativeSecurity.KEY_TOKEN.equals(key)
                            || MainActivity.NativeSecurity.KEY_TOKEN_CIPHERTEXT.equals(key)
                            || MainActivity.NativeSecurity.KEY_AUTH_ORIGIN.equals(key)
                            || MainActivity.NativeSecurity.KEY_CONFIRMED_ORIGIN.equals(key)
                            || MainActivity.NativeSecurity.KEY_VERIFIED_USER_ID.equals(key)
                            || MainActivity.NativeSecurity.KEY_VERIFIED_SCOPE.equals(key)
                            || MainActivity.NativeSecurity.KEY_MIGRATION_SOURCE_SCOPE.equals(key)
                            || MainActivity.NativeSecurity.KEY_MIGRATION_USER_ID.equals(key)
                            || MainActivity.NativeSecurity.KEY_MIGRATION_ORIGIN.equals(key)
                            || KEY_SERVER.equals(key)) {
                        handler.post(new Runnable() {
                            @Override public void run() {
                                if (!canPoll()) stopBackground();
                            }
                        });
                    }
                }
            };

    @Override
    public void onCreate() {
        super.onCreate();
        prefs().registerOnSharedPreferenceChangeListener(preferenceListener);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        currentStartId = startId;
        if ((intent != null && ACTION_STOP.equals(intent.getAction())) || !canPoll()) {
            stopBackground();
            return START_NOT_STICKY;
        }
        running = true;
        startForeground(Notifications.FOREGROUND_ID, Notifications.foreground(this));
        if (worker == null || !worker.isAlive()) {
            worker = new Thread(new Runnable() {
                @Override public void run() { loop(); }
            }, "erp-alert-watch");
            worker.start();
        }
        return START_NOT_STICKY;
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private boolean canPoll() {
        try {
            return snapshotCredentials() != null;
        } catch (Exception exc) {
            Log.w(TAG, "No usable origin-bound token; alerts stopped", exc);
            return false;
        }
    }

    private AlertCredentials snapshotCredentials() {
        SharedPreferences p = prefs();
        try {
            synchronized (MainActivity.NativeSecurity.CREDENTIAL_LOCK) {
                String origin = MainActivity.NativeSecurity.confirmedOrigin(p);
                String server = MainActivity.NativeSecurity.normalizeServerBase(p.getString(KEY_SERVER, null));
                if (origin == null || server == null || !MainActivity.NativeSecurity.isAllowedServerBase(server)
                        || !origin.equals(MainActivity.NativeSecurity.canonicalOrigin(server))) return null;
                String token = MainActivity.NativeSecurity.readTokenForOrigin(p, origin);
                if (token == null || token.isEmpty()) return null;
                return new AlertCredentials(server, origin, token);
            }
        } catch (GeneralSecurityException | RuntimeException unavailable) {
            return null;
        }
    }

    private boolean isCurrent(AlertCredentials credentials) {
        if (credentials == null) return false;
        AlertCredentials current = snapshotCredentials();
        return current != null && current.server.equals(credentials.server)
                && current.origin.equals(credentials.origin) && current.token.equals(credentials.token);
    }

    private void stopBackground() {
        running = false;
        if (activeConnection != null) {
            try { activeConnection.disconnect(); } catch (Exception ignored) { }
        }
        if (worker != null) worker.interrupt();
        try { stopForeground(true); } catch (Exception ignored) { }
        stopSelf(currentStartId >= 0 ? currentStartId : -1);
    }

    private void loop() {
        while (running) {
            try {
                if (!pollOnce()) {
                    stopBackground();
                    break;
                }
            } catch (Exception exc) {
                Log.w(TAG, "poll failed", exc);
            }
            try {
                Thread.sleep(INTERVAL_MS);
            } catch (InterruptedException exc) {
                break;
            }
        }
    }

    private String fetch(AlertCredentials credentials, String path) throws Exception {
        if (!running || !isCurrent(credentials)) throw new SecurityException("Alerts stopped before request");
        String server = credentials.server;
        String token = credentials.token;
        if (!MainActivity.NativeSecurity.isAllowedServerBase(server)
                || !MainActivity.NativeSecurity.sameOrigin(server, credentials.origin)) {
            throw new SecurityException("Alert server is not the confirmed origin");
        }
        HttpURLConnection conn = (HttpURLConnection) new URL(server + path).openConnection();
        activeConnection = conn;
        try {
            conn.setConnectTimeout(8000);
            conn.setReadTimeout(8000);
            conn.setInstanceFollowRedirects(false);
            conn.setRequestProperty("Authorization", "Bearer " + token);
            conn.setRequestProperty("Accept", "application/json");
            if (!running || !isCurrent(credentials)) throw new SecurityException("Alerts stopped before send");
            int status = conn.getResponseCode();
            if (status != 200) {
                Log.w(TAG, "ERP returned HTTP " + status + "; configured server retained");
                return null;
            }
            if (conn.getContentLengthLong() > MAX_RESPONSE_BYTES) throw new Exception("Alert response is too large");
            InputStream in = conn.getInputStream();
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) {
                if (out.size() + n > MAX_RESPONSE_BYTES) throw new Exception("Alert response is too large");
                out.write(buf, 0, n);
            }
            in.close();
            return new String(out.toByteArray(), "UTF-8");
        } finally {
            conn.disconnect();
            if (activeConnection == conn) activeConnection = null;
        }
    }

    private boolean pollOnce() throws Exception {
        SharedPreferences p = prefs();
        AlertCredentials credentials = snapshotCredentials();
        if (credentials == null) return false;

        String raw;
        try {
            raw = fetch(credentials, "/api/rt/events");
        } catch (Exception exc) {
            Log.w(TAG, "realtime poll failed; no alternate origin attempted", exc);
            return isCurrent(credentials);
        }
        if (raw == null) return true;
        if (!isCurrent(credentials)) return false;
        JSONObject feed = new JSONObject(raw);

        watch(p, credentials, feed, "last_payment", "last_pay_id", "New payment received", new Formatter() {
            public String format(JSONObject o) {
                return o.optString("student", "Student") + " · Rs. "
                        + money(o.optDouble("amount", 0)) + " · " + o.optString("method", "Cash");
            }
        });
        watch(p, credentials, feed, "last_student", "last_stu_id", "New student admitted", new Formatter() {
            public String format(JSONObject o) {
                String no = o.optString("admission_no", "");
                return o.optString("name", "Student") + (no.isEmpty() ? "" : " · " + no);
            }
        });
        watch(p, credentials, feed, "last_admission", "last_adm_id", "New admission form", new Formatter() {
            public String format(JSONObject o) {
                String no = o.optString("form_no", "");
                return o.optString("student", "Student") + (no.isEmpty() ? "" : " · " + no);
            }
        });
        watch(p, credentials, feed, "last_schedule", "last_sch_id", "Class scheduled", new Formatter() {
            public String format(JSONObject o) {
                return join(o.optString("student", ""), o.optString("instructor", ""),
                        o.optString("date", ""), o.optString("time", ""));
            }
        });
        watch(p, credentials, feed, "last_invoice", "last_inv_id", "New invoice created", new Formatter() {
            public String format(JSONObject o) {
                return o.optString("invoice_no", "") + " · Rs. " + money(o.optDouble("total", 0));
            }
        });
        watch(p, credentials, feed, "last_expense", "last_exp_id", "New expense recorded", new Formatter() {
            public String format(JSONObject o) {
                return o.optString("category", "Expense") + " · Rs. " + money(o.optDouble("amount", 0))
                        + (o.optString("vendor", "").isEmpty() ? "" : " · " + o.optString("vendor", ""));
            }
        });

        maybeRemindDues(p, credentials);
        return true;
    }

    /** Fee and class reminders for admin/staff, even when the app is closed. */
    private void maybeRemindDues(SharedPreferences p, AlertCredentials credentials) {
        long now = System.currentTimeMillis();
        if (now - p.getLong("reminder_check", 0) < 10 * 60 * 1000L) return;
        p.edit().putLong("reminder_check", now).apply();
        String raw;
        try { raw = fetch(credentials, "/api/reminders/due?days=2"); }
        catch (Exception exc) { Log.w(TAG, "reminder fetch failed", exc); return; }
        if (raw == null || !isCurrent(credentials)) return;
        try {
            JSONObject d = new JSONObject(raw);
            int count = d.optInt("count", 0);
            double total = d.optDouble("total_due", 0);
            JSONArray sched = d.optJSONArray("schedules");
            int sc = sched == null ? 0 : sched.length();
            if (count == 0 && sc == 0) return;
            String sig = count + "|" + Math.round(total) + "|" + sc;
            long lastNotify = p.getLong("reminder_notify", 0);
            if (sig.equals(p.getString("reminder_sig", "")) && now - lastNotify < 6 * 60 * 60 * 1000L) return;
            boolean ne = "ne".equals(p.getString("lang", "en"));
            String first = "";
            JSONArray students = d.optJSONArray("students");
            if (students != null && students.length() > 0) first = students.getJSONObject(0).optString("name", "");
            String title = ne ? "शुल्क तिर्न बाँकी छ" : "Fee reminder";
            String body;
            if (ne) {
                body = count + " विद्यार्थीको " + money(total) + " रुपैयाँ शुल्क बाँकी छ।";
                if (!first.isEmpty()) body += " " + first + " बाट सुरु गर्नुहोस्।";
                if (sc > 0) body += " आज " + sc + " कक्षा तालिका छ।";
                body += " कृपया फोन गरेर भुक्तानी लिनुहोस्।";
            } else {
                body = count + " students owe Rs. " + money(total) + ".";
                if (!first.isEmpty()) body += " Start with " + first + ".";
                if (sc > 0) body += " " + sc + " class schedules are due today.";
                body += " Please call and collect the payment.";
            }
            if (!isCurrent(credentials)) return;
            Notifications.post(this, title, body);
            speakReminder(title + ". " + body, ne);
            p.edit().putString("reminder_sig", sig).putLong("reminder_notify", now).apply();
        } catch (Exception exc) {
            Log.w(TAG, "reminder parse failed", exc);
        }
    }

    private TextToSpeech tts;
    private String pendingSpeech;

    private void speakReminder(String text, final boolean ne) {
        try {
            if (tts == null) {
                pendingSpeech = text;
                tts = new TextToSpeech(getApplicationContext(), new TextToSpeech.OnInitListener() {
                    @Override public void onInit(int status) {
                        if (status != TextToSpeech.SUCCESS || !running) return;
                        String say = pendingSpeech;
                        pendingSpeech = null;
                        speakWithLanguage(say, ne);
                    }
                });
                return;
            }
            speakWithLanguage(text, ne);
        } catch (Exception ignored) { }
    }

    private void speakWithLanguage(String text, boolean ne) {
        try {
            if (!running || tts == null || text == null || text.isEmpty()) return;
            Locale loc = ne ? new Locale("ne", "NP") : Locale.US;
            int ok = tts.setLanguage(loc);
            if (ok == TextToSpeech.LANG_MISSING_DATA || ok == TextToSpeech.LANG_NOT_SUPPORTED) tts.setLanguage(Locale.US);
            tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "erp-reminder");
        } catch (Exception ignored) { }
    }

    private static final class AlertCredentials {
        final String server;
        final String origin;
        final String token;

        AlertCredentials(String server, String origin, String token) {
            this.server = server;
            this.origin = origin;
            this.token = token;
        }
    }

    private interface Formatter { String format(JSONObject o); }

    private void watch(SharedPreferences p, AlertCredentials credentials, JSONObject feed,
                       String key, String storeKey, String title, Formatter formatter) {
        JSONObject item = feed.optJSONObject(key);
        if (item == null) return;
        long id = item.optLong("id", 0);
        long seen = p.getLong(storeKey, -1);
        if (seen == -1) {
            p.edit().putLong(storeKey, id).apply();
            return;
        }
        if (id > seen) {
            if (!isCurrent(credentials)) return;
            Notifications.post(this, localize(p, title), formatter.format(item));
            p.edit().putLong(storeKey, id).apply();
        }
    }

    private String localize(SharedPreferences p, String title) {
        if (!"ne".equals(p.getString("lang", "en"))) return title;
        if ("New payment received".equals(title)) return "नयाँ भुक्तानी प्राप्त भयो";
        if ("New student admitted".equals(title)) return "नयाँ विद्यार्थी भर्ना भयो";
        if ("New admission form".equals(title)) return "नयाँ भर्ना फारम";
        if ("Class scheduled".equals(title)) return "नयाँ कक्षा तालिका";
        if ("New invoice created".equals(title)) return "नयाँ बिल बन्यो";
        if ("New expense recorded".equals(title)) return "नयाँ खर्च दर्ता भयो";
        return title;
    }

    private static String join(String... parts) {
        StringBuilder sb = new StringBuilder();
        for (String s : parts) {
            if (s == null || s.isEmpty()) continue;
            if (sb.length() > 0) sb.append(" · ");
            sb.append(s);
        }
        return sb.toString();
    }

    private static String money(double value) {
        if (Math.abs(value - Math.rint(value)) < 0.005) return String.format(Locale.US, "%,.0f", value);
        return String.format(Locale.US, "%,.2f", value);
    }

    @Override
    public void onDestroy() {
        running = false;
        prefs().unregisterOnSharedPreferenceChangeListener(preferenceListener);
        handler.removeCallbacksAndMessages(null);
        if (activeConnection != null) {
            try { activeConnection.disconnect(); } catch (Exception ignored) { }
        }
        if (worker != null) worker.interrupt();
        if (tts != null) {
            try { tts.stop(); tts.shutdown(); } catch (Exception ignored) { }
            tts = null;
        }
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}

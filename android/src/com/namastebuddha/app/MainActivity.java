package com.namastebuddha.app;

import android.app.Activity;
import android.app.DownloadManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.UUID;

public class MainActivity extends Activity {
    private static final String PREFS = "namaste_buddha";
    private static final String KEY_SERVER = "server_url";
    private static final String KEY_TOKEN = "access_token";
    private static final String KEY_USER = "username";
    private static final String KEY_THEME = "theme";
    private static final String KEY_QUEUE = "pending_ops";

    private ScrollView rootScroll;
    private LinearLayout root;
    private TextView headerTitle;
    private TextView headerSubtitle;
    private TextView messageView;
    private LinearLayout content;
    private SharedPreferences prefs;
    private Handler handler = new Handler(Looper.getMainLooper());
    private boolean polling = false;
    private String currentScreen = "dashboard";
    private TextView pollText;

    private static class ApiResult {
        int status = -1;
        String body = "";
        String error = "";
    }

    private interface Callback {
        void onResult(ApiResult result);
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        setContentView(buildShell());
        String token = prefs.getString(KEY_TOKEN, "");
        if (token == null || token.isEmpty()) {
            showLogin();
        } else {
            showDashboard();
        }
    }

    @Override
    protected void onDestroy() {
        stopPolling();
        super.onDestroy();
    }

    private View buildShell() {
        rootScroll = new ScrollView(this);
        rootScroll.setFillViewport(true);
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        rootScroll.addView(root, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setPadding(24, 24, 24, 16);
        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.logo);
        logo.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
        logo.setLayoutParams(new LinearLayout.LayoutParams(dp(58), dp(58)));
        header.addView(logo);
        LinearLayout titles = new LinearLayout(this);
        titles.setOrientation(LinearLayout.VERTICAL);
        titles.setPadding(dp(14), 0, 0, 0);
        headerTitle = new TextView(this);
        headerTitle.setText("Namaste Buddha");
        headerTitle.setTextSize(24);
        headerTitle.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        headerSubtitle = new TextView(this);
        headerSubtitle.setText("Motor Driving Center");
        headerSubtitle.setTextSize(13);
        titles.addView(headerTitle);
        titles.addView(headerSubtitle);
        header.addView(titles);
        root.addView(header);

        messageView = new TextView(this);
        messageView.setPadding(dp(20), 0, dp(20), dp(8));
        messageView.setVisibility(View.GONE);
        root.addView(messageView);

        LinearLayout nav = new LinearLayout(this);
        nav.setOrientation(LinearLayout.HORIZONTAL);
        nav.setPadding(dp(10), 0, dp(10), dp(10));
        nav.addView(navButton("Dashboard", "dashboard"));
        nav.addView(navButton("Students", "students"));
        nav.addView(navButton("New", "new"));
        nav.addView(navButton("Payments", "payments"));
        nav.addView(navButton("Receipt", "receipt"));
        nav.addView(navButton("More", "more"));
        nav.addView(navButton("Settings", "settings"));
        root.addView(nav);

        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(16), dp(8), dp(16), dp(24));
        root.addView(content);
        applyTheme();
        return rootScroll;
    }

    private Button navButton(String text, final String screen) {
        Button b = new Button(this);
        b.setText(text);
        b.setPadding(dp(4), dp(6), dp(4), dp(6));
        b.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                openScreen(screen);
            }
        });
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        p.setMargins(dp(2), 0, dp(2), 0);
        b.setLayoutParams(p);
        return b;
    }

    private void openScreen(String screen) {
        if ("dashboard".equals(screen)) showDashboard();
        else if ("students".equals(screen)) showStudents();
        else if ("new".equals(screen)) showNewStudent();
        else if ("payments".equals(screen)) showPaymentForm();
        else if ("receipt".equals(screen)) showReceiptScreen();
        else if ("more".equals(screen)) showMoreScreen();
        else if ("settings".equals(screen)) showSettings();
    }

    private int dp(int value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    private boolean darkTheme() {
        return !"light".equals(prefs.getString(KEY_THEME, "dark"));
    }

    private int colorBg() { return darkTheme() ? Color.parseColor("#050505") : Color.parseColor("#f8fafc"); }
    private int colorCard() { return darkTheme() ? Color.parseColor("#111111") : Color.WHITE; }
    private int colorText() { return darkTheme() ? Color.parseColor("#f5f5f5") : Color.parseColor("#0f172a"); }
    private int colorMuted() { return darkTheme() ? Color.parseColor("#cbd5e1") : Color.parseColor("#475569"); }
    private int colorAccent() { return darkTheme() ? Color.parseColor("#d9232e") : Color.parseColor("#0f766e"); }

    private void applyTheme() {
        if (root != null) root.setBackgroundColor(colorBg());
        if (headerTitle != null) headerTitle.setTextColor(colorText());
        if (headerSubtitle != null) headerSubtitle.setTextColor(colorMuted());
        if (messageView != null) messageView.setTextColor(colorAccent());
        if (content != null) {
            for (int i = 0; i < content.getChildCount(); i++) {
                tintView(content.getChildAt(i));
            }
        }
    }

    private void tintView(View v) {
        if (v instanceof TextView && v != messageView) ((TextView) v).setTextColor(colorText());
        if (v instanceof EditText) {
            ((EditText) v).setTextColor(colorText());
            ((EditText) v).setHintTextColor(colorMuted());
            ((EditText) v).setBackgroundColor(colorCard());
        }
        if (v instanceof Button) ((Button) v).setTextColor(Color.WHITE);
        if (v instanceof LinearLayout) {
            LinearLayout l = (LinearLayout) v;
            for (int i = 0; i < l.getChildCount(); i++) tintView(l.getChildAt(i));
        }
    }

    private void clearContent() {
        stopPolling();
        if (content != null) content.removeAllViews();
    }

    private void setMessage(String text) {
        if (messageView == null) return;
        if (text == null || text.isEmpty()) {
            messageView.setVisibility(View.GONE);
        } else {
            messageView.setText(text);
            messageView.setVisibility(View.VISIBLE);
        }
    }

    private TextView heading(String text) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(22);
        v.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        v.setTextColor(colorText());
        v.setPadding(0, dp(10), 0, dp(10));
        content.addView(v);
        return v;
    }

    private TextView label(String text) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(13);
        v.setTextColor(colorText());
        v.setPadding(0, dp(6), 0, dp(2));
        content.addView(v);
        return v;
    }

    private TextView card(String text) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextSize(15);
        v.setTextColor(colorText());
        v.setPadding(dp(14), dp(12), dp(14), dp(12));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(colorCard());
        bg.setCornerRadius(dp(10));
        v.setBackground(bg);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        p.setMargins(0, dp(5), 0, dp(5));
        v.setLayoutParams(p);
        content.addView(v);
        return v;
    }

    private EditText field(String hint, String value, boolean password) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setText(value == null ? "" : value);
        e.setSingleLine(!password);
        if (password) e.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
        e.setTextColor(colorText());
        e.setHintTextColor(colorMuted());
        e.setBackgroundColor(colorCard());
        e.setPadding(dp(12), dp(10), dp(12), dp(10));
        content.addView(e);
        return e;
    }

    private Button button(String text, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextColor(Color.WHITE);
        b.setPadding(dp(8), dp(12), dp(8), dp(12));
        b.setOnClickListener(listener);
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        p.setMargins(0, dp(6), 0, dp(6));
        b.setLayoutParams(p);
        content.addView(b);
        return b;
    }

    private String serverUrl() {
        String s = prefs.getString(KEY_SERVER, "http://127.0.0.1:8787");
        if (s == null || s.trim().isEmpty()) s = "http://127.0.0.1:8787";
        s = s.trim();
        while (s.endsWith("/")) s = s.substring(0, s.length() - 1);
        return s;
    }

    private String token() {
        String t = prefs.getString(KEY_TOKEN, "");
        return t == null ? "" : t;
    }

    private void network(final String method, final String path, final JSONObject body,
                         boolean auth, final Callback cb) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                ApiResult result = new ApiResult();
                HttpURLConnection conn = null;
                try {
                    URL url = new URL(serverUrl() + path);
                    conn = (HttpURLConnection) url.openConnection();
                    conn.setConnectTimeout(10000);
                    conn.setReadTimeout(20000);
                    conn.setRequestMethod(method);
                    conn.setRequestProperty("Accept", "application/json");
                    if (body != null) {
                        byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
                        conn.setDoOutput(true);
                        conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                        conn.setFixedLengthStreamingMode(bytes.length);
                        OutputStream out = conn.getOutputStream();
                        out.write(bytes);
                        out.close();
                    }
                    if (auth && !token().isEmpty()) {
                        conn.setRequestProperty("Authorization", "Bearer " + token());
                    }
                    int code = conn.getResponseCode();
                    result.status = code;
                    java.io.InputStream stream = code >= 200 && code < 400 ?
                            conn.getInputStream() : conn.getErrorStream();
                    if (stream != null) {
                        BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8));
                        StringBuilder sb = new StringBuilder();
                        String line;
                        while ((line = reader.readLine()) != null) sb.append(line);
                        result.body = sb.toString();
                        stream.close();
                    }
                } catch (Exception e) {
                    result.status = 0;
                    result.error = e.getClass().getSimpleName() + ": " + String.valueOf(e.getMessage());
                } finally {
                    if (conn != null) conn.disconnect();
                }
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        cb.onResult(result);
                    }
                });
            }
        }).start();
    }

    private void showLogin() {
        currentScreen = "login";
        clearContent();
        setMessage("");
        heading("Sign in");
        label("Server address");
        final EditText server = field("http://192.168.1.20:8787", serverUrl(), false);
        label("Username");
        final EditText username = field("Username", prefs.getString(KEY_USER, ""), false);
        label("Password");
        final EditText password = field("Password", "", true);
        label("Device name");
        final EditText device = field("Device", android.os.Build.MODEL, false);
        button("Connect and sign in", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                final String base = server.getText().toString().trim();
                JSONObject body = new JSONObject();
                try {
                    body.put("username", username.getText().toString().trim());
                    body.put("password", password.getText().toString());
                    body.put("device_name", device.getText().toString().trim());
                } catch (Exception ignored) {}
                prefs.edit().putString(KEY_SERVER, base).putString(KEY_USER, username.getText().toString().trim()).apply();
                setMessage("Connecting...");
                network("POST", "/api/auth/login", body, false, new Callback() {
                    @Override
                    public void onResult(ApiResult r) {
                        if (r.status == 200) {
                            try {
                                JSONObject json = new JSONObject(r.body);
                                String tok = json.optString("access_token", "");
                                prefs.edit().putString(KEY_TOKEN, tok).apply();
                                setMessage("Signed in.");
                                showDashboard();
                            } catch (Exception e) {
                                setMessage("Invalid login response.");
                            }
                        } else {
                            setMessage("Sign-in failed. Check the server address and credentials. " + r.body + " " + r.error);
                        }
                    }
                });
            }
        });
        button("Check server health", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                prefs.edit().putString(KEY_SERVER, server.getText().toString().trim()).apply();
                network("GET", "/health", null, false, new Callback() {
                    @Override
                    public void onResult(ApiResult r) {
                        setMessage(r.status == 200 ? "Server is reachable." : "Server not reachable. " + r.error);
                    }
                });
            }
        });
    }

    private void showDashboard() {
        currentScreen = "dashboard";
        clearContent();
        setMessage("");
        heading("Dashboard");
        pollText = card("Loading dashboard...");
        network("GET", "/api/dashboard", null, true, new Callback() {
            @Override
            public void onResult(ApiResult r) {
                if (r.status != 200) {
                    pollText.setText("Dashboard unavailable. " + r.body + " " + r.error);
                    return;
                }
                try {
                    JSONObject j = new JSONObject(r.body);
                    pollText.setText("Today revenue  Rs. " + j.optDouble("today_revenue") + "\n" +
                            "Month revenue  Rs. " + j.optDouble("month_revenue") + "\n" +
                            "Lifetime revenue  Rs. " + j.optDouble("lifetime_revenue") + "\n" +
                            "Active students  " + j.optInt("active_students") + "\n" +
                            "Outstanding fees  Rs. " + j.optDouble("outstanding_fees") + "\n" +
                            "Pending sync  " + j.optInt("pending_sync"));
                } catch (Exception e) {
                    pollText.setText("Could not read dashboard data.");
                }
            }
        });
        button("Refresh dashboard", new View.OnClickListener() {
            @Override public void onClick(View v) { showDashboard(); }
        });
        button("View students", new View.OnClickListener() {
            @Override public void onClick(View v) { showStudents(); }
        });
        button("View payments", new View.OnClickListener() {
            @Override public void onClick(View v) { showPaymentForm(); }
        });
        button("Change password", new View.OnClickListener() {
            @Override public void onClick(View v) { showChangePassword(); }
        });
        startPolling();
    }

    private void startPolling() {
        if (polling) return;
        polling = true;
        Runnable task = new Runnable() {
            @Override
            public void run() {
                if (!polling || !"dashboard".equals(currentScreen)) return;
                network("GET", "/api/events", null, true, new Callback() {
                    @Override
                    public void onResult(ApiResult r) {
                        if (r.status == 200 && pollText != null) {
                            try {
                                JSONObject j = new JSONObject(r.body);
                                pollText.setText(pollText.getText() + "\nUpdated " + j.optString("payments"));
                            } catch (Exception ignored) {}
                        }
                    }
                });
                handler.postDelayed(this, 10000);
            }
        };
        handler.postDelayed(task, 10000);
    }

    private void stopPolling() {
        polling = false;
        handler.removeCallbacksAndMessages(null);
    }

    private void showStudents() {
        currentScreen = "students";
        clearContent();
        heading("Students");
        final EditText search = field("Search name, admission number or phone", "", false);
        final ListView list = new ListView(this);
        content.addView(list, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        final TextView status = card("Loading students...");
        network("GET", "/api/students?limit=200", null, true, new Callback() {
            @Override
            public void onResult(ApiResult r) {
                if (r.status != 200) {
                    status.setText("Students unavailable. " + r.body);
                    return;
                }
                try {
                    JSONArray arr = new JSONObject(r.body).optJSONArray("students");
                    ArrayList<String> names = new ArrayList<String>();
                    final ArrayList<Integer> ids = new ArrayList<Integer>();
                    for (int i = 0; i < arr.length(); i++) {
                        JSONObject s = arr.getJSONObject(i);
                        names.add(s.optString("name") + "  •  " + s.optString("admission_no") + "  •  " + s.optString("status"));
                        ids.add(s.optInt("id"));
                    }
                    status.setText(names.size() + " students found. Tap a student for details.");
                    ArrayAdapter<String> adapter = new ArrayAdapter<String>(
                            MainActivity.this, android.R.layout.simple_list_item_1, names);
                    list.setAdapter(adapter);
                    list.setOnItemClickListener(new android.widget.AdapterView.OnItemClickListener() {
                        @Override
                        public void onItemClick(android.widget.AdapterView<?> parent, View view, int position, long id) {
                            showStudentDetail(ids.get(position));
                        }
                    });
                } catch (Exception e) {
                    status.setText("Could not read students.");
                }
            }
        });
        button("Search", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String q = search.getText().toString().trim();
                network("GET", "/api/students?limit=200&q=" + Uri.encode(q), null, true, new Callback() {
                    @Override
                    public void onResult(ApiResult r) {
                        setMessage(r.status == 200 ? "Search updated." : "Search failed.");
                    }
                });
            }
        });
    }

    private void showStudentDetail(final int studentId) {
        currentScreen = "student_detail";
        clearContent();
        heading("Student detail");
        final TextView details = card("Loading student...");
        network("GET", "/api/students/" + studentId, null, true, new Callback() {
            @Override
            public void onResult(ApiResult r) {
                if (r.status != 200) {
                    details.setText("Student unavailable.");
                    return;
                }
                try {
                    JSONObject s = new JSONObject(r.body);
                    details.setText("Name: " + s.optString("name") + "\n" +
                            "Admission: " + s.optString("admission_no") + "\n" +
                            "Phone: " + s.optString("phone") + "\n" +
                            "Category: " + s.optString("license_category") + "\n" +
                            "Package: " + s.optString("package_name") + "\n" +
                            "Status: " + s.optString("status"));
                } catch (Exception ignored) {}
            }
        });
        button("Record payment", new View.OnClickListener() {
            @Override public void onClick(View v) { showPaymentForm(studentId, null); }
        });
        button("Back to students", new View.OnClickListener() {
            @Override public void onClick(View v) { showStudents(); }
        });
    }

    private void showNewStudent() {
        currentScreen = "new";
        clearContent();
        heading("Admission");
        label("Full name");
        final EditText name = field("Student name", "", false);
        label("Admission number (leave blank to auto-generate)");
        final EditText admission = field("ADM-...", "", false);
        label("Phone");
        final EditText phone = field("Phone", "", false);
        label("Father name");
        final EditText father = field("Father name", "", false);
        label("License category");
        final EditText category = field("Category", "", false);
        label("Address");
        final EditText address = field("Address", "", false);
        button("Save student", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                JSONObject body = new JSONObject();
                try {
                    if (admission.getText().toString().trim().isEmpty()) {
                        body.put("admission_no", "MOB-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase());
                    } else {
                        body.put("admission_no", admission.getText().toString().trim());
                    }
                    body.put("name", name.getText().toString().trim());
                    body.put("phone", phone.getText().toString().trim());
                    body.put("father_name", father.getText().toString().trim());
                    body.put("license_category", category.getText().toString().trim());
                    body.put("address", address.getText().toString().trim());
                } catch (Exception ignored) {}
                submitOrQueue("create_student", "/api/students", body, "POST", new Callback() {
                    @Override
                    public void onResult(ApiResult r) {
                        if (r.status == 201) {
                            setMessage("Student saved.");
                            showStudents();
                        } else if (r.status == 0) {
                            setMessage("Offline. Student queued for sync.");
                        } else {
                            setMessage("Save failed: " + r.body);
                        }
                    }
                });
            }
        });
    }

    private void showPaymentForm() { showPaymentForm(0, null); }

    private void showPaymentForm(int studentId, Integer enrollmentId) {
        currentScreen = "payments";
        clearContent();
        heading("Record payment");
        label("Student ID");
        final EditText sid = field("Student ID", studentId == 0 ? "" : String.valueOf(studentId), false);
        label("Find student by name, admission number, or phone");
        final EditText find = field("Search student", "", false);
        final TextView found = card("Search results will appear here with admission number and phone.");
        button("Find student", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String q = find.getText().toString().trim();
                network("GET", "/api/students?limit=50&q=" + Uri.encode(q), null, true, new Callback() {
                    @Override
                    public void onResult(ApiResult r) {
                        if (r.status != 200) {
                            found.setText("Search failed: " + r.body);
                            return;
                        }
                        try {
                            JSONArray arr = new JSONObject(r.body).optJSONArray("students");
                            if (arr == null || arr.length() == 0) {
                                found.setText("No matching student.");
                                return;
                            }
                            final ArrayList<Integer> ids = new ArrayList<Integer>();
                            StringBuilder sb = new StringBuilder();
                            for (int i = 0; i < arr.length(); i++) {
                                JSONObject s = arr.getJSONObject(i);
                                int id = s.optInt("id");
                                ids.add(id);
                                sb.append(id).append(". ").append(s.optString("name"))
                                        .append(" | ").append(s.optString("admission_no"))
                                        .append(" | ").append(s.optString("phone"))
                                        .append(" | tap to use\n");
                            }
                            found.setText(sb.toString());
                            found.setOnClickListener(new View.OnClickListener() {
                                @Override
                                public void onClick(View v) {
                                    sid.setText(String.valueOf(ids.get(0)));
                                    setMessage("Student selected.");
                                }
                            });
                            if (arr.length() == 1) {
                                sid.setText(String.valueOf(arr.getJSONObject(0).optInt("id")));
                            }
                        } catch (Exception ignored) {
                            found.setText("Could not read search results.");
                        }
                    }
                });
            }
        });
        label("Amount in rupees");
        final EditText amount = field("Amount", "", false);
        label("Payment method");
        final Spinner method = new Spinner(this);
        method.setAdapter(new ArrayAdapter<String>(this,
                android.R.layout.simple_spinner_dropdown_item,
                new String[]{"Cash", "Bank Transfer", "Digital Payment", "Cheque", "Other"}));
        content.addView(method);
        label("Enrollment ID (optional)");
        final EditText eid = field("Enrollment ID", enrollmentId == null ? "" : String.valueOf(enrollmentId), false);
        final TextView result = card("Enter the payment details. Online payments post immediately. Offline payments are queued once.");
        button("Post payment", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                JSONObject body = new JSONObject();
                String idem = "mobile:" + UUID.randomUUID().toString();
                try {
                    body.put("student_id", Long.parseLong(sid.getText().toString().trim()));
                    body.put("amount", Double.parseDouble(amount.getText().toString().trim()));
                    body.put("method", String.valueOf(method.getSelectedItem()));
                    String e = eid.getText().toString().trim();
                    if (!e.isEmpty()) body.put("enrollment_id", Long.parseLong(e));
                    body.put("idempotency_key", idem);
                } catch (Exception ex) {
                    setMessage("Student ID and amount must be numbers.");
                    return;
                }
                submitOrQueue("create_payment", "/api/payments", body, "POST", new Callback() {
                    @Override
                    public void onResult(ApiResult r) {
                        if (r.status == 201) {
                            try {
                                JSONObject p = new JSONObject(r.body);
                                JSONObject receipt = p.optJSONObject("receipt");
                                String token = receipt == null ? "" : receipt.optString("token", "");
                                result.setText("Paid Rs. " + p.optDouble("amount") + "\nReceipt: " +
                                        p.optString("receipt_no") + "\nBalance after: Rs. " + p.optDouble("balance_after"));
                                if (!token.isEmpty()) showReceiptActions(token);
                            } catch (Exception ignored) {
                                result.setText("Payment posted.");
                            }
                        } else if (r.status == 0) {
                            result.setText("Offline. Payment queued with idempotency key " + idem + ".");
                        } else {
                            result.setText("Payment failed: " + r.body);
                        }
                    }
                });
            }
        });
        button("Process pending sync", new View.OnClickListener() {
            @Override public void onClick(View v) { processQueue(); }
        });
    }

    private void showReceiptActions(String token) {
        final EditText t = field("Receipt token", token, false);
        button("Open receipt page", new View.OnClickListener() {
            @Override public void onClick(View v) {
                String tk = t.getText().toString().trim();
                Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(serverUrl() + "/receipts/" + tk));
                startActivity(intent);
            }
        });
        button("Download receipt image", new View.OnClickListener() {
            @Override public void onClick(View v) {
                downloadReceipt(serverUrl() + "/receipts/" + t.getText().toString().trim() + "/image.png",
                        "namaste-buddha-receipt.png");
            }
        });
        button("Download receipt PDF", new View.OnClickListener() {
            @Override public void onClick(View v) {
                downloadReceipt(serverUrl() + "/receipts/" + t.getText().toString().trim() + "/download.pdf",
                        "namaste-buddha-receipt.pdf");
            }
        });
    }

    private void showReceiptScreen() {
        currentScreen = "receipt";
        clearContent();
        heading("Receipts and QR");
        label("Scan the QR code on a desktop receipt, or paste its token. The desktop server must be reachable from this phone.");
        final EditText token = field("Receipt token", "", false);
        showReceiptActions(token.getText().toString());
    }

    private void showMoreScreen() {
        currentScreen = "more";
        clearContent();
        heading("More modules");
        String[] titles = {"Courses", "Enrollments", "Billing", "Expenses", "Attendance", "Scheduling",
                "License tests", "Certificates", "Instructors", "Vehicles", "Inventory", "Employees", "Notifications"};
        String[] tables = {"courses", "enrollments", "billing", "expenses", "attendance", "scheduling",
                "license_tests", "certificates", "instructors", "vehicles", "inventory", "employees", "notifications"};
        for (int i = 0; i < titles.length; i++) {
            final String title = titles[i];
            final String table = tables[i];
            button(title, new View.OnClickListener() {
                @Override public void onClick(View v) { showGenericRecords(table, title); }
            });
        }
    }

    private void showGenericRecords(final String table, final String title) {
        currentScreen = "records";
        clearContent();
        heading(title);
        if ("courses".equals(table)) {
            network("GET", "/api/courses", null, true, new Callback() {
                @Override public void onResult(ApiResult r) {
                    try {
                        JSONArray arr = new JSONObject(r.body).optJSONArray("courses");
                        for (int i = 0; i < arr.length(); i++) {
                            JSONObject c = arr.getJSONObject(i);
                            card(c.optString("name") + " • " + c.optString("type") + " • Rs. " + c.optDouble("fee"));
                        }
                    } catch (Exception ignored) { card("No course data."); }
                }
            });
            return;
        }
        if ("enrollments".equals(table)) {
            network("GET", "/api/enrollments", null, true, new Callback() {
                @Override public void onResult(ApiResult r) {
                    try {
                        JSONArray arr = new JSONObject(r.body).optJSONArray("enrollments");
                        for (int i = 0; i < arr.length(); i++) {
                            JSONObject e = arr.getJSONObject(i);
                            card(e.optString("student_name") + " • " + e.optString("course_name") +
                                    " • Balance Rs. " + e.optDouble("balance"));
                        }
                    } catch (Exception ignored) { card("No enrollment data."); }
                }
            });
            return;
        }
        network("GET", "/api/records?table=" + Uri.encode(table) + "&limit=200", null, true, new Callback() {
            @Override public void onResult(ApiResult r) {
                if (r.status != 200) {
                    card("Records unavailable: " + r.body);
                    return;
                }
                try {
                    JSONArray arr = new JSONObject(r.body).optJSONArray("records");
                    for (int i = 0; i < arr.length() && i < 100; i++) {
                        JSONObject row = arr.getJSONObject(i);
                        StringBuilder sb = new StringBuilder();
                        JSONArray names = row.names();
                        for (int j = 0; j < names.length(); j++) {
                            String key = names.optString(j);
                            if (sb.length() > 0) sb.append(" • ");
                            sb.append(key).append(": ").append(row.optString(key));
                        }
                        card(sb.toString());
                    }
                    if (arr.length() == 0) card("No records.");
                } catch (Exception ignored) { card("Could not read records."); }
            }
        });
    }

    private void showSettings() {
        currentScreen = "settings";
        clearContent();
        heading("Settings");
        label("Server address");
        final EditText server = field("http://192.168.1.20:8787", serverUrl(), false);
        button("Save server address", new View.OnClickListener() {
            @Override public void onClick(View v) {
                prefs.edit().putString(KEY_SERVER, server.getText().toString().trim()).apply();
                setMessage("Saved. Restart the app or sign in again to use it.");
            }
        });
        final TextView themeText = card("Theme: " + (darkTheme() ? "Dark" : "Light"));
        button("Toggle dark / light theme", new View.OnClickListener() {
            @Override public void onClick(View v) {
                prefs.edit().putString(KEY_THEME, darkTheme() ? "light" : "dark").apply();
                applyTheme();
                themeText.setText("Theme: " + (darkTheme() ? "Dark" : "Light"));
            }
        });
        final TextView pending = card("Pending queued changes: " + pendingCount());
        button("Process pending sync", new View.OnClickListener() {
            @Override public void onClick(View v) {
                processQueue();
                pending.setText("Pending queued changes: " + pendingCount());
            }
        });
        button("Sign out", new View.OnClickListener() {
            @Override public void onClick(View v) {
                network("POST", "/api/auth/logout", null, true, new Callback() {
                    @Override public void onResult(ApiResult r) {
                        prefs.edit().remove(KEY_TOKEN).apply();
                        showLogin();
                    }
                });
            }
        });
    }

    private void showChangePassword() {
        currentScreen = "change_password";
        clearContent();
        heading("Change password");
        final EditText current = field("Current password", "", true);
        final EditText next = field("New password", "", true);
        final EditText confirm = field("Confirm new password", "", true);
        button("Update password", new View.OnClickListener() {
            @Override public void onClick(View v) {
                if (!next.getText().toString().equals(confirm.getText().toString())) {
                    setMessage("Passwords do not match.");
                    return;
                }
                JSONObject body = new JSONObject();
                try {
                    body.put("current_password", current.getText().toString());
                    body.put("new_password", next.getText().toString());
                    body.put("confirm_password", confirm.getText().toString());
                } catch (Exception ignored) {}
                network("POST", "/api/auth/change-password", body, true, new Callback() {
                    @Override public void onResult(ApiResult r) {
                        setMessage(r.status == 200 ? "Password updated." : "Password update failed: " + r.body);
                    }
                });
            }
        });
    }

    private void submitOrQueue(String type, String path, JSONObject body, String method, Callback done) {
        network(method, path, body, true, new Callback() {
            @Override
            public void onResult(ApiResult r) {
                if (r.status == 0 && ("POST".equals(method))) {
                    queueOperation(type, path, body);
                    setMessage("Offline. Operation queued.");
                }
                done.onResult(r);
            }
        });
    }

    private int pendingCount() {
        try {
            return new JSONArray(prefs.getString(KEY_QUEUE, "[]")).length();
        } catch (Exception e) {
            return 0;
        }
    }

    private void queueOperation(String type, String path, JSONObject body) {
        try {
            JSONArray queue = new JSONArray(prefs.getString(KEY_QUEUE, "[]"));
            JSONObject op = new JSONObject();
            op.put("type", type);
            op.put("path", path);
            op.put("body", body);
            queue.put(op);
            prefs.edit().putString(KEY_QUEUE, queue.toString()).apply();
        } catch (Exception e) {
            Toast.makeText(this, "Could not queue operation", Toast.LENGTH_SHORT).show();
        }
    }

    private void processQueue() {
        JSONArray queue;
        try {
            queue = new JSONArray(prefs.getString(KEY_QUEUE, "[]"));
        } catch (Exception e) {
            return;
        }
        if (queue.length() == 0) {
            setMessage("No pending changes.");
            return;
        }
        setMessage("Syncing " + queue.length() + " queued changes...");
        final JSONArray remaining = new JSONArray();
        processQueueStep(queue, 0, remaining);
    }

    private void processQueueStep(final JSONArray queue, final int index, final JSONArray remaining) {
        if (index >= queue.length()) {
            prefs.edit().putString(KEY_QUEUE, remaining.toString()).apply();
            setMessage("Queue processed. Remaining: " + remaining.length());
            return;
        }
        JSONObject op = queue.optJSONObject(index);
        if (op == null) {
            processQueueStep(queue, index + 1, remaining);
            return;
        }
        String path = op.optString("path");
        JSONObject body = op.optJSONObject("body");
        network("POST", path, body, true, new Callback() {
            @Override
            public void onResult(ApiResult r) {
                if (!(r.status == 200 || r.status == 201 || r.status == 409)) {
                    remaining.put(op);
                }
                processQueueStep(queue, index + 1, remaining);
            }
        });
    }

    private void downloadReceipt(String url, String filename) {
        try {
            DownloadManager manager = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
            DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
            request.setTitle(filename);
            request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            File file = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS), filename);
            if (file.exists()) file.delete();
            request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, filename);
            manager.enqueue(request);
            setMessage("Download started: " + filename);
        } catch (Exception e) {
            setMessage("Download failed: " + e.getMessage());
        }
    }
}

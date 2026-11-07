# QA Automation Snippets — Namaste Buddha

These snippets fit the current stack: pytest + FastAPI `TestClient`, Tkinter GUI smoke, Playwright for the receipt page, k6 for API load, OWASP ZAP for API security, and native Android Espresso/UiAutomator.

## 1. FastAPI login and payment idempotency

```python
# tests/test_api_security.py
import pytest
from fastapi.testclient import TestClient

from server import app

@pytest.fixture()
def client():
    return TestClient(app)

def test_dashboard_requires_token(client):
    response = client.get("/api/dashboard")
    assert response.status_code == 401

def test_login_and_duplicate_payment(client):
    login = client.post("/api/auth/login", json={
        "username": "qa-admin",
        "password": "QaPassword1234",
        "device_name": "pytest",
    })
    assert login.status_code == 200
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    first = client.post("/api/payments", headers=headers, json={
        "student_id": 1,
        "amount": 500,
        "method": "Cash",
        "idempotency_key": "pytest-payment-1",
    })
    second = client.post("/api/payments", headers=headers, json={
        "student_id": 1,
        "amount": 500,
        "method": "Cash",
        "idempotency_key": "pytest-payment-1",
    })
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
```

Before running, set `NAMASTE_BUDDHA_DATA_DIR` to a temporary synthetic data folder and import the app only after `database.init_db()`.

## 2. Receipt-page browser test

```python
# tests/receipt_page_test.py
from playwright.sync_api import expect, sync_playwright

TOKEN = "replace-with-generated-token"
BASE_URL = "http://127.0.0.1:8787"

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.goto(f"{BASE_URL}/receipts/{TOKEN}")
    expect(page.get_by_text("Official payment receipt")).to_be_visible()
    with page.expect_download() as download_info:
        page.get_by_text("Download PDF").click()
    download = download_info.value
    assert download.suggested_filename.endswith(".pdf")
    browser.close()
```

## 3. Tkinter GUI smoke harness

```python
# tests/gui_smoke.py
import tkinter as tk
import main as app_main

root = tk.Tk()
app = app_main.App(root)
for _ in range(30):
    root.update()

for name in [
    "show_dashboard", "show_students", "show_payments", "show_revenue",
    "show_expenses", "show_profit", "show_reports", "show_backup",
]:
    getattr(app, name)()
    root.update()
    assert app.current_module

root.destroy()
```

Use a temporary `NAMASTE_BUDDHA_DATA_DIR` and synthetic user. Do not run against production data.

## 4. k6 API load profile

```javascript
// tests/api-load.js
import http from "k6/http";
import { check, sleep } from "k6";

export const options = {
  stages: [
    { duration: "30s", target: 5 },
    { duration: "2m", target: 20 },
    { duration: "30s", target: 0 },
  ],
  thresholds: {
    http_req_failed: ["rate < 0.01"],
    http_req_duration: ["p(95) < 500"],
  },
};

const BASE = "http://127.0.0.1:8787";
const token = __ENV.NAMASTE_TOKEN;

export default function () {
  const res = http.get(`${BASE}/api/dashboard`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  check(res, {
    "status is 200": (r) => r.status === 200,
    "has revenue field": (r) => "today_revenue" in r.json(),
  });
  sleep(1);
}
```

Run against staging data, never directly against production.

## 5. OWASP ZAP baseline scan

```bash
zap-baseline.py \
  -t http://127.0.0.1:8787/health \
  -r namaste-zap-report.html \
  -I
```

Then manually test receipt tokens, SQL injection strings, missing auth, and expired tokens.

## 6. Android instrumented login test

```java
@Test
public void loginScreenShowsServerField() {
    ActivityScenario.launch(MainActivity.class);
    onView(withHint("http://192.168.1.20:8787")).check(matches(isDisplayed()));
    onView(withHint("Username")).check(matches(isDisplayed()));
    onView(withText("Connect and sign in")).check(matches(isDisplayed()));
}
```

Run on an authorized device or emulator:

```bash
adb install D:\NamasteBuddhaERP\android\NamasteBuddha.apk
adb shell am start -n com.namastebuddha.app/.MainActivity
```

## 7. Python static/security checks

```bash
python -m py_compile main.py database.py server.py
python -m bandit -r .
pip-audit
D:\taikun\devtools\android-sdk\build-tools\34.0.0\apksigner.bat verify --verbose NamasteBuddha.apk
```

const fs = require('fs');
const path = require('path');
const puppeteer = require(path.join(__dirname, '..', 'puppeteer_deploy', 'node_modules', 'puppeteer-core'));

const ROOT = path.resolve(__dirname, '..', '..');
const QA = path.join(ROOT, 'ops', 'qa_tmp');
const PROFILE = path.join(QA, 'chrome-profile-live');
const CACHE = path.join(QA, 'chrome-cache-live');
const CRASH = path.join(QA, 'chrome-crash-live');
const CHROME = 'C:\\Users\\hp\\AppData\\Local\\ms-playwright\\chromium-1223\\chrome-win64\\chrome.exe';
const TUNNEL = process.env.QA_TUNNEL || fs.readFileSync(path.join(ROOT, 'public_url.txt'), 'utf8').trim();
const DEAD = 'https://penalties-thanks-offset-examining.trycloudflare.com';
const user = JSON.parse(fs.readFileSync(path.join(QA, 'qa_live_user.json'), 'utf8'));

function log(...args) { console.log(new Date().toISOString(), ...args); }

(async () => {
  for (const dir of [PROFILE, CACHE, CRASH]) fs.rmSync(dir, { recursive: true, force: true });
  for (const dir of [PROFILE, CACHE, CRASH]) fs.mkdirSync(dir, { recursive: true });
  const browser = await puppeteer.launch({
    executablePath: CHROME,
    headless: true,
    userDataDir: PROFILE,
    env: { ...process.env, TMP: path.join(ROOT, '.tmp'), TEMP: path.join(ROOT, '.tmp') },
    args: [
      '--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu',
      '--no-first-run', '--no-default-browser-check', '--disable-sync',
      '--disable-background-networking', '--disable-features=Translate,OptimizationHints',
      '--disk-cache-dir=' + CACHE, '--crash-dumps-dir=' + CRASH,
    ],
  });
  const page = await browser.newPage();
  page.setDefaultTimeout(90000);
  const errors = [];
  page.on('pageerror', err => { errors.push('PAGEERROR ' + err.message); log('PAGEERROR', err.message); });
  page.on('console', msg => { if (msg.type() === 'error') { errors.push('CONSOLE ' + msg.text()); log('CONSOLE', msg.text()); } });
  page.on('requestfailed', req => log('REQFAIL', req.url(), req.failure() && req.failure().errorText));

  try {
    log('NAV', TUNNEL + '/mobile');
    await page.goto(TUNNEL + '/mobile', { waitUntil: 'networkidle2', timeout: 90000 });
    await page.evaluate(dead => {
      localStorage.setItem('nb_server', dead);
      localStorage.removeItem('nb_token');
      localStorage.removeItem('nb_user');
      localStorage.removeItem('nb_offline_session');
    }, DEAD);
    log('RELOAD_WITH_STALE_SERVER');
    await page.reload({ waitUntil: 'networkidle2', timeout: 90000 });
    await page.waitForSelector('#login-username', { visible: true, timeout: 90000 });

    const fields = await page.$$eval('input', els => els.map(e => ({
      id: e.id, type: e.type, value: e.value,
      visible: !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length),
    })));
    log('INPUTS', JSON.stringify(fields));
    const visibleServer = fields.filter(f => /server/i.test(f.id) && f.visible);
    if (visibleServer.length) throw new Error('Visible server input(s): ' + JSON.stringify(visibleServer));

    const bodyText = await page.evaluate(() => document.body.innerText);
    if (/server address|server url|set server|connect to server/i.test(bodyText)) {
      throw new Error('Server setup text is visible on the login screen');
    }

    await page.click('#login-username');
    await page.type('#login-username', user.username, { delay: 15 });
    await page.click('#login-password');
    await page.type('#login-password', user.password, { delay: 15 });
    log('SUBMIT');
    await page.click('#login-btn');
    await page.waitForFunction(() => document.body.classList.contains('logged-in'), { timeout: 90000 });
    await page.waitForFunction(() => {
      const el = document.querySelector('#view-dashboard, [data-view="dashboard"], #dashboard');
      return !!el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length);
    }, { timeout: 90000 }).catch(() => {});
    const state = await page.evaluate(() => ({
      server: localStorage.getItem('nb_server'),
      hasToken: !!localStorage.getItem('nb_token'),
      user: JSON.parse(localStorage.getItem('nb_user') || 'null'),
      offlineSaved: !!localStorage.getItem('nb_offline_session'),
      route: location.hash,
      title: document.title,
      body: document.body.innerText.slice(0, 800),
    }));
    log('STATE', JSON.stringify({ ...state, body: undefined }));
    if (!state.hasToken) throw new Error('No token after login');
    if (!state.server || state.server === DEAD) throw new Error('Server did not recover from stale URL: ' + state.server);
    if (!state.offlineSaved) throw new Error('Offline session was not saved');
    const api = await page.evaluate(async () => {
      const token = localStorage.getItem('nb_token');
      const server = localStorage.getItem('nb_server');
      const r = await fetch(server + '/api/dashboard', { headers: { Authorization: 'Bearer ' + token }, cache: 'no-store' });
      return { status: r.status, body: (await r.text()).slice(0, 300) };
    });
    log('API', JSON.stringify(api));
    if (api.status !== 200) throw new Error('Dashboard API failed: ' + JSON.stringify(api));
    const unlock = await page.evaluate(async (u, p) => {
      const rec = await nbOfflineSessionUnlock(u, p);
      return {
        ok: !!rec,
        matches: !!(rec && rec.token === localStorage.getItem('nb_token')),
        user: !!(rec && rec.user && rec.user.username === u),
      };
    }, user.username, user.password);
    log('OFFLINE_UNLOCK', JSON.stringify(unlock));
    if (!unlock.ok || !unlock.matches || !unlock.user) throw new Error('Offline session unlock failed');
    await page.screenshot({ path: path.join(QA, 'qa_browser_login_success.png'), fullPage: true });
    log('BROWSER_LOGIN_OK');
    console.log('RESULT ' + JSON.stringify({
      inputs: fields.length, visibleServer: visibleServer.length, server: state.server,
      user: state.user && state.user.username, offlineSaved: state.offlineSaved, api: api.status,
      errors: errors.length,
    }));
  } finally {
    await browser.close();
  }
})().catch(err => { console.error('BROWSER_LOGIN_FAIL', err.stack || err); process.exit(1); });

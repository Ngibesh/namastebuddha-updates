const puppeteer = require('puppeteer-core');

(async () => {
  const browser = await puppeteer.connect({
    browserURL: 'http://127.0.0.1:9222',
    defaultViewport: null
  });
  const targets = browser.targets();
  console.log('TARGETS=' + JSON.stringify(targets.map(t => t.type() + '|' + t.url())));
  let page = null;
  for (const t of targets) {
    if (t.type() === 'page') {
      try { page = await t.page(); } catch (e) { console.log('TARGET_PAGE_ERR=' + e.message); }
      if (page) break;
    }
  }
  if (!page) {
    console.log('NO_PAGE_TARGET');
    browser.disconnect();
    process.exit(2);
  }
  await page.bringToFront();
  await page.goto('https://dash.cloudflare.com/?to=/:account/pages/view/namaste-buddha-updates/deployments/new', { waitUntil: 'domcontentloaded', timeout: 90000 });
  await new Promise(r => setTimeout(r, 8000));
  const info = await page.evaluate(() => ({
    url: location.href,
    title: document.title,
    body: (document.body.innerText || '').slice(0, 7000),
    buttons: [...document.querySelectorAll('button')]
      .map(b => (b.innerText || b.getAttribute('aria-label') || '').trim())
      .filter(Boolean).slice(0, 120),
    inputs: [...document.querySelectorAll('input')]
      .map(i => ({ type: i.type, accept: i.accept, multiple: i.multiple,
                   webkitdirectory: i.webkitdirectory, placeholder: i.placeholder }))
      .slice(0, 40),
    links: [...document.querySelectorAll('a')]
      .map(a => (a.innerText || '').trim() + ' | ' + (a.getAttribute('href') || ''))
      .filter(Boolean).slice(0, 80)
  }));
  console.log(JSON.stringify(info, null, 2));
  await page.screenshot({ path: 'D:/NamasteBuddhaERP/ops/published/cf_state_1.png' });
  browser.disconnect();
})().catch(e => { console.error('ERROR', e); process.exit(1); });

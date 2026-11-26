const puppeteer = require('puppeteer-core');

const URL = 'https://dash.cloudflare.com/?to=/:account/pages/view/namaste-buddha-updates/deployments/new';
const ZIP = 'D:/NamasteBuddhaERP/ops/published/pages_upload.zip';

(async () => {
  const browser = await puppeteer.connect({ browserURL: 'http://127.0.0.1:9222', defaultViewport: null });
  let page = null;
  for (const t of browser.targets()) {
    if (t.type() === 'page') { page = await t.page(); break; }
  }
  if (!page) throw new Error('no page target');
  await page.bringToFront();
  if (!page.url().includes('pages/view/namaste-buddha-updates/deployments/new')) {
    await page.goto(URL, { waitUntil: 'domcontentloaded', timeout: 90000 });
  }
  await new Promise(r => setTimeout(r, 10000));

  const radios = await page.evaluate(() => [...document.querySelectorAll('input[type=radio]')].map((r, i) => ({
    i, checked: r.checked,
    text: ((r.closest('label') || r.parentElement).innerText || '').trim().slice(0, 60)
  })));
  console.log('RADIOS=' + JSON.stringify(radios));

  const selected = await page.evaluate(() => {
    const r = [...document.querySelectorAll('input[type=radio]')].find(x =>
      (((x.closest('label') || x.parentElement).innerText || '')).includes('Production'));
    if (!r) return 'NOT_FOUND';
    if (!r.checked) r.click();
    return r.checked ? 'PRODUCTION_SELECTED' : 'SELECT_FAILED';
  });
  console.log('ENVIRONMENT=' + selected);
  if (selected !== 'PRODUCTION_SELECTED' && selected !== 'NOT_FOUND') throw new Error('environment selection failed');

  const zipInput = await page.$('input[type=file][accept=".zip"]');
  if (!zipInput) throw new Error('ZIP file input not found');
  await zipInput.uploadFile(ZIP);
  console.log('ZIP_UPLOADED=' + ZIP);
  await new Promise(r => setTimeout(r, 8000));

  const afterUpload = await page.evaluate(() => ({
    url: location.href,
    tail: (document.body.innerText || '').slice(-2200),
    buttons: [...document.querySelectorAll('button')].map(b => ({
      text: (b.innerText || '').trim(), disabled: b.disabled
    })).filter(x => x.text).slice(-15)
  }));
  console.log('AFTER_UPLOAD=' + JSON.stringify(afterUpload, null, 2));
  await page.screenshot({ path: 'D:/NamasteBuddhaERP/ops/published/cf_state_4.png' });

  const clicked = await page.evaluate(() => {
    const b = [...document.querySelectorAll('button')]
      .find(x => (x.innerText || '').trim() === 'Save and deploy');
    if (!b) return 'BUTTON_NOT_FOUND';
    if (b.disabled) return 'BUTTON_DISABLED';
    b.click();
    return 'CLICKED';
  });
  console.log('DEPLOY_BUTTON=' + clicked);
  await new Promise(r => setTimeout(r, 12000));

  const afterDeploy = await page.evaluate(() => ({
    url: location.href,
    tail: (document.body.innerText || '').slice(-3000)
  }));
  console.log('AFTER_DEPLOY=' + JSON.stringify(afterDeploy, null, 2));
  await page.screenshot({ path: 'D:/NamasteBuddhaERP/ops/published/cf_state_5.png' });
  browser.disconnect();
})().catch(e => { console.error('ERROR', e); process.exit(1); });

const puppeteer = require('puppeteer-core');

(async () => {
  const browser = await puppeteer.connect({ browserURL: 'http://127.0.0.1:9222', defaultViewport: null });
  let page = null;
  for (const t of browser.targets()) {
    if (t.type() === 'page') { page = await t.page(); break; }
  }
  if (!page) throw new Error('no page');
  await page.bringToFront();
  const info0 = await page.evaluate(() => ({
    url: location.href.slice(0, 120),
    body: (document.body.innerText || '').slice(0, 1200),
    inputs: [...document.querySelectorAll('input')].map(i => ({ type: i.type, name: i.name, value: i.value ? '<set>' : '' })).slice(0, 12)
  }));
  console.log('BEFORE=' + JSON.stringify(info0));
  const clicked = await page.evaluate(() => {
    const b = [...document.querySelectorAll('button')].find(x => (x.innerText || '').trim() === 'Next');
    if (!b) return false;
    b.click();
    return true;
  });
  console.log('NEXT_CLICKED=' + clicked);
  await new Promise(r => setTimeout(r, 7000));
  const info = await page.evaluate(() => ({
    url: location.href.slice(0, 160),
    body: (document.body.innerText || '').slice(0, 4000),
    inputs: [...document.querySelectorAll('input')].map(i => ({ type: i.type, name: i.name, placeholder: i.placeholder })).slice(0, 20)
  }));
  console.log('AFTER=' + JSON.stringify(info, null, 2));
  await page.screenshot({ path: 'D:/NamasteBuddhaERP/ops/published/cf_state_3.png' });
  browser.disconnect();
})().catch(e => { console.error('ERROR', e); process.exit(1); });

const puppeteer = require('puppeteer-core');

(async () => {
  const browser = await puppeteer.connect({ browserURL: 'http://127.0.0.1:9222', defaultViewport: null });
  let page = null;
  for (const t of browser.targets()) {
    if (t.type() === 'page') { page = await t.page(); break; }
  }
  if (!page) throw new Error('no page');
  await page.bringToFront();
  const clicked = await page.evaluate(() => {
    const b = [...document.querySelectorAll('button')]
      .find(x => (x.innerText || '').includes('namastebuddha11@gmail.com'));
    if (!b) return false;
    b.click();
    return true;
  });
  console.log('PROFILE_BUTTON_CLICKED=' + clicked);
  await new Promise(r => setTimeout(r, 7000));
  const info = await page.evaluate(() => ({
    url: location.href,
    body: (document.body.innerText || '').slice(0, 6000),
    buttons: [...document.querySelectorAll('button')].map(b => (b.innerText || '').trim()).filter(Boolean).slice(0, 60),
    inputs: [...document.querySelectorAll('input')].map(i => ({ type: i.type, name: i.name, placeholder: i.placeholder })).slice(0, 30)
  }));
  console.log(JSON.stringify(info, null, 2));
  await page.screenshot({ path: 'D:/NamasteBuddhaERP/ops/published/cf_state_2.png' });
  browser.disconnect();
})().catch(e => { console.error('ERROR', e); process.exit(1); });

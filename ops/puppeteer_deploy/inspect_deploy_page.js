const puppeteer = require('puppeteer-core');
(async () => {
  const browser = await puppeteer.connect({ browserURL: 'http://127.0.0.1:9222', defaultViewport: null });
  for (const t of browser.targets()) {
    if (t.type() !== 'page') continue;
    const p = await t.page();
    console.log('URL=' + p.url());
    console.log('TITLE=' + await p.title());
    console.log('BODY=' + (await p.evaluate(() => (document.body.innerText || '').slice(0, 2500))).replace(/\n+/g, ' | '));
    console.log('INPUTS=' + JSON.stringify(await p.evaluate(() => [...document.querySelectorAll('input')].map(i => ({type:i.type,accept:i.accept,name:i.name,placeholder:i.placeholder})))));
  }
  browser.disconnect();
})().catch(e => { console.error(e); process.exit(1); });

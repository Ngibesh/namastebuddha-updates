const puppeteer = require('puppeteer-core');
(async () => {
  const browser = await puppeteer.connect({ browserURL: 'http://127.0.0.1:9222', defaultViewport: null });
  const pages = await browser.pages();
  for (let i=0;i<pages.length;i++) {
    const p = pages[i];
    const url = p.url();
    const title = await p.title().catch(()=> '');
    console.log(JSON.stringify({i,url,title}));
  }
  browser.disconnect();
})().catch(e=>{ console.error(e.message); process.exit(1); });
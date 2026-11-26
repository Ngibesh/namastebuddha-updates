const puppeteer = require('puppeteer-core');
(async () => {
  const browser = await puppeteer.connect({ browserURL: 'http://127.0.0.1:9222', defaultViewport: null });
  const pages = await browser.pages();
  const page = pages.find(p => p.url().includes('namaste-buddha-updates')) || pages[0];
  await page.bringToFront();
  for (let i=0;i<60;i++) {
    const st = await page.evaluate(() => {
      const b = [...document.querySelectorAll('button')].find(x => (x.innerText||'').trim()==='Save and deploy');
      return b ? {found:true, disabled:b.disabled, text:b.innerText.trim()} : {found:false};
    });
    console.log('poll', i, JSON.stringify(st));
    if (st.found && !st.disabled) {
      await page.evaluate(() => {
        const b = [...document.querySelectorAll('button')].find(x => (x.innerText||'').trim()==='Save and deploy');
        b.click();
      });
      console.log('CLICKED');
      break;
    }
    await new Promise(r=>setTimeout(r,3000));
  }
  await new Promise(r=>setTimeout(r,20000));
  console.log('URL=' + page.url());
  console.log('TAIL=' + await page.evaluate(()=> (document.body.innerText||'').slice(-2000)));
  await page.screenshot({ path: 'D:/NamasteBuddhaERP/ops/published/cf_state_deploy.png' });
  browser.disconnect();
})().catch(e=>{ console.error(e.message); process.exit(1); });
const puppeteer = require('puppeteer-core');
(async () => {
  const browser = await puppeteer.connect({ browserURL: 'http://127.0.0.1:9222', defaultViewport: null });
  const pages = await browser.pages();
  const page = pages.find(p => p.url().includes('namaste-buddha-updates/deployments/new')) || pages[0];
  await page.bringToFront();
  await new Promise(r=>setTimeout(r,5000));
  const info = await page.evaluate(() => {
    const inputs = [...document.querySelectorAll('input')].map(i=>({type:i.type,accept:i.accept,name:i.name,id:i.id,visible:!!(i.offsetWidth||i.offsetHeight||i.getClientRects().length)}));
    const buttons = [...document.querySelectorAll('button')].map(b=>({text:(b.innerText||'').trim().slice(0,80),disabled:b.disabled,visible:!!(b.offsetWidth||b.offsetHeight||b.getClientRects().length)})).filter(b=>b.text);
    const radios = [...document.querySelectorAll('input[type=radio]')].map(r=>({checked:r.checked,text:((r.closest('label')||r.parentElement).innerText||'').trim().slice(0,60)}));
    const body = (document.body.innerText||'').slice(0,1200);
    return {url:location.href,inputs,buttons:buttons.slice(0,30),radios,body};
  });
  console.log(JSON.stringify(info,null,2));
  browser.disconnect();
})().catch(e=>{ console.error(e.message); process.exit(1); });
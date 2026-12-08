// 只观察普通闲鱼网页返回给当前账号的搜索或商品响应。
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require(path.resolve('playwright-runtime/amd64/playwright-driver/package'));
const root = 'https://www.goofish.com';
let stage='browser';
async function main() {
  const job = JSON.parse(fs.readFileSync(0, 'utf8'));
  const executable = process.env.SELECTION_CHROMIUM;
  const browser = await chromium.launch({executablePath:executable, headless:true});
  try {
    const context = await browser.newContext({locale:'zh-CN',timezoneId:'Asia/Shanghai'});
    const cookies = job.cookie.split(';').map(entry => {
      const i=entry.indexOf('=');
      return i>0 ? {name:entry.slice(0,i).trim(),value:entry.slice(i+1).trim(),domain:'.goofish.com',path:'/',secure:true}:null;
    }).filter(Boolean);
    stage='session';
    await context.addCookies(cookies);
    const page = await context.newPage();
    const search = job.mode==='search';
    const api = search?'mtop.taobao.idlemtopsearch.pc.search':'mtop.taobao.idle.pc.detail';
    const url = search ? root+'/search?q='+encodeURIComponent(job.query) : root+'/item?id='+encodeURIComponent(job.item);
    stage='page_response';
    const platformBlocked = /非法访问|请使用正常浏览器访问闲鱼|安全验证|验证码校验|异常访问/;
    // 识别平台主动展示的限制页后直接报告，不等待接口超时。
    const denied = page.getByText(platformBlocked).first().waitFor({state:'visible',timeout:34000}).then(()=>{
      stage='PLATFORM_ACCESS_DENIED';
      throw Error('platform access denied');
    });
    const [res] = await Promise.all([
      Promise.race([
      page.waitForResponse(response=>{
        const u=new URL(response.url());
        if(!['h5api.m.goofish.com','h5api.m.taobao.com'].includes(u.hostname)||u.pathname.toLowerCase()!=='/h5/'+api+'/1.0/') return false;
        const raw=new URLSearchParams(response.request().postData()||'').get('data')||u.searchParams.get('data');
        try{const d=JSON.parse(raw);return search?d.keyword===job.query&&Number(d.pageNumber)===1:String(d.itemId)===job.item}catch{return false}
      },{timeout:32000}), denied]),
      page.goto(url,{waitUntil:'domcontentloaded',timeout:32000})
    ]).catch(async err=>{
      const hint=await page.locator('body').innerText({timeout:1500}).catch(()=>'');
      if(/非法访问|请使用正常浏览器|安全验证|验证码|异常访问/.test(hint))stage='PLATFORM_ACCESS_DENIED';
      throw err;
    });
    stage='decode';
    const body=(await res.text()).trim();
    const callback=/^[\w.$]+\s*\(([\s\S]+)\)\s*;?$/.exec(body);
    const payload = JSON.parse(callback ? callback[1] : body);
    if(!Array.isArray(payload.ret)||!payload.ret.length||!payload.ret.every(v=>v.split('::')[0]==='SUCCESS')){
      const kind=String(payload.ret||'').split('::')[0];
      stage=/^[A-Z_0-9]{2,65}$/.test(kind)?kind:'platform_rejected';
      throw Error();
    }
    process.stdout.write(JSON.stringify({account:job.account,payload}));
  } finally { await browser.close(); }
}
main().catch(()=>{process.stdout.write(JSON.stringify({error:stage}));process.exitCode=1;});

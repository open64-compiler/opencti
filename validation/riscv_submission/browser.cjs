/* Read-only live inventory check. No submissions, probes or worker calls. */
const assert=require('node:assert/strict');
const {writeFileSync}=require('node:fs');
const {chromium}=require(process.env.CTI_PLAYWRIGHT_MODULE || '../../web/node_modules/playwright-core');
const [origin,output]=process.argv.slice(2);
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CTI_CHROME_PATH});
 try {
  const page=await browser.newPage({viewport:{width:1280,height:950}});
  const errors=[],posts=[];page.on('pageerror',e=>errors.push(e.message));
  page.on('request',r=>{if(r.method()==='POST')posts.push(r.url());});
  await page.goto(origin+'/launch');
  await page.getByLabel('Target machine',{exact:true}).selectOption('riscv-ssh');
  await page.locator('#worker-status').filter({hasText:'SSH worker not configured'}).waitFor();
  await page.locator('details').first().locator('summary').click();
  await page.locator('#search').fill('_Float16');
  const cases=page.locator('.launch-case');await cases.first().waitFor();
  assert.ok(await cases.count());
  for (const box of await cases.locator('input[type=checkbox]').all())assert.equal(await box.isDisabled(),true);
  assert.equal(await page.locator('#submit').isDisabled(),true);
  assert.match(await page.locator('#groups').innerText(),/SSH worker not configured/);
  const layout=await cases.first().evaluate(row=>{
   const name=row.querySelector('.launch-case-name').getBoundingClientRect();
   const status=row.querySelector('.launch-case-status').getBoundingClientRect();
   return {name_width:name.width,status_below_name:status.top>=name.bottom};
  });
  assert.ok(layout.name_width>350, 'filename must have a readable desktop column');
  assert.equal(layout.status_below_name,true);
  await cases.first().scrollIntoViewIfNeeded();
  await page.screenshot({path:output+'.png'});
  await page.setViewportSize({width:390,height:844});
  const mobile=await cases.first().evaluate(row=>({
   name_width:row.querySelector('.launch-case-name').getBoundingClientRect().width,
   overflow:document.documentElement.scrollWidth>innerWidth,
  }));
  assert.ok(mobile.name_width>230, 'filename must use the mobile row width');
  assert.equal(mobile.overflow,false);
  assert.deepEqual(errors,[]);assert.deepEqual(posts,[]);
  writeFileSync(output+'.json',JSON.stringify({visible_riscv_search:true,unconfigured_cases_disabled:true,submit_disabled:true,layout,mobile,javascript_errors:0,mutations:0,remote_calls:0},null,2)+'\n');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});

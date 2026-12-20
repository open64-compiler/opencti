// Only connect to the disposable controller in pause.py.
import {chromium} from "../../web/node_modules/playwright-core/index.mjs";
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";

const origin = "http://127.0.0.1:"+process.argv[2];
const browser = await chromium.launch({executablePath:process.env.DTM_TEST_BROWSER, headless:true});
try {
    const page = await browser.newPage();
    await page.route("**/*", route=>route.request().url().startsWith(origin+"/") ? route.continue() : route.abort());
    const errors = [];
    page.on("pageerror", error=>errors.push(error.message));
    await page.goto(origin+"/run-matrix");
    await page.getByRole("link",{name:"dTM pools"}).click();
    await page.getByLabel("Pool credential").fill(readFileSync(0,"utf8"));
    await page.getByRole("button",{name:"Connect"}).click();
    if (process.argv[4]==="shared") {
        await page.getByText("Shared host · engine",{exact:true}).waitFor();
        await page.getByText("Owner · Managed",{exact:true}).waitFor();
    }
    await page.getByLabel("Plan ID",{exact:true}).fill(process.argv[3]);
    await page.getByLabel("Run key",{exact:true}).fill("pause-browser");
    await page.getByRole("button",{name:"Queue plan"}).click();
    const job = page.locator("#job-pause-browser");
    await job.getByRole("button",{name:"Pause after case"}).click();
    await job.getByText(/Paused · 1\/2 cases complete/).waitFor();
    await page.getByText("1 paused",{exact:true}).waitFor();
    await page.setViewportSize({width:390,height:820});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    await job.getByRole("button",{name:"Resume unit"}).click();
    await job.getByRole("heading",{name:/completed/}).waitFor();
    await job.getByText(/SuccessExec, SuccessExec/).waitFor();
    assert.deepEqual(errors,[]);
    console.log("PASS browser pause, inactive count, mobile layout, resume and both verdicts");
} finally {
    await browser.close();
}

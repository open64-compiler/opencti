// Use a new temporary browser profile and only the fixture credential on stdin.
import {chromium} from "../../web/node_modules/playwright-core/index.mjs";
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";

const origin = "http://127.0.0.1:"+process.argv[2];
const browser = await chromium.launch({executablePath:process.env.DTM_TEST_BROWSER, headless:true});
try {
    const page = await browser.newPage();
    await page.route("**/*", route=>route.request().url().startsWith(origin+"/") ? route.continue() : route.abort());
    const errors = [];
    page.on("pageerror", e=>errors.push(e.message));
    await page.goto(origin+"/run-matrix");
    await page.getByRole("link",{name:"dTM pools"}).click();
    await page.getByLabel("Pool credential").fill(readFileSync(0,"utf8"));
    await page.getByRole("button",{name:"Connect"}).click();
    await page.locator("select, [role=alert]").first().waitFor({timeout:8000});
    if (await page.getByRole("alert").count()) throw new Error(await page.getByRole("alert").innerText());
    for (const id of process.argv.slice(3)) {
        assert.equal(await page.getByTitle(id).innerText(), id.slice(0,12));
    }
    await page.getByRole("combobox",{name:"Action"}).selectOption("Create pool");
    await page.getByLabel("New pool").fill("Lab");
    await page.getByLabel("Reason").fill("isolated browser fixture");
    await page.getByRole("button",{name:"Apply change"}).click();
    await page.getByText(/Lab \(0\)/).waitFor();
    await page.setViewportSize({width:390,height:820});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    await page.getByRole("button",{name:"Sign out"}).click();
    assert.equal(await page.getByLabel("Pool credential").inputValue(),"");
    assert.deepEqual(errors,[]);
    console.log("Browser sign-in, inventory read, pool creation, mobile layout and sign-out passed");
} finally {
    await browser.close();
}

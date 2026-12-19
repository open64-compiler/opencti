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
    await page.getByRole("heading",{name:"Physical hardware and execution profiles"}).waitFor();
    assert(await page.locator(".hardware-host").count()>0);
    for (const id of process.argv.slice(3)) {
        assert.equal(await page.getByTitle(id).innerText(), id.slice(0,12));
    }
    await page.getByRole("combobox",{name:"Action"}).selectOption("Create pool");
    await page.getByLabel("New pool").fill("Lab");
    await page.getByLabel("Reason",{exact:true}).fill("isolated browser fixture");
    await page.getByRole("button",{name:"Apply change"}).click();
    await page.getByText(/Lab \(0\)/).waitFor();
    await page.getByText(/CPU idle/).first().waitFor();
    const policy = page.locator("details").filter({has:page.locator("summary",{hasText:"second ·"})});
    await policy.locator("summary").click();
    await policy.getByLabel("Maximum priority").fill("11");
    await policy.getByLabel("Policy reason").fill("isolated policy check");
    await policy.getByRole("button",{name:"Save policy"}).click();
    await page.getByText(/isolated policy check/).waitFor({state:"attached"});
    if (process.env.DTM_TEST_P2) {
        await page.getByText("Managed host · a", {exact:true}).first().waitFor();
        const loss = page.getByLabel("On confirmed worker loss");
        assert.equal(await loss.inputValue(), "manual");
        await loss.selectOption("retry");
        assert.equal(await loss.inputValue(), "retry");
        const recovery = page.getByLabel("On controller restart");
        assert.equal(await recovery.inputValue(), "manual");
        await recovery.selectOption("resume");
        assert.equal(await recovery.inputValue(), "resume");
        await page.getByLabel("Reservation priority").fill("1");
        await page.getByLabel("Reservation reason").fill("Browser reservation");
        await page.getByRole("button",{name:"Reserve host"}).click();
        const row = page.getByRole("row").filter({hasText:"Browser reservation"});
        await row.getByText("active",{exact:true}).waitFor();
        await row.getByText("Priority 1",{exact:true}).waitFor();
        await row.getByRole("button",{name:"Release"}).click();
        await row.getByText("released",{exact:true}).waitFor();
        await page.getByText("Scheduler handover",{exact:true}).click();
        await page.getByLabel("Handover reason").fill("Browser replacement");
        await page.getByRole("button",{name:"Replace scheduler"}).click();
        await page.getByText(/Replaced Java scheduler/).waitFor();
    }
    if (process.env.DTM_TEST_SCALE) {
        const action=page.getByRole("combobox",{name:"Action"});
        await action.selectOption("Grant slots");
        const budget=Number(process.env.DTM_TEST_BUDGET);
        assert.equal(await page.getByLabel(/Worker slots/).inputValue(),String(budget-1));
        await action.selectOption("Change grant");
        for (const host of ["a","b"]) {
            await page.locator("select[name=machine]").selectOption(host);
            const slots=page.getByLabel(/Worker slots/);
            assert.equal(await slots.getAttribute("max"),String(budget-(host==="a"?1:3)));
            await slots.fill("3");
            await page.getByLabel("Reason",{exact:true}).fill("Scale worker count on "+host);
            await page.getByRole("button",{name:"Apply change"}).click();
            await page.getByText("Scale worker count on "+host,{exact:false}).waitFor({state:"attached"});
        }
    }
    await page.setViewportSize({width:390,height:820});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    await page.getByRole("button",{name:"Sign out"}).click();
    assert.equal(await page.getByLabel("Pool credential").inputValue(),"");
    assert.deepEqual(errors,[]);
    console.log("Browser sign-in, inventory read, load samples, pool and policy edits, mobile layout and sign-out passed");
} finally {
    await browser.close();
}

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin, state, checkout] = process.argv.slice(2);

async function check() {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/run-matrix");
        await page.getByRole("link", {name: "Add tests", exact: true}).click();
        const help = page.getByRole("link", {name: "Browse test options"});
        const [options] = await Promise.all([page.waitForEvent("popup"), help.click()]);
        await options.getByRole("searchbox").fill("RUN_TESTS_PAD_OUTPUT");
        await options.locator("tr:visible").getByText("RUN_TESTS_PAD_OUTPUT", {exact: true}).first().waitFor();
        await options.close();
        await page.getByText("Open an enrollment draft", {exact: true}).click();
        await page.getByLabel("Draft name").fill("hello");
        await page.getByRole("button", {name: "Review draft"}).click();
        await page.getByRole("heading", {name: "Regression/Hello"}).waitFor();
        await page.getByText("+CHILDREN=Existing Hello", {exact: false}).waitFor();
        assert.equal(await page.locator(".adoption-change").count(), 4);
        assert.deepEqual(fs.readdirSync(path.join(state, "staging")), []);
        const plan = new URL(page.url()).hash.slice(1);
        assert.match(plan, /^[a-f0-9]{64}$/);
        const saved = origin + "/v1/adoption-plans/" + plan + "/review";
        assert.equal((await page.request.post(saved)).status(), 401);
        assert.equal((await page.request.get(saved)).status(), 405);
        const catalog = origin + "/v1/adoption-plans/" + plan + "/catalog";
        assert.equal((await page.request.post(catalog)).status(), 401);
        assert.equal((await page.request.get(catalog)).status(), 405);
        assert.equal(await page.getByRole("button", {name: "Check catalog"}).count(), 0);
        await page.reload();
        await page.getByText("Ready for review", {exact: true}).waitFor();

        const settings = path.join(checkout, "cti_groups/Regression/tmconfig");
        const base = fs.readFileSync(settings);
        try {
            fs.appendFileSync(settings, "# Change made after review\n");
            await page.getByRole("button", {name: "Stage reviewed changes"}).click();
            await page.getByRole("alert").getByText("Active checkout changed", {exact: false}).waitFor();
            assert.deepEqual(fs.readdirSync(path.join(state, "staging")), []);
        } finally {
            fs.writeFileSync(settings, base);
        }
        await page.getByRole("button", {name: "Stage reviewed changes"}).click();
        await page.getByText("Ready to use", {exact: true}).waitFor();
        const ready = path.join(state, "ready", plan + ".json");
        assert.equal(JSON.parse(fs.readFileSync(ready, "utf8")).id, plan);
        await page.getByRole("button", {name: "Check catalog"}).click();
        await page.getByText("No matching plan", {exact: false}).waitFor();
        await page.getByText("Submission is disabled", {exact: false}).waitFor();
        await page.reload();
        await page.getByText("Ready to use", {exact: true}).waitFor();

        await page.getByRole("button", {name: "Withdraw generation"}).click();
        assert.equal(fs.existsSync(ready), true);
        await page.getByRole("button", {name: "Keep review"}).click();
        assert.equal(fs.existsSync(ready), true);
        await page.getByRole("button", {name: "Withdraw generation"}).click();
        await page.getByRole("button", {name: "Confirm withdrawal"}).click();
        await page.getByText("Withdrawn", {exact: true}).waitFor();
        assert.equal(await page.getByRole("button", {name: "Check catalog"}).count(), 0);
        await page.reload();
        await page.getByText("Withdrawn", {exact: true}).waitFor();
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({plan, four_diff_roles: true, preview_did_not_stage: true,
            searchable_options: true, catalog_requires_intent: true, staging_alone_does_not_register: true,
            private_review_requires_intent: true, reviewed_id_survived_reload: true, applied_ready_generation: true,
            stale_before_image_blocked_staging: true, withdrawal_confirmed_and_survived_reload: true}));
    } finally {
        await browser.close();
    }
}

check().catch(error => {
    console.error(error);
    process.exitCode = 1;
});

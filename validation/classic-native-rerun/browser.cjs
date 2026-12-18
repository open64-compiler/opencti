const assert = require("node:assert/strict");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin, matching, different, attempt, master, bundle] = process.argv.slice(2);
const details = identifier => origin + "/classic-failure-details?schedule=demo&case=" + identifier;

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        const errors = [];
        let starts = 0;
        page.on("pageerror", error => errors.push(error.message));
        page.on("request", request => {
            if (request.method() === "POST" && request.url().endsWith("/native-rerun") && request.postDataJSON().action === "submit") {
                starts++;
            }
        });
        await page.goto(details(different));
        await page.getByText("Rerun unavailable.", {exact: false}).waitFor();
        assert.equal(await page.getByRole("link", {name: "Review linked native rerun"}).count(), 0);
        assert.equal(await page.getByRole("link", {name: "Download private replay bundle"}).count(), 0);
        await page.goto(details(matching));
        await page.getByText("The original log slot has changed or is unavailable.", {exact: false}).waitFor();
        const terminal = await page.getByRole("link", {name: "Open in Terminal"}).getAttribute("href");
        const download = page.waitForEvent("download");
        await page.getByRole("link", {name: "Download private replay bundle"}).click();
        await (await download).saveAs(bundle);
        await page.getByRole("link", {name: "Review linked native rerun"}).click();
        await page.waitForURL(url => url.hash === "#attempt-" + attempt);
        const form = page.locator("#native-rerun-form");
        await form.waitFor();
        const queue = form.getByRole("button", {name: "Queue rerun"});
        assert(await queue.isDisabled());
        assert.equal(starts, 0);
        await form.getByRole("button", {name: "Preview rerun"}).click();
        const preview = page.locator("#native-rerun-preview");
        await preview.waitFor();
        assert.match(await preview.textContent(), new RegExp("Master " + master));
        assert.equal(starts, 0);
        await queue.click();
        await page.getByRole("link", {name: "View submission"}).click();
        await page.locator(".matrix-activity").getByText("0 / 1 passed", {exact: true}).waitFor({timeout: 90000});
        assert.equal(starts, 1);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({terminal, different_classic_master_blocked: true, reopened_after_classic_workspace_removal: true,
            review_required_before_queue: true, preview_shows_pinned_master: true, repeated_comparison_failed: true}));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});

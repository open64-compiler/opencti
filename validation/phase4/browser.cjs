/* Inspect a native numerical mismatch through the normal dashboard and download its session. */
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [url, run, attempt, output] = process.argv.slice(2);
(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({acceptDownloads: true, viewport: {width: 1440, height: 1000}});
        const writes = [], errors = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("request", request => {
            if (request.method() === "POST") writes.push(request.url());
        });
        await page.goto(url + "/?run=" + run + "#attempt-" + attempt);
        await page.locator("#detail-heading").filter({hasText: "DSL/Open64/numerical-mismatch"}).waitFor();
        await page.locator("#detail-fields").getByText("DiffPgmOut", {exact: true}).waitFor();
        await page.locator("#detail-fields").getByText("linux/amd64", {exact: true}).waitFor();
        await page.locator("#phases").getByText(/compare.*failed/i).waitFor();
        await page.locator("#preservation-state").filter({hasText: /portable bundle ready/i}).waitFor();
        await page.locator("#artifacts li").filter({hasText: "comparisons.json"}).getByRole("button", {name: "Preview"}).click();
        await page.locator("#preview").getByText(/FAIL/).waitFor();
        const [download] = await Promise.all([
            page.waitForEvent("download"), page.getByRole("link", {name: "Download replay bundle"}).click(),
        ]);
        await download.saveAs(path.join(output, "numerical-replay.zip"));
        await page.screenshot({path: path.join(output, "dashboard-numerical.png"), fullPage: true});
        assert.deepEqual(writes, []);
        assert.deepEqual(errors, []);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

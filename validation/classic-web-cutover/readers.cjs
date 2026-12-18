const {chromium} = require("../../web/node_modules/playwright-core");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const [detail, summary, filtered, log, terminal] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({executablePath: process.env.CTI_CHROME_PATH, headless: true});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(12000);
        await page.goto(filtered);
        await page.locator("pre").filter({hasText: "alice + bob&1 exact match"}).waitFor();
        assert(!(await page.locator("pre").allTextContents()).join("").includes("unrelated task"));
        await page.goto(summary);
        await page.getByRole("link", {name: "TM output", exact: true}).waitFor();
        for (const [label, target] of [["Classic rerun form", "rerun_test.cgi"], ["Classic remaster form", "remaster-test.cgi"]]) {
            const action = new URL(await page.getByRole("link", {name: label}).getAttribute("href"));
            assert.equal(action.origin, "https://classic.example.test");
            assert.equal(action.pathname, "/CTI/cgi-bin/" + target);
            assert.equal(action.searchParams.get("log"), log);
        }
        await page.goto(detail);
        const action = page.getByRole("link", {name: "Open in Terminal", exact: true});
        assert.equal(await action.getAttribute("href"), terminal);
        fs.writeFileSync(log, "# reused weekday slot\n");
        await page.reload();
        await page.getByText(/original log changed/).waitFor();
        assert.equal(await action.count(), 0);
        const bookmark = new URL(detail);
        bookmark.searchParams.delete("live");
        await page.goto(bookmark.href);
        assert.equal(await action.getAttribute("href"), terminal);
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});

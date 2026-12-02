/* Exercise real dashboard navigation, preview, download and deliberate session creation. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [url, attempt, output] = process.argv.slice(2);
(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({acceptDownloads: true, viewport: {width: 1440, height: 1000}});
        const errors = [], writes = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("request", request => {
            if (request.method() === "POST") writes.push(new URL(request.url()).pathname);
        });
        await page.goto(url + "#attempt-" + attempt);
        await page.locator("#preservation-state").filter({hasText: /portable bundle ready/i}).waitFor();
        await page.locator("#requirements").getByText(/dependencies.*read-only/).waitFor();
        await page.locator("#artifacts li").filter({hasText: "source.c"}).getByRole("button", {name: "Preview"}).click();
        await page.locator("#preview").getByText(/OPENCTI|shared\.H/).waitFor();
        const [download] = await Promise.all([
            page.waitForEvent("download"), page.getByRole("link", {name: "Download replay bundle"}).click(),
        ]);
        await download.saveAs(path.join(output, "replay.zip"));
        const sessionRoute = `/v1/attempts/${attempt}/session`;
        const prefetched = page.waitForResponse(response => response.request().method() === "GET"
            && response.url().endsWith(sessionRoute), {timeout: 10000});
        await page.evaluate(href => {
            const link = document.createElement("link");
            link.rel = "prefetch";
            link.href = href;
            document.head.append(link);
        }, sessionRoute);
        const prefetch = await prefetched;
        assert.equal(prefetch.status(), 405);
        assert.match((await prefetch.request().allHeaders())["sec-purpose"] || "", /prefetch/i);
        assert.deepEqual(writes, []);
        assert.deepEqual(errors, []);
        const [response] = await Promise.all([
            page.waitForResponse(response => response.request().method() === "POST" && response.url().endsWith(sessionRoute)),
            page.getByRole("button", {name: "Open debugging session"}).click(),
        ]);
        const body = await response.json();
        assert.equal(response.status(), 200, JSON.stringify(body));
        assert.equal(body.data.attempt_id, attempt);
        assert.equal(body.data.readiness.replay_ready, true);
        await page.locator("#launch-result").filter({hasText: /cti-session.*attach/}).waitFor();
        assert.deepEqual(writes, [sessionRoute]);
        await page.screenshot({path: path.join(output, "portable-dashboard.png"), fullPage: true});
        fs.writeFileSync(path.join(output, "browser.json"), JSON.stringify(body.data, null, 2) + "\n");
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

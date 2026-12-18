const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require("../../web/node_modules/playwright-core");
const [summary, rerun, remaster, log, master] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(12000);
        const posts = [];
        page.on("request", request => {
            if (request.method() === "POST") posts.push(new URL(request.url()).pathname);
        });
        for (const [label, target] of [["Review native rerun", rerun], ["Review baseline promotion", remaster]]) {
            await page.goto(summary);
            const link = page.getByRole("link", {name: label, exact: true});
            assert.equal(new URL(await link.getAttribute("href"), summary).href, target);
            await link.click();
            await page.waitForURL(target);
            const count = posts.length;
            if (target === rerun) {
                await page.getByRole("link", {name: "Review linked native rerun"}).click();
                const form = page.locator("#native-rerun-form");
                await form.waitFor();
                assert.equal(count, posts.length);
                await form.getByRole("button", {name: "Preview rerun"}).click();
                await page.locator("#native-rerun-preview").filter({hasText: master}).waitFor();
            } else {
                await page.getByLabel("Reviewer", {exact: true}).fill("Private fixture");
                await page.getByLabel("Reason", {exact: true}).fill("Check captured output in isolation");
                assert.equal(count, posts.length);
                await page.getByRole("button", {name: "Preview promotion", exact: true}).click();
                await page.getByText("+actual", {exact: false}).waitFor();
                await page.getByText(master, {exact: true}).waitFor();
            }
            assert.equal(posts.length, count + 1);
        }
        const rebound = new URL(rerun);
        rebound.searchParams.set("attempt", "0".repeat(64));
        await page.goto(rebound.href);
        await page.getByText(/linked attempt or review could not be verified/).waitFor();
        fs.writeFileSync(log, "Reused summary\n");
        for (const url of [rerun, remaster]) {
            await page.goto(url);
            await page.getByText(/original log changed/).waitFor();
            assert.equal(await page.getByRole("link", {name: "Review linked native rerun"}).count(), 0);
        }
        assert.equal(posts.length, 2);
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});

/* Real browser acceptance for the retained results and generated scale fixture. */
const assert = require("node:assert/strict");
const {writeFileSync} = require("node:fs");
const path = require("node:path");
const {performance} = require("node:perf_hooks");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [url, scaleUrl, output] = process.argv.slice(2);
const trace = [];

async function textContains(locator, text) {
    await locator.filter({hasText: text}).waitFor({timeout: 10000});
}

async function select(page, name, label) {
    const choices = page.getByLabel(name, {exact: true});
    await choices.locator("option").filter({hasText: label}).first().waitFor({state: "attached"});
    await choices.selectOption({label});
    trace.push({action: "select", field: name, label});
}

async function browserTests(browser) {
    const context = await browser.newContext({viewport: {width: 1440, height: 1020}, acceptDownloads: true});
    const page = await context.newPage();
    const posts = [];
    const errors = [];
    page.on("request", request => {
        if (request.method() === "POST") posts.push(new URL(request.url()).pathname);
    });
    page.on("pageerror", error => errors.push(error.message));

    await page.goto(url);
    await textContains(page.locator("#current"), "3 failed");
    await textContains(page.locator("#previous"), "2 failed");
    await textContains(page.locator("#aggregate"), "6/10 latest failures · 4/10 previous failures");
    await textContains(page.locator("#attempt-rows"), "expected rejection");
    await page.screenshot({path: path.join(output, "results-dashboard.png"), fullPage: true});
    const currentA = await page.getByRole("link", {name: "A.c", exact: true}).getAttribute("href");
    await select(page, "Include", "Known failure");
    await textContains(page.locator("#found"), "of 1");
    assert.equal(await page.locator("#attempt-rows tr").count(), 1);
    await select(page, "Exclude", "Known failure");
    await page.getByText("No attempts match this selection.", {exact: true}).waitFor();
    await select(page, "Include", "All results");
    await select(page, "Exclude", "None");
    await select(page, "Run", "partial");
    await textContains(page.locator("#context"), "[-1 / 1 / 0 / 0]");
    await page.getByText("No attempts match this selection.", {exact: true}).waitFor();
    await select(page, "Run", "previous");
    await page.getByRole("link", {name: "A.c", exact: true}).waitFor();
    assert.notEqual(await page.getByRole("link", {name: "A.c", exact: true}).getAttribute("href"), currentA);
    await select(page, "Campaign", "beta");
    await textContains(page.locator("#current"), "3 failed");
    await page.getByRole("link", {name: "previous · wed", exact: true}).click();
    await page.waitForURL(/\?run=[0-9a-f]{64}$/);
    await page.getByRole("link", {name: "A.c", exact: true}).waitFor();
    assert.equal(await page.locator("#campaign option:checked").textContent(), "beta");
    assert.equal(await page.locator("#run option:checked").textContent(), "previous");
    assert.equal(await page.locator("#run").inputValue(), new URL(page.url()).searchParams.get("run"));
    trace.push({action: "open", link: "exact run in a different campaign"});
    const originalLog = await page.getByRole("link", {name: "Original log"}).first().getAttribute("href");
    assert.match(await (await page.request.get(new URL(originalLog, url).href)).text(), /START|Start time/);
    trace.push({action: "read", link: "original retained log"});

    await select(page, "Campaign", "Retained failures");
    for (const [fixture, label] of [
        ["FT01", "compile_error"], ["FT02", "runtime_error"], ["FT03", "output_mismatch"],
        ["FT18", "portable output mismatch"], ["FT19", "Open64 LNO compiler crash"],
    ]) {
        await select(page, "Run", fixture);
        await page.getByRole("link", {name: label, exact: true}).click();
        await textContains(page.locator("#detail-heading"), label);
        await textContains(page.locator("#preservation-state"), "Inspection only");
        trace.push({action: "inspect", fixture, label});
        if (fixture === "FT03") {
            const source = page.locator("#artifacts li").filter({hasText: "actual.out"}).filter({hasText: "Preview"});
            await source.getByRole("button", {name: "Preview"}).click();
            await textContains(page.locator("#preview"), "actual");
        }
        if (fixture === "FT18") {
            await textContains(page.locator("#requirements"), "Mount work");
            await page.getByRole("link", {name: "Preservation", exact: true}).click();
            await page.waitForURL(/#preservation$/);
            assert.deepEqual(posts, []);
            trace.push({action: "navigate", fragment: "#preservation", post_count: posts.length});
            const download = page.waitForEvent("download");
            await page.getByRole("link", {name: "Download inspected bundle"}).click();
            await (await download).saveAs(path.join(output, "ft18-inspected-bundle.zip"));
            trace.push({action: "download", artifact: "ft18-inspected-bundle.zip"});
            const receipt = page.waitForResponse(response =>
                response.request().method() === "POST" && response.url().endsWith("/session"));
            await page.getByRole("button", {name: "Open in Terminal"}).click();
            assert.equal((await receipt).status(), 200);
            await textContains(page.locator("#launch-result"), "Requested Terminal session");
            assert.equal(posts.length, 1);
            trace.push({action: "launch", fixture: "FT18", terminal_dispatch: "recording adapter"});
        }
        if (fixture === "FT19") {
            await textContains(page.locator("#detail-fields"), "SIGSEGV");
            await textContains(page.locator("#detail-fields"), "SIGILL");
            await textContains(page.locator("#requirements"), "historical-IPL");
            await page.screenshot({path: path.join(output, "ft19-preservation.png"), fullPage: true});
        }
    }
    assert.deepEqual(errors, []);
    await context.close();
}

async function scaleTests(browser) {
    const page = await browser.newPage({viewport: {width: 1440, height: 1020}});
    const samples = [];
    for (let i = 0; i < 20; i++) {
        const start = performance.now();
        await page.goto(scaleUrl);
        await textContains(page.locator("#found"), "of 10000");
        await page.getByRole("link", {name: "generated-0000", exact: true}).waitFor();
        samples.push(performance.now() - start);
    }
    const first = await page.locator("#attempt-rows tr").first().innerText();
    await page.getByRole("button", {name: "Next page"}).click();
    await textContains(page.locator("#found"), "26–50 of 10000");
    await page.getByRole("link", {name: "generated-0025", exact: true}).waitFor();
    await page.getByRole("button", {name: "Previous page"}).click();
    await textContains(page.locator("#found"), "1–25 of 10000");
    assert.equal(await page.locator("#attempt-rows tr").first().innerText(), first);
    trace.push({action: "paginate", rows: 10000, page_size: 25});
    const sorted = [...samples].sort((a, b) => a - b);
    const p95 = sorted[Math.ceil(samples.length * 0.95) - 1];
    assert.ok(p95 <= 2000, "Generated fixture reached p95 " + p95 + " ms");
    await page.close();
    return {attempts: 10000, samples_ms: samples, p95_ms: p95, target_ms: 2000};
}

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        await browserTests(browser);
        const performance = await scaleTests(browser);
        writeFileSync(path.join(output, "browser-observations.json"), JSON.stringify({
            browser: browser.version(), performance, trace,
        }, null, 2) + "\n");
    } finally {
        await browser.close();
    }
})().catch(error => {
    console.error(error);
    process.exitCode = 1;
});

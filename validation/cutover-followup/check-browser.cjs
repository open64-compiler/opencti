const assert = require("node:assert/strict");
const {chromium} = require(process.env.OPENCTI_PLAYWRIGHT || "../../web/node_modules/playwright-core");

async function main() {
    const [url] = process.argv.slice(2);
    const browser = await chromium.launch({executablePath: process.env.OPENCTI_BROWSER});
    try {
        const page = await browser.newPage();
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(url);
        const form = page.locator("#native-rerun-form");
        await form.waitFor();
        const queue = form.getByRole("button", {name: "Queue rerun"});
        assert(await queue.isDisabled());
        await form.getByLabel("Optimization").selectOption("2");
        await form.getByLabel("Compiler flags").fill("-g");
        await form.getByRole("button", {name: "Preview rerun"}).click();
        const preview = page.locator("#native-rerun-preview");
        await preview.waitFor();
        assert.match(await preview.textContent(), /"-O2","-g"/);
        await form.getByLabel("Optimization").selectOption("3");
        assert(await queue.isDisabled());
        await form.getByRole("button", {name: "Preview rerun"}).click();
        await preview.waitFor();
        assert.match(await preview.textContent(), /"-O3","-g"/);
        await queue.click();
        const submission = page.getByRole("link", {name: "View submission"});
        await submission.waitFor();
        assert.match(await submission.getAttribute("href"), /^\/run-matrix\?submission=[a-f0-9]{32}$/);
        assert.deepEqual(errors, []);
    } finally {
        await browser.close();
    }
}

main().catch(error => {console.error(error); process.exitCode = 1;});

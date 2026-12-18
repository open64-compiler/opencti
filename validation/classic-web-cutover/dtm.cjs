const assert = require("node:assert/strict");
const {chromium} = require("../../web/node_modules/playwright-core");
const [target, ticket, peer] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({executablePath: process.env.CTI_CHROME_PATH, headless: true});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(10000);
        const writes = [];
        page.on("request", request => {
            if (request.method() !== "GET") writes.push([request.method(), request.url(), request.postDataJSON()]);
        });
        await page.goto(target);
        const row = id => page.getByRole("row").filter({hasText: id});
        await row(peer).getByText("queued", {exact: true}).waitFor();
        await row(ticket).getByRole("button", {name: "Cancel", exact: true}).click();
        assert.deepEqual(writes, []);
        await row(ticket).getByRole("button", {name: "Confirm cancellation"}).click();
        await row(ticket).getByText("cancel requested", {exact: true}).waitFor();
        await page.reload();
        await row(ticket).getByText("cancel requested", {exact: true}).waitFor();
        await row(peer).getByText("queued", {exact: true}).waitFor();
        assert.deepEqual(writes, [["POST", new URL(target).origin + "/v1/dtm-pilot/jobs/" + ticket + "/cancel", {}]]);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

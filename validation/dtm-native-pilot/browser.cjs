const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("../../web/node_modules/playwright-core");

const web = path.resolve(__dirname, "../../web");
const origin = "http://127.0.0.1:8765";
const jobsUrl = origin + "/v1/dtm-pilot/jobs";
const ticket = "2".repeat(32);

async function check() {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        const template = fs.readFileSync(path.join(web, "dtm-pilot.html"), "utf8");
        await page.route(origin + "/dtm-pilot", route => route.fulfill({
            contentType: "text/html",
            body: template.replace("<!-- intent -->", '<meta name="cti-browser-token" content="browser-token">' +
                '<meta name="cti-browser-intent" content="browser-intent">'),
        }));
        for (const filename of ["dashboard.css", "dtm-pilot.js"]) {
            await page.route(origin + "/" + filename, route => route.fulfill({path: path.join(web, filename)}));
        }
        const job = {ticket, variant: "cancel", case: "Regression/NativePilot/probe.c", state: "running", tag: null};
        let cancellations = 0;
        await page.route(jobsUrl, route => route.fulfill({json: {data: {jobs: [job], total: 1}}}));
        await page.route(jobsUrl + "/" + ticket + "/cancel", async route => {
            const request = route.request();
            assert.equal(request.method(), "POST");
            assert.deepEqual(request.postDataJSON(), {});
            assert.equal(await request.headerValue("authorization"), "Bearer browser-token");
            assert.equal(await request.headerValue("x-cti-intent"), "browser-intent");
            cancellations++;
            job.state = "cancel_requested";
            await route.fulfill({json: {data: job}});
        });

        await page.goto(origin + "/dtm-pilot");
        const row = page.getByRole("row").filter({hasText: ticket});
        await row.getByText("running", {exact: true}).waitFor();
        await row.getByRole("button", {name: "Cancel", exact: true}).click();
        assert.equal(cancellations, 0);
        await row.getByRole("button", {name: "Keep running"}).click();
        assert.equal(cancellations, 0);
        await row.getByRole("button", {name: "Cancel", exact: true}).click();
        await row.getByRole("button", {name: "Confirm cancellation"}).click();
        await row.getByText("cancel requested", {exact: true}).waitFor();
        assert.equal(cancellations, 1);

        job.state = "cancelled";
        job.tag = "Cancelled";
        await row.getByText("cancelled · Cancelled", {exact: true}).waitFor();
        await page.reload();
        await row.getByText("cancelled · Cancelled", {exact: true}).waitFor();
        assert.equal(await row.getByRole("button").count(), 0);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({confirmation_required: true, typed_intent_sent: true,
            polled_terminal_status: true, reloaded_same_ticket: true}, null, 2));
    } finally {
        await browser.close();
    }
}

check().catch(error => {
    console.error(error);
    process.exitCode = 1;
});

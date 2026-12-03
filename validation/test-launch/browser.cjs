/* Verify catalog, compiler filtering, deliberate launch, and live results. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [url, compiler, test, output] = process.argv.slice(2);
(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1440, height: 980}});
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        const route = "/v1/test-launch/submissions";
        const denied = await page.request.post(url + route, {data: {request_id: "0".repeat(32), compiler, tests: [test]}});
        assert.equal(denied.status(), 401);
        assert.equal((await page.request.get(url + route)).status(), 405);
        await page.goto(url + "/launch");
        const picker = page.getByLabel("Compiler version");
        await picker.locator("option").first().waitFor({state: "attached"});
        assert.ok(await picker.locator("option").count() >= 2);
        await picker.selectOption(compiler);
        await page.screenshot({path: path.join(output, "catalog.png"), fullPage: true});
        await page.getByLabel("Search tests").fill(test);
        const box = page.getByRole("checkbox", {name: "Select " + test});
        await box.check();
        await page.getByRole("heading", {name: "1 test selected"}).waitFor();
        const [submission] = await Promise.all([
            page.waitForResponse(response => response.url().endsWith(route) && response.request().method() === "POST"),
            page.getByRole("button", {name: "Submit tests"}).click(),
        ]);
        const result = await submission.json();
        assert.equal(submission.status(), 200, JSON.stringify(result));
        assert.equal(result.data.jobs.length, 1);
        const [job] = result.data.jobs;
        assert.deepEqual(job.tests, [test]);
        const location = url + "/?run=" + job.run_id;
        if (job.dashboard) assert.equal(url + job.dashboard, location);
        await page.waitForURL(location, {timeout: 120000});
        await page.getByRole("heading", {name: "Test results"}).waitFor();
        await page.getByRole("link", {name: test, exact: true}).waitFor();
        assert.deepEqual(errors, []);
        const run = (await (await page.request.get(url + "/v1/runs/" + job.run_id)).json()).data;
        assert.equal(run.state, "completed");
        assert.deepEqual(run.totals, [1, 1, 0]);
        const post = submission.request();
        const headers = await post.allHeaders();
        const auth = {"Authorization": headers.authorization, "X-CTI-Intent": headers["x-cti-intent"], Origin: url};
        const duplicate = await page.request.post(url + route, {headers: auth, data: post.postDataJSON()});
        assert.equal(duplicate.status(), 200);
        assert.equal((await duplicate.json()).data.jobs[0].run_id, job.run_id);
        const forged = await page.request.post(url + route, {headers: {...auth, Origin: "https://foreign.invalid"},
            data: {...post.postDataJSON(), request_id: "1".repeat(32)}});
        assert.equal(forged.status(), 403);
        await page.screenshot({path: path.join(output, "dashboard.png"), fullPage: true});
        fs.writeFileSync(path.join(output, "browser.json"), JSON.stringify({test, compiler, totals: run.totals, dashboard: location,
            verifiedDuplicate: true, deniedUnauthenticated: true, deniedForeignOrigin: true}, null, 2) + "\n");
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

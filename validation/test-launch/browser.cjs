/* Verify browser submission, Run matrix handoff, and compiler options in a real worker. */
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
        const request = {request_id: "0".repeat(32), machine: "local", compiler, tests: [test]};
        const denied = await page.request.post(url + route, {data: request});
        assert.equal(denied.status(), 401);
        assert.equal((await page.request.get(url + route)).status(), 405);
        await page.goto(url + "/launch");
        await page.getByLabel("Target machine").selectOption("local");
        const picker = page.getByLabel("Compiler version");
        await picker.selectOption(compiler);
        const testBox = page.getByRole("checkbox", {name: "Select " + test, exact: true});
        if (!await testBox.isVisible()) {
            await page.getByText("Filter tests", {exact: true}).click();
            await page.getByLabel("Filter by name").fill(test);
        }
        await testBox.check();
        await page.getByText("1 test across 1 group").waitFor();
        await page.getByLabel("Optimization", {exact: true}).selectOption("2");
        await page.getByLabel("Extra compiler flags").fill("-g");
        await page.screenshot({path: path.join(output, "launch.png"), fullPage: true});
        const [submission] = await Promise.all([
            page.waitForResponse(response => response.url().endsWith(route) && response.request().method() === "POST"),
            page.getByRole("button", {name: "Submit run"}).click(),
        ]);
        const result = await submission.json();
        assert.equal(submission.status(), 200, JSON.stringify(result));
        const [job] = result.data.jobs;
        assert.equal(result.data.jobs.length, 1);
        assert.deepEqual(job.tests, [test]);
        assert.equal(job.machine, "Local Linux worker");
        await page.getByRole("link", {name: "View run in Run matrix"}).click();
        assert(new URL(page.url()).searchParams.has("submission"));
        const table = page.locator(".matrix-activity");
        await table.getByText("1 / 1 passed", {exact: true}).waitFor({timeout: 120000});
        await page.screenshot({path: path.join(output, "matrix.png"), fullPage: true});
        await table.getByRole("link", {name:"Results", exact:true}).click();
        await page.waitForURL(url + "/?run=" + job.run_id);
        await page.getByRole("link", {name: test, exact: true}).waitFor();
        const run = (await (await page.request.get(url + "/v1/runs/" + job.run_id)).json()).data;
        assert.equal(run.state, "completed");
        assert.deepEqual(run.totals, [1, 1, 0]);
        assert.equal(run.target_machine, "Local Linux worker");
        assert.equal(run.options.Optimization, "-O2");
        assert.equal(run.options["Compiler flags"], "-g");

        const post = submission.request();
        const headers = await post.allHeaders();
        const auth = {"Authorization": headers.authorization, "X-CTI-Intent": headers["x-cti-intent"], Origin: url};
        const duplicate = await page.request.post(url + route, {headers: auth, data: post.postDataJSON()});
        assert.equal(duplicate.status(), 200);
        assert.equal((await duplicate.json()).data.jobs[0].run_id, job.run_id);
        const forged = await page.request.post(url + route, {headers: {...auth, Origin: "https://foreign.invalid"},
            data: {...post.postDataJSON(), request_id: "1".repeat(32)}});
        assert.equal(forged.status(), 403);
        assert.deepEqual(errors, []);
        fs.writeFileSync(path.join(output, "browser.json"), JSON.stringify({test, compiler, totals: run.totals,
            run: job.run_id, options: run.options, verifiedDuplicate: true}, null, 2) + "\n");
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

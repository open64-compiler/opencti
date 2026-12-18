const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin, test, plan, expected] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(15000);
        const errors = [];
        const cgi = [];
        let submissions = 0;
        page.on("pageerror", error => errors.push(error.message));
        page.on("request", request => {
            if (request.url().includes("/cgi-bin/")) cgi.push(request.url());
            if (request.method() === "POST" && request.url().endsWith("/v1/test-launch/submissions")) submissions++;
        });
        const failureUrl = origin + "/classic-failures?schedule=demo&old_log=1&known_failures=1";
        await page.goto(failureUrl);
        const registry = page.getByRole("link", {name: "Failure codes", exact: true});
        assert.equal(await registry.getAttribute("href"), "/registries#results");
        await registry.click();
        await page.locator("#results").getByText("CompileErr", {exact: true}).waitFor();
        await page.goto(failureUrl);
        await page.getByText("Group known failures", {exact: true}).click();
        const groups = page.locator(".classic-known-groups");
        const row = groups.getByRole("row").filter({hasText: "Synthetic compiler diagnostic"});
        await row.waitFor();
        assert.equal(await row.getByRole("cell").first().textContent(), "2");
        const download = groups.getByRole("link", {name: "Download all groups by options file"});
        const report = async () => {
            const response = await page.request.get(origin + await download.getAttribute("href"));
            assert.equal(response.status(), 200);
            assert.match(response.headers()["content-disposition"], /known-failure-groups\.txt/);
            return (await response.text()).trim().split("\n").map(line => line.trim().replace(/\s+/g, " "));
        };
        const oracle = fs.readFileSync(expected, "utf8").trim().split("\n").map(line => line.trim().replace(/\s+/g, " "));
        assert.deepEqual(await report(), ["All options files:", oracle[0], "====================", ...oracle.slice(1)]);
        await groups.getByRole("combobox", {name: "Options file"}).selectOption("fixture-1.opt");
        assert.equal(await row.getByRole("cell").first().textContent(), "1");

        await page.goto(failureUrl + "&bucketin=beta");
        await page.getByText("Group known failures", {exact: true}).click();
        await row.waitFor();
        assert.equal(await row.getByRole("cell").first().textContent(), "1");
        const filtered = await report();
        assert.equal(filtered[1], "1 CF Synthetic compiler diagnostic");
        assert(!filtered.includes("fixture-0.opt:"));
        assert(filtered.includes("fixture-1.opt:"));
        await page.goto(failureUrl + "&filterout=CF");
        await page.getByText("Group known failures", {exact: true}).click();
        await groups.getByText("No matching annotations with comments.").waitFor();
        assert.deepEqual(await report(), ["All options files:", "===================="]);

        await page.goto(origin + "/classic-schedule?schedule=demo");
        await page.getByRole("link", {name: "Start tests", exact: true}).click();
        await page.waitForURL(origin + "/launch?classic=demo");
        await page.getByText(new RegExp("Approved plan " + plan.slice(0, 12))).waitFor();
        assert.equal(await page.getByLabel("Options preset", {exact: true}).inputValue(), "Classic schedule · demo");
        await page.getByText("1 test across 1 group", {exact: true}).waitFor();
        assert.equal(submissions, 0, "the review page must not submit automatically");
        const rejected = await page.request.get(origin + "/v1/classic-launch/demo?plan=" + "0".repeat(64));
        assert.equal(rejected.status(), 400);
        const unbound = await page.request.get(origin + "/v1/classic-launch/unbound");
        assert.equal(unbound.status(), 404);

        const [response] = await Promise.all([
            page.waitForResponse(res => res.url() === origin + "/v1/test-launch/submissions" && res.request().method() === "POST"),
            page.getByRole("button", {name: "Submit run", exact: true}).click(),
        ]);
        const result = await response.json();
        assert.equal(response.status(), 200, JSON.stringify(result));
        assert.deepEqual(result.data.jobs[0].tests, [test]);
        assert.equal(submissions, 1);
        await page.getByRole("link", {name: "View run in Run matrix", exact: true}).click();
        await page.locator(".matrix-activity").getByText("1 / 1 passed", {exact: true}).waitFor({timeout: 90000});
        assert.deepEqual(errors, []);
        assert.deepEqual(cgi, []);
        console.log(JSON.stringify({grouped_download_matches_both_archived_reports: true,
            native_result_registry: true, no_classic_web_requests: true,
            grouping_by_options_and_bucket_filter: true, approved_selection_reviewed: true,
            get_did_not_submit: true, unregistered_or_query_plan_denied: true, local_application_totals: [1, 1, 0]}));
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exitCode = 1; });

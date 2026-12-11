const assert = require("node:assert/strict");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [origin, campaignPath, failurePath, failedId, baseline, image, artifact, tag, ...tests] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        const errors = [];
        const classicRequests = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("request", request => {
            if (new URL(request.url()).pathname.includes("/cgi-bin/")) classicRequests.push(request.url());
        });
        await page.goto(origin + campaignPath);
        const results = page.locator("#attempt-rows");
        const pageSize = tests.length > 25 ? 50 : 25;
        if (pageSize === 50) await page.getByLabel("Per page").selectOption("50");
        for (let start = 0; start < tests.length; start += pageSize) {
            const pageTests = tests.slice(start, start + pageSize);
            for (const test of pageTests) {
                const row = results.getByRole("row").filter({hasText: test});
                await row.getByText("SuccessExec", {exact: true}).waitFor();
            }
            assert.equal(await results.getByRole("row").count(), pageTests.length);
            if (start + pageSize < tests.length) await page.getByRole("button", {name: "Next page", exact: true}).click();
        }

        // Check that the exact scheduled cases are also available for manual submission.
        await page.getByRole("link", {name: "Submit tests", exact: true}).click();
        await page.getByLabel("Target machine").selectOption("local");
        await page.getByLabel("Compiler version").selectOption(image);
        const filter = page.getByLabel("Filter by name");
        if (!await filter.isVisible()) await page.getByText("Filter tests", {exact: true}).click();
        const group = tests[0].slice(0, tests[0].lastIndexOf("/"));
        await filter.fill(group);
        const expand = page.getByRole("button", {name: "Show tests in " + group, exact: true});
        if (await expand.isVisible()) await expand.click();
        for (const test of tests) {
            const option = page.getByRole("checkbox", {name: "Select " + test, exact: true});
            await option.waitFor();
            assert(await option.isEnabled());
        }

        await page.goto(origin + failurePath);
        const failed = page.locator('a[href="#attempt-' + failedId + '"]');
        await results.getByRole("row").filter({has: failed}).getByText(tag, {exact: true}).waitFor();
        await failed.click();
        await page.locator("#detail-heading").filter({hasText: tests[0]}).waitFor();
        await page.locator("#artifacts").getByRole("link", {name: artifact, exact: true}).waitFor();
        const bundle = page.getByRole("link", {name: "Download replay bundle"});
        const bundlePath = "/v1/attempts/" + failedId + "/session-bundle";
        assert.equal(await bundle.getAttribute("href"), bundlePath);

        const endpoint = "/v1/attempts/" + failedId;
        const before = await page.request.get(origin + endpoint + "/baseline");
        assert.equal(before.status(), 200);
        assert.equal((await before.json()).data.original?.sha256 ?? null, baseline || null);
        const [opened] = await Promise.all([
            page.waitForResponse(response => response.url() === origin + endpoint + "/session"
                && response.request().method() === "POST"),
            page.getByRole("button", {name: "Open debugging session"}).click(),
        ]);
        assert.equal(opened.status(), 200, await opened.text());
        const receipt = (await opened.json()).data;
        assert.equal(receipt.attempt_id, failedId);
        assert.equal(receipt.readiness.replay_ready, true);
        await page.locator("#launch-result").filter({hasText: receipt.session_id}).waitFor();
        assert.deepEqual(errors, []);
        assert.deepEqual(classicRequests, []);
        console.log(JSON.stringify({session: receipt.session_id, bundle: bundlePath, digest: receipt.bundle_sha256}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

/* Exercise the named baseline controls against disposable local compiler runs. */
const assert = require("node:assert/strict");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE);
const [url, compiler, ...tests] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
        page.setDefaultTimeout(10000);
        const errors = [];
        page.on("pageerror", error => { errors.push(error.message); console.error(error.message); });
        await page.goto(url + "/launch");
        await page.getByLabel("Target machine").selectOption("local");
        await page.getByLabel("Compiler version").selectOption(compiler);
        for (const test of tests) {
            await page.getByLabel("Filter by name").fill(test);
            await page.getByRole("checkbox", {name: "Select " + test, exact: true}).check();
        }
        for (const alias of ["release_baseline", "latest_stable"]) {
            await page.getByRole("checkbox", {name: alias, exact: true}).check();
        }
        await page.getByRole("button", {name: "Check baseline coverage"}).click();
        for (const alias of ["release_baseline", "latest_stable"]) {
            await page.getByText(new RegExp(alias + ".*2 of 2 comparable")).waitFor();
        }
        const [submission] = await Promise.all([
            page.waitForResponse(response => response.url().endsWith("/v1/test-launch/submissions")
                                             && response.request().method() === "POST"),
            page.getByRole("button", {name: "Submit run", exact: true}).click(),
        ]);
        const result = await submission.json();
        assert.equal(submission.status(), 200, JSON.stringify(result));
        const request = submission.request().postDataJSON();
        assert.deepEqual(request.comparison_baselines, ["release_baseline", "latest_stable"]);
        await page.getByRole("link", {name: "View run in Run matrix"}).click();
        await page.getByRole("link", {name: "Baseline comparisons", exact: true}).click();
        await page.getByRole("heading", {name: "Compiler baseline comparisons"}).waitFor();
        assert.deepEqual(errors, []);
        process.stdout.write(JSON.stringify({request, run: result.data.jobs[0].run_id}));
    } finally {
        await browser.close();
    }
})().catch(error => {
    console.error(error);
    process.exitCode = 1;
});

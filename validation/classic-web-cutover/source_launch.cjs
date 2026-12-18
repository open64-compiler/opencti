const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin, test, source, image, revision] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH ||
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(15000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        const link = name => page.getByRole("link", {name, exact: true});
        const button = name => page.getByRole("button", {name, exact: true});
        await page.goto(origin);
        await link("Add tests").click();
        await page.getByText(/From Git ·/).click();
        await page.getByText(revision, {exact: true}).waitFor();
        await page.getByPlaceholder("cti_groups/Perf").fill(source);
        await button("Discover tests").click();
        assert(await page.getByLabel(test, {exact: true}).isChecked());
        await button("Enroll selected tests").click();
        const url = new URL(await link("Submit tests").getAttribute("href"), origin);
        const review = url.searchParams.get("source_review");
        assert.match(review, /^[a-f0-9]{64}$/);
        assert.equal(url.searchParams.get("test"), test);
        // Wait for the operator-side resolver to register this review in the same store.
        const available = await page.waitForFunction(async ([test, review]) => {
            const response = await fetch("/v1/test-launch/catalog", {cache: "no-store"});
            const {data} = await response.json();
            return data.tests.find(row => row.id === test)?.choices.find(choice =>
                choice.machine === "local" && choice.source_review === review);
        }, [test, review], {timeout: 40000, polling: 250});
        const choice = await available.jsonValue();
        await link("Submit tests").click();
        const selected = page.getByRole("checkbox", {name: "Select " + test, exact: true});
        await selected.check();
        assert.equal(await page.getByLabel("Target machine").inputValue(), "local");
        assert.equal(await page.getByLabel("Compiler version").inputValue(), image);
        const [posted] = await Promise.all([
            page.waitForResponse(response => response.url() === origin + "/v1/test-launch/submissions"
                && response.request().method() === "POST"),
            button("Submit run").click()
        ]);
        const request = posted.request().postDataJSON();
        assert.equal(request.git_bindings, createHash("sha256").update(choice.binding).digest("hex"));
        assert.equal(posted.status(), 200, await posted.text());
        const [job] = (await posted.json()).data.jobs;
        assert.deepEqual(job.tests, [test]);
        await link("View run in Run matrix").click();
        await page.locator(".matrix-activity").getByRole("link", {name: "Run progress", exact: true}).click();
        await page.waitForURL(origin + "/run-progress?run=" + job.run_id);
        const row = page.getByRole("row").filter({hasText: test});
        await row.getByText("DiffPgmOut", {exact: true}).waitFor({timeout: 45000});
        const progress = await page.request.get(origin + "/v1/runs/" + job.run_id + "/progress");
        const [attempt] = (await progress.json()).data.attempts.items;
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({source_review: review, run: job.run_id, attempt: attempt.id}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH ||
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(8000);
        const button = name => page.getByRole("button", {name, exact: true});
        const link = name => page.getByRole("link", {name, exact: true});
        const endpoint = origin + "/v1/repositories/";
        for (const name of ["list", "refs", "fetch", "browse", "preview", "enroll"]) {
            assert.equal((await page.request.post(endpoint + name, {data: {}})).status(), 401);
            assert.equal((await page.request.get(endpoint + name)).status(), 405);
        }
        await page.goto(origin + "/classic-start");
        await link("Add tests").click();
        await page.getByText(/From Git ·/).click();
        await page.getByLabel("Repository", {exact:true}).selectOption("bench");
        await page.getByLabel("Branch, tag or commit").fill("refs/tags/qualified");
        await button("Browse revision").click();
        await button("cti_groups/").click();
        await button("Perf/").click();
        await button("Discover tests").click();
        await page.getByLabel("Perf/one", {exact: true}).uncheck();
        await button("Enroll selected tests").click();
        await page.getByText("Enrolled 1 test").waitFor();
        const catalog = (await (await page.request.get(origin + "/v1/test-launch/catalog")).json()).data;
        const benchmark = catalog.tests.find(t => t.id === "Perf/two");
        assert.equal(benchmark.git_source.repository, "bench");
        assert.match(benchmark.availability, /Git revision/);
        assert.equal(benchmark.choices.length, 0);
        assert(!catalog.tests.some(t => t.id === "Perf/one"));
        const launch = await link("Submit tests").getAttribute("href");
        assert.equal(new URL(launch, origin).searchParams.get("source_review"), benchmark.git_source.review);
        await link("All tests").click();
        await page.locator("tbody tr").filter({hasText: "Perf/two"}).waitFor();
        await page.goto(origin + launch);
        await page.getByText("Perf/two", {exact: true}).first().waitFor();
        // Present a local fixture catalog, then intercept the baseline preview
        // to inspect the browser's pinned identities without contacting a worker.
        const machine = catalog.default_machine;
        const compiler = "sha256:" + "1".repeat(64);
        catalog.compilers = [{machine, id: compiler, label: "Fixture"}];
        const option = {machine, compiler, preset: catalog.default_preset, editable: false};
        const binding = "b".repeat(64);
        benchmark.choices = [{...option, binding, source_review: benchmark.git_source.review}];
        const other = {...benchmark, id: "Perf/other", label: "Perf/other",
                       choices: [{...benchmark.choices[0], binding: "a".repeat(64)}]};
        catalog.tests = [benchmark, other];
        await page.route("**/v1/test-launch/catalog", route => route.fulfill({json: {data: catalog}}));
        await page.route("**/v1/test-launch/baseline-preview", route => route.fulfill({json: {data: {jobs: []}}}));
        await page.goto(origin + launch);
        const select = page.getByLabel("Select Perf/two", {exact: true});
        await select.check();
        await page.locator("#search").fill("Perf/");
        await page.getByLabel("Select Perf/other", {exact: true}).check();
        await page.getByLabel("latest_stable").check();
        const pending = page.waitForRequest("**/v1/test-launch/baseline-preview");
        await button("Check baseline coverage").click();
        assert.equal((await pending).postDataJSON().git_bindings,
            createHash("sha256").update("a".repeat(64) + binding).digest("hex"));
        benchmark.choices[0].source_review = "c".repeat(64);
        benchmark.git_source.review = "c".repeat(64);
        await page.goto(origin + launch);
        await page.locator("#error").filter({hasText: /linked Add tests plan is unavailable/}).waitFor();
        assert.equal(await select.isEnabled(), false);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

/* Verify that a retained case with no worker stays findable from both catalogs. */
const assert = require("node:assert/strict");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [url] = process.argv.slice(2);
const name = "gcc.target/riscv/amo-table-a-6-subword-amo-add-1.c";

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1280, height: 950}});
        const errors = [], posts = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("request", request => {
            if (request.method() === "POST") posts.push(request.url());
        });
        const response = await page.request.get(url + "/v1/test-launch/catalog");
        assert.equal(response.status(), 200);
        const catalog = (await response.json()).data;
        const test = catalog.tests.find(row => row.label === name);
        const local = catalog.tests.find(row => row.choices.some(choice => choice.machine === "local"));
        assert(test && local);
        assert.deepEqual(test.choices, []);
        assert(test.checks.some(check => check.machine === "riscv-ssh" && check.code === "worker_unconfigured"));
        const unavailable = catalog.tests.filter(row => !row.choices.length).length;
        assert(unavailable > 0 && unavailable < catalog.tests.length);

        await page.goto(url + "/launch");
        const search = page.getByLabel("Filter by name");
        const filter = page.getByLabel("Availability", {exact: true});
        const target = page.getByLabel("Target machine");
        const submit = page.getByRole("button", {name: "Submit run", exact: true});
        const row = page.locator("#groups .launch-case").filter({hasText: name});
        const box = row.getByRole("checkbox");
        const reason = row.getByText(/SSH worker not configured/);
        const count = page.locator("#catalog-count");
        const countOf = number => count.getByText(new RegExp("^" + number.toLocaleString("en-US") + " tests? ·"));

        await countOf(catalog.tests.length).waitFor();
        assert(await search.isVisible());
        assert.equal(await filter.inputValue(), "all");
        await target.selectOption("local");
        await filter.selectOption("unavailable");
        await countOf(unavailable).waitFor();
        await search.fill(name);
        await countOf(1).waitFor();
        await reason.waitFor();
        assert.match(await row.innerText(), /RISC-V verification computer/);
        assert(await box.isDisabled() && await submit.isDisabled());

        await target.selectOption("riscv-ssh");
        await reason.waitFor();
        assert(await box.isDisabled());
        await filter.selectOption("runnable");
        await page.getByText("No tests match the current filters.", {exact: true}).waitFor();
        await filter.selectOption("all");
        await reason.waitFor();
        assert(await box.isDisabled());
        await search.clear();
        await countOf(catalog.tests.length).waitFor();

        await target.selectOption("local");
        await filter.selectOption("runnable");
        await search.fill(local.id);
        const localBox = page.getByRole("checkbox", {name: "Select " + local.id, exact: true});
        await localBox.waitFor();
        assert(await localBox.isEnabled());

        await page.goto(url + "/all-tests?q=" + encodeURIComponent(name));
        await page.getByRole("row").filter({hasText: name}).getByRole("link", {name: "Submission options"}).click();
        assert.equal(new URL(page.url()).searchParams.get("test"), test.id);
        await reason.waitFor();
        assert.equal(await filter.inputValue(), "all");
        assert(await box.isDisabled());

        await page.setViewportSize({width: 390, height: 844});
        await reason.waitFor();
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
        assert.deepEqual(errors, []);
        assert.deepEqual(posts, []);
        console.log(JSON.stringify({test: name, catalog_cases: catalog.tests.length, without_worker: unavailable,
            retained_case_visible: true, submit_disabled_for_case: true, desktop_and_mobile: true, writes: 0}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

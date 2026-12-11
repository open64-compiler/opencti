/* Run a qualified retained case locally without submitting to a RISC-V runtime worker. */
const assert = require("node:assert/strict");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [url] = process.argv.slice(2);
const name = "gcc.target/riscv/amo-table-a-6-subword-amo-add-1.c";

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1280, height: 950}});
        const posts = [];
        page.on("request", request => {
            if (request.method() === "POST") posts.push(new URL(request.url()).pathname);
        });
        async function data(route) {
            const response = await page.request.get(url + route);
            assert.equal(response.status(), 200, route);
            return (await response.json()).data;
        }
        const catalog = await data("/v1/test-launch/catalog");
        const test = catalog.tests.find(row => row.label === name);
        assert(test.checks.some(check => check.machine === "riscv-ssh" && check.code === "worker_unconfigured"));
        assert(test.choices.some(choice => choice.machine === "local" && choice.scope === "compile-only"));
        await page.goto(url + "/launch");
        const target = page.getByLabel("Target machine");
        await target.selectOption("riscv-ssh");
        await page.getByLabel("Filter by name").fill(name);
        await page.getByLabel("Availability", {exact: true}).selectOption("compile-only");
        const row = page.locator("#groups .launch-case").filter({hasText: name});
        await row.getByText(/SSH worker not configured/).waitFor();
        assert(await row.getByRole("checkbox").isDisabled());
        await row.getByRole("button", {name: "Use compile only for " + test.id}).click();
        assert.equal(await target.inputValue(), "local");
        assert(await row.getByRole("checkbox").isChecked());

        const route = "/v1/test-launch/submissions";
        const [submit] = await Promise.all([
            page.waitForResponse(response => response.url().endsWith(route) && response.request().method() === "POST"),
            page.getByRole("button", {name: "Submit compile-only run", exact: true}).click(),
        ]);
        const submission = await submit.json();
        assert.equal(submit.status(), 200, JSON.stringify(submission));
        const [job] = submission.data.jobs;
        assert.deepEqual(job.tests, [test.id]);
        await page.getByRole("link", {name: "View run in Run matrix"}).click();
        const matrix = page.locator(".matrix-activity");
        await matrix.getByText("1 / 1 passed", {exact: true}).waitFor({timeout: 90000});
        await matrix.getByRole("link", {name: "Results", exact: true}).click();
        const {items: [attempt], total} = await data("/v1/attempts?run=" + job.run_id);
        assert.equal(total, 1);
        assert.equal(attempt.test_scope, "compile-only");
        assert.equal(attempt.raw_tag, "SuccessExec");
        const artifacts = await data("/v1/attempts/" + attempt.id + "/artifacts");
        const byName = new Map(artifacts.entries.map(entry => [entry.path, entry.sha256]));
        const objectName = name.split("/").pop().replace(/\.c$/, ".o");
        const object = await page.request.get(url + "/v1/artifacts/" + byName.get(objectName));
        assert.equal(object.status(), 200);
        const elf = await object.body();
        assert.equal(elf.readUInt16LE(18), 243); // EM_RISCV
        const checks = await page.request.get(url + "/v1/artifacts/" + byName.get("compile.2.stdout"));
        assert.equal(checks.status(), 200);
        assert.match(await checks.text(), /lr\.w: expected 1, observed 1\nsc\.w: expected 1, observed 1/);
        assert(artifacts.entries.some(entry => entry.path.endsWith(".s")));
        const phases = await data("/v1/attempts/" + attempt.id + "/phases");
        assert.deepEqual(phases.items.map(phase => phase.phase), ["compile"]);
        assert.deepEqual(posts, [route]);
        const refreshed = await data("/v1/test-launch/catalog");
        assert.equal(refreshed.tests.find(row => row.id === test.id).label, name);
        console.log(JSON.stringify({test: name, scope: attempt.test_scope, verdict: attempt.raw_tag,
            result: "RISC-V ELF object and one lr.w plus one sc.w", phases: ["compile"], remote_submissions: 0}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

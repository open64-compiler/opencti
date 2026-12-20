const assert = require("node:assert/strict");
const fs = require("node:fs");
// Resolve the locked dependency from the checkout or the tutorial controller's NODE_PATH.
const {chromium} = require(require.resolve("playwright-core", {paths: [__dirname + "/../../web"]}));
const [origin, calls] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(12000);
        await page.route("**/*", route => new URL(route.request().url()).origin === origin
            ? route.continue() : route.abort());
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        const link = name => page.getByRole("link", {name, exact: true});
        const button = name => page.getByRole("button", {name, exact: true});
        const field = name => page.getByRole("combobox", {name, exact: true});
        const whole = page.getByRole("checkbox", {name: "The whole list"});
        const done = page.getByRole("status").filter({hasText: /Schedule command completed.*Exit code 0\./});
        const command = page.getByLabel("Schedule command");
        async function confirm(action, priorCalls) {
            const id = await page.locator(".schedule-review code").innerText();
            assert.match(id, /^[0-9a-f]{64}$/);
            const preview = await command.innerText();
            const count = () => fs.existsSync(calls) ? fs.readFileSync(calls, "utf8").trim().split("\n").length : 0;
            assert.equal(count(), priorCalls, "Preview contacted the mock site");
            await button("Confirm " + action).click();
            await done.waitFor();
            assert.equal(page.url(), origin + "/classic-start?start=nightly&request=" + id);
            assert.equal(await command.innerText(), preview);
            assert.equal(count(), priorCalls + 1);
            return {id, preview};
        }
        const catalog = origin + "/v1/classic-start";
        assert.equal((await page.request.get(catalog)).status(), 405);
        assert.equal((await page.request.post(catalog)).status(), 401);
        for (const entry of ["/run-matrix", "/launch", "/"]) {
            await page.goto(origin + entry);
            assert.equal(await link("Start tests").getAttribute("href"), "/classic-start");
        }
        await link("Start tests").click();
        await page.getByRole("heading", {name: "Start tests", exact: true}).waitFor();
        await field("Schedule").selectOption("daily");
        await page.getByText(/No site launch approval/).waitFor();
        assert.ok(await button("Preview schedule").isDisabled());
        await field("Schedule").selectOption("nightly");
        await page.getByText("Schedule help", {exact: true}).click();
        await page.getByText(/-ignore_days/).waitFor();
        assert.equal(await link("dTM status").getAttribute("href"), "https://site.invalid/cti/dtm/www/cgi-bin/dTMState.php");
        assert.ok((await link("Open Classic start form").getAttribute("href")).includes("start_tests.cgi?sched="));
        assert.ok(await whole.isChecked());
        await whole.uncheck();
        assert.ok(await button("Preview schedule").isDisabled());
        await page.getByRole("checkbox", {name: /alpha\/main.opt, blue/}).check();
        await field("Launch machine").selectOption("secondary");
        assert.equal(await field("User").inputValue(), "bob");
        await field("Action").selectOption("validate");
        await button("Preview schedule").click();
        assert.match(await command.innerText(), /-validate .*alpha\/main.opt,blue/);
        assert.equal(fs.existsSync(calls), false);
        await button("Edit selection").click();
        await button("Preview schedule").click();
        await confirm("validation", 0);
        await button("New request").click();
        await whole.check();
        await field("Launch machine").selectOption("primary");
        await field("User").selectOption("alice");
        await field("Action").selectOption("run");
        await field("Email").selectOption("report@example.test");
        await page.getByRole("checkbox", {name: /Remember user/}).check();
        await field("Action").selectOption("dryrun");
        await button("Preview schedule").click();
        assert.match(await command.innerText(), /-run .* -m report@example.test -dryrun/);
        await confirm("dry run", 1);
        await button("New request").click();
        await field("Action").selectOption("run");
        await button("Preview schedule").click();
        assert.doesNotMatch(await command.innerText(), /-dryrun/);
        const {id, preview} = await confirm("run", 2);
        await page.reload();
        await done.waitFor();
        await page.getByText(id, {exact: true}).waitFor();
        assert.equal(await command.innerText(), preview);
        assert.match(await page.getByLabel("Schedule output").innerText(), /mock complete/);
        await button("New request").click();
        assert.equal(await field("Email").inputValue(), "report@example.test");
        assert.deepEqual(errors, []);
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});

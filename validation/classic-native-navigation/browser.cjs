const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin, log, options, registration, triage, second] = process.argv.slice(2);
const matrix = origin + "/classic-failures?schedule=demo&old_log=1&known_failures=1";

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(10000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/classic-schedule?schedule=demo&old_log=1");
        const other = await page.getByRole("link", {name: "Triage log · second.log"}).getAttribute("href");
        const triageLink = page.getByRole("link", {name: "Triage log · triage + review.log"});
        assert.match(await triageLink.getAttribute("href"), /^\/classic-file\?schedule=demo&file=[a-f0-9]{64}$/);
        await triageLink.click();
        await page.getByRole("heading", {name: "Triage log", exact: true}).waitFor();
        assert.equal(await page.locator("pre").textContent(), fs.readFileSync(triage, "utf8"));
        assert.equal(await page.locator("pre script").count(), 0);
        await page.getByText(new RegExp(fs.statSync(triage).size + " bytes")).waitFor();
        const url = await page.getByRole("link", {name: "Download original"}).getAttribute("href");
        assert.deepEqual(await (await page.request.get(origin + url)).body(), fs.readFileSync(triage));
        assert.equal((await page.request.get(origin + url + "?log=" + encodeURIComponent(log))).status(), 400);
        await page.goto(origin + other);
        await page.locator("pre").filter({hasText: "Separate registration"}).waitFor();
        const secondUrl = await page.getByRole("link", {name: "Download original"}).getAttribute("href");
        fs.renameSync(second, second + ".saved");
        assert.equal((await page.request.get(origin + secondUrl)).status(), 404);
        fs.symlinkSync(triage, second);
        assert.equal((await page.request.get(origin + secondUrl)).status(), 403);
        await page.goto(origin + "/classic-schedule?schedule=demo&old_log=1");
        await page.getByRole("link", {name: "Schedule file", exact: true}).click();
        await page.getByRole("heading", {name: "Registered schedule", exact: true}).waitFor();
        await page.locator("pre").filter({hasText: "opencti.classic-schedule/v1"}).waitFor();

        await page.goto(matrix);
        const alpha = page.locator("tbody tr").filter({hasText: "alpha"});
        const first = alpha.locator('[data-day="fri"]');
        const rerun = await first.getByRole("link", {name: "rerun.native.log", exact: true}).getAttribute("href");
        await first.getByRole("link", {name: "Run log", exact: true}).click();
        await page.getByRole("heading", {name: "Live summary log", exact: true}).waitFor();
        const b = page.getByRole("listitem").filter({hasText: "Regression/Reference/B.c"});
        const term = b.getByRole("link", {name: "Open in Terminal", exact: true});
        assert.equal(await term.getAttribute("href"), "opencti-session://failure/" + registration);
        await b.getByRole("link", {name: "Details", exact: true}).click();
        await page.getByRole("heading", {name: "Saved Classic failure"}).waitFor();
        await page.getByRole("link", {name: "Open run log", exact: true}).click();
        await page.getByRole("heading", {name: "Live summary log", exact: true}).waitFor();

        await page.getByRole("searchbox", {name: "Find lines"}).fill("NEW COPIED RUN");
        await page.getByRole("button", {name: "Refresh preview"}).click();
        await page.locator("pre").filter({hasText: /^# New copied run\s*$/}).waitFor();
        assert.equal(await page.locator("pre").textContent(), "# New copied run\n");
        const direct = await page.getByRole("link", {name: "Download original"}).getAttribute("href");
        assert.deepEqual(await (await page.request.get(origin + direct)).body(), fs.readFileSync(log));
        await page.getByRole("link", {name: "TM output", exact: true}).click();
        await page.locator("pre").filter({hasText: "launcher output"}).waitFor();

        await page.goto(matrix);
        await alpha.getByRole("link", {name: "reference.opt", exact: true}).click();
        await page.getByRole("checkbox", {name: "Expand literal includes", exact: true}).check();
        await page.getByRole("button", {name: "Refresh preview"}).click();
        await page.locator("pre").filter({hasText: "export OPT_LEVEL=3"}).waitFor();
        const rawOptions = await page.getByRole("link", {name: "Download original"}).getAttribute("href");
        assert.deepEqual(await (await page.request.get(origin + rawOptions)).body(), fs.readFileSync(options));

        await page.goto(matrix);
        const cache = page.getByRole("columnheader").filter({hasText: "Fri"}).getByRole("link", {name: "Cache", exact: true});
        await cache.click();
        await page.getByRole("heading", {name: "Failure cache snapshot"}).waitFor();
        await page.locator("pre").filter({hasText: "fresh compiler diagnostic"}).waitFor();

        await page.goto(origin + rerun);
        await page.locator("pre").filter({hasText: "rerun output"}).waitFor();
        const endpoint = new URL(origin + rerun).searchParams.get("file");
        const api = origin + "/v1/classic-files/demo/" + endpoint;
        assert.equal((await page.request.get(api + "?path=/etc/passwd")).status(), 400);
        assert.equal((await page.request.get(origin + "/v1/classic-files/demo/" + "0".repeat(64))).status(), 404);
        fs.appendFileSync(log, "# Weekday slot reused\n");
        assert.equal((await page.request.get(api + "/download")).status(), 409);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({registered_triage_preview_and_download: true, missing_and_linked_triage_denied: true,
            native_schedule_options_log_and_tmout: true, native_details_roundtrip: true,
            native_cache_and_rerun_links: true, text_filter_source_include_and_exact_download: true,
            terminal_binding_matches_summary: true, unregistered_file_and_stale_rerun_rejected: true}));
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exitCode = 1; });

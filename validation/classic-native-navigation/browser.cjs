const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin, log, options, registration, triage, second, harness, report, summary, rerunHeader, catalog] = process.argv.slice(2);
const matrix = origin + "/classic-failures?schedule=demo&old_log=1&known_failures=1";

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(10000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/classic-schedule?schedule=demo&old_log=1");
        const schedule = page.url();
        assert.equal(await page.getByRole("link", {name: /Harness output · Regression/}).getAttribute("href"), harness);
        assert.equal(await page.getByRole("link", {name: /Build report · Regression/}).getAttribute("href"), report);
        await page.goto(origin + harness);
        await page.locator("pre").filter({hasText: "fixture statistics"}).waitFor();
        await page.getByRole("link", {name: "Build report"}).click();
        assert.equal(page.url(), origin + report);
        await page.locator("pre").filter({hasText: "independent build report"}).waitFor();
        await page.goto(schedule);
        await page.getByRole("link", {name: "Option reference"}).click();
        await page.getByText("AAA · ZZZ", {exact: true}).waitFor();
        await page.getByText("PRIVATE_VAR", {exact: true}).waitFor();
        await page.getByText("site <tag>", {exact: true}).waitFor();
        const search = page.getByRole("searchbox", {name: "Find options or results"});
        await search.fill("MY ERROR");
        await page.getByText("1 matching definitions").waitFor();
        assert.equal(await page.locator("tbody tr:visible").count(), 1);
        await page.getByRole("button", {name: "Show all"}).click();
        await page.getByText("3 matching definitions").waitFor();
        const tags = (await (await page.request.get(origin + "/v1/registries/results")).json()).data.entries;
        assert.deepEqual(tags.map(item => item.properties), ["local", "n/a"]);
        assert.equal(tags[0].description, "@message");
        await page.goto(schedule);
        await page.getByRole("link", {name: "File · dtm.log"}).click();
        await page.locator("pre").filter({hasText: "staged scheduler output"}).waitFor();
        await page.goto(schedule);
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
        assert.equal(page.url(), origin + summary);
        assert.equal(await page.locator('a[href*="/cgi-bin/"]').count(), 0);
        await page.getByRole("heading", {name: "Passes in this log"}).waitFor();
        await page.getByRole("button", {name: "Next cases"}).click();
        await page.getByRole("listitem").filter({hasText: "Regression/passed102.c"}).waitFor();
        await page.getByRole("button", {name: "Previous cases"}).click();
        const b = page.getByRole("listitem").filter({hasText: "Regression/Reference/B.c"});
        await b.getByText(/fresh compiler diagnostic/).waitFor();
        await b.getByText("Saved files and changes").click();
        await b.getByText("B.c changed 0 days before capture.").waitFor();
        await b.getByRole("link", {name: "B.c.file", exact: true}).waitFor();
        const term = b.getByRole("link", {name: "Open in Terminal", exact: true});
        assert.equal(await term.getAttribute("href"), "opencti-session://failure/" + registration);
        await b.getByRole("link", {name: "Details", exact: true}).click();
        await page.getByRole("heading", {name: "Saved Classic failure"}).waitFor();
        const bookmark = page.url();
        await page.getByRole("link", {name: "B.c.file", exact: true}).waitFor();
        const alias = page.getByRole("region", {name: "B.linked.file", exact: true});
        await alias.getByText(/Core data excluded/).waitFor();
        assert.equal(await alias.getByRole("link").count(), 0);
        const savedCore = page.getByRole("region", {name: ".B.run.12abcd/cores/core.234"});
        const coreURL = await savedCore.getByRole("link", {name: "Download"}).getAttribute("href");
        assert.deepEqual(await (await page.request.get(origin + coreURL)).body(), Buffer.from("\0owned B"));
        assert.match(await savedCore.textContent(), /SHA-256 [a-f0-9]{64}/);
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
        await page.getByRole("button", {name: "19:", exact: true}).first().click();
        await page.locator("pre").filter({hasText: /^Adding 19:/}).waitFor();
        assert.doesNotMatch(await page.locator("pre").textContent(), /next/);
        const find = page.getByRole("searchbox", {name: "Find lines"});
        await page.getByLabel("Basic regular expression").check();
        await find.fill("[");
        await page.getByRole("button", {name: "Refresh preview"}).click();
        await page.getByRole("alert").waitFor();
        await find.fill("^[CL].*19:");
        await page.getByLabel("Matching lines").fill("1");
        await page.getByRole("button", {name: "Refresh preview"}).click();
        await page.locator("pre").filter({hasText: /^Completed 19: done\s*$/}).waitFor();
        await page.getByLabel("Refresh every").selectOption("5");
        fs.appendFileSync(log + ".tmout", "Completed 19: refreshed\n");
        await page.locator("pre").filter({hasText: /^Completed 19: refreshed\s*$/}).waitFor();
        await page.getByLabel("Refresh every").selectOption("0");

        await page.goto(matrix);
        await alpha.getByRole("link", {name: "reference.opt", exact: true}).click();
        await page.getByRole("checkbox", {name: "Expand literal includes", exact: true}).check();
        await page.getByRole("button", {name: "Refresh preview"}).click();
        await page.locator("pre").filter({hasText: "export OPT_LEVEL=3"}).waitFor();
        const expanded = await page.locator("pre").textContent();
        assert.match(expanded, /NESTED=1/);
        assert.match(expanded, /Include cycle/);
        assert.equal(expanded.match(/Include unavailable/g).length, 2);
        assert.doesNotMatch(expanded, /Do not capture/);
        const rawOptions = await page.getByRole("link", {name: "Download original"}).getAttribute("href");
        assert.deepEqual(await (await page.request.get(origin + rawOptions)).body(), fs.readFileSync(options));

        await page.goto(matrix);
        const cache = page.getByRole("columnheader").filter({hasText: "Fri"}).getByRole("link", {name: "Cache", exact: true});
        await cache.click();
        await page.getByRole("heading", {name: "Failure cache snapshot"}).waitFor();
        await page.locator("pre").filter({hasText: "fresh compiler diagnostic"}).waitFor();

        await page.goto(origin + rerun);
        await page.locator("pre").filter({hasText: "rerun output"}).waitFor();
        const matrixDownload = await page.getByRole("link", {name: "Download original"}).getAttribute("href");
        await page.goto(origin + rerunHeader);
        await page.getByRole("heading", {name: "Rerun log", exact: true}).waitFor();
        assert.equal(await page.getByRole("link", {name: "Download original"}).getAttribute("href"), matrixDownload);
        const companions = [];
        for (const [label, expected] of [["Options file", "export RERUN_ONLY=1"], ["TM output", "TM output from rerun.native.out"]]) {
            await page.getByRole("link", {name: label, exact: true}).click();
            await page.locator("pre").filter({hasText: expected}).waitFor();
            const download = await page.getByRole("link", {name: "Download original"}).getAttribute("href");
            assert.equal(await (await page.request.get(origin + download)).text(), expected + "\n");
            companions.push(download);
            await page.goto(origin + rerunHeader);
        }
        const endpoint = new URL(origin + rerun).searchParams.get("file");
        const api = origin + "/v1/classic-files/demo/" + endpoint;
        assert.equal((await page.request.get(api + "?path=/etc/passwd")).status(), 400);
        assert.equal((await page.request.get(origin + "/v1/classic-files/demo/" + "0".repeat(64))).status(), 404);
        fs.appendFileSync(log, "# Weekday slot reused\n");
        const headerKey = new URL(origin + rerunHeader).searchParams.get("file");
        for (const path of [api + "/download", origin + "/v1/classic-files/demo/" + headerKey,
                            ...companions.map(href => origin + href)]) {
            assert.equal((await page.request.get(path)).status(), 409);
        }
        for (const target of [matrix, origin + summary]) {
            await page.goto(target);
            await page.getByText(/Regression\/Reference\/B.c/).first().waitFor();
            assert.equal(await page.locator('a[href^="opencti-session:"]').count(), 0);
        }
        await page.goto(bookmark);
        await page.getByRole("link", {name: "Open in Terminal"}).waitFor();
        const registrations = JSON.parse(fs.readFileSync(catalog));
        registrations.failures.push(registrations.failures[0]);
        fs.writeFileSync(catalog, JSON.stringify(registrations));
        await page.reload();
        await page.getByText(/Inspection only/).waitFor();
        assert.equal(await page.locator('a[href^="opencti-session:"]').count(), 0);
        registrations.failures.pop();
        fs.writeFileSync(catalog, JSON.stringify(registrations));
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({relocated_build_pair_and_header_links: true, site_registries_and_search: true,
            nested_option_variables_cycles_and_denials: true, summary_diagnostics_and_paginated_passes: true,
            event_regex_tail_and_refresh: true, staged_dtm_file: true, inline_saved_change_notes: true, case_cores_and_hashes_after_removal: true,
            stale_slot_and_duplicate_identity_denied: true, registered_triage_preview_and_download: true, missing_and_linked_triage_denied: true,
            native_schedule_options_log_and_tmout: true, native_details_roundtrip: true,
            rerun_producer_options_and_output_pinned: true, core_alias_has_no_download: true,
            native_cache_and_rerun_links: true, text_filter_source_include_and_exact_download: true,
            terminal_binding_matches_summary: true, unregistered_file_and_stale_rerun_rejected: true}));
    } finally {
        await browser.close();
    }
})().catch(err => { console.error(err); process.exitCode = 1; });

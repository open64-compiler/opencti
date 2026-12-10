const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [origin, classic, root, log, registration, definitions] = process.argv.slice(2);
const views = JSON.parse(definitions);

function normalize({oracle, classic, onlyKnown}) {
    const old = new DOMParser().parseFromString(oracle, "text/html");
    const table = old.querySelector('table[border="1"]');
    const modern = document.querySelector(".classic-failure-table");
    const targets = "a[href*='chk_test_errors.cgi']";
    const origin = classic + "/cgi-bin/show-failures.cgi";
    function link(anchor) {
        if (!anchor) return null;
        const url = new URL(anchor.getAttribute("href"), origin);
        return [url.pathname, [...url.searchParams].sort()];
    }
    function known(cell, stock) {
        if (!cell) return [];
        if (!stock) return [...cell.querySelectorAll("li")].map(li => ({
            name: li.querySelector(".classic-test-name").textContent.trim(),
            comment: li.querySelector("small")?.textContent.trim() ?? "",
        }));
        return [...cell.querySelectorAll("tr")].map(tr => {
            const [name, comment] = tr.cells[0]?.textContent.trim().split("\u00a0\u00a0") ?? [];
            return {name, comment: comment?.trim() ?? ""};
        }).filter(entry => entry.name?.startsWith("Regression/"));
    }
    const oldRows = [...table.tBodies[0].rows].filter(row => row.cells[0]?.querySelector('a[href*="get-options-file.cgi?file="]'));
    const newRows = [...modern.tBodies[0].rows];
    function normalizeRow(row, stock) {
        const option = link(row.cells[0].querySelector("a"));
        const cells = [...row.cells].slice(2, onlyKnown ? 2 : stock ? -1 : undefined);
        return {
            option,
            known: known(row.cells[1], stock),
            daily: cells.map(cell => [...cell.querySelectorAll(targets)].map(anchor => ({
                name: stock ? anchor.textContent.trim() : anchor.closest("li").querySelector(".classic-test-name").textContent.trim(),
                link: link(anchor),
            }))),
        };
    }
    return {expected: oldRows.map(row => normalizeRow(row, true)), observed: newRows.map(row => normalizeRow(row, false))};
}

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1500, height: 950}});
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/classic-schedule?schedule=reference");
        await page.getByRole("link", {name: "Show failures", exact: true}).click();
        await page.waitForURL("**/classic-failures?**");
        const start = origin + "/classic-failures?";
        async function open(opts) {
            await page.goto(start + new URLSearchParams({schedule: "reference", old_log: "1", known_failures: "1", ...opts}));
            await page.locator(".classic-failure-table").waitFor();
        }
        for (const [name, opts] of Object.entries(views)) {
            await open(opts);
            const oracle = fs.readFileSync(path.join(root, name + ".html"), "utf8");
            const {expected, observed} = await page.evaluate(normalize, {oracle, classic, onlyKnown: Boolean(opts.only_known_failures)});
            assert.deepEqual(observed, expected, name);
            if (opts.show_rerun === 0) {
                assert.equal(await page.getByRole("link", {name: "rerun.demo.log", exact: true}).count(), 0);
            }
        }
        await open({});
        const first = page.locator('tbody tr').filter({hasText: "alpha"}).locator('[data-day="fri"]');
        await first.getByRole("link", {name: "Open in Terminal", exact: true}).waitFor();
        assert.equal(await first.getByRole("link", {name: "Open in Terminal", exact: true}).count(), 1);
        assert.equal(await first.getByRole("link", {name: "Open in Terminal", exact: true}).getAttribute("href"),
            "opencti-session://failure/" + registration);
        assert.equal(await first.getByRole("link", {name: "Details", exact: true}).count(), 3);
        assert.equal(await first.getByRole("link", {name: "rerun.demo.log", exact: true}).count(), 1);
        assert.equal(await first.getByRole("link", {name: "Edit known", exact: true}).count(), 1);
        if (process.env.CTI_FAILURE_SCREENSHOT) await page.screenshot({path: process.env.CTI_FAILURE_SCREENSHOT});
        const report = await page.getByRole("link", {name: "Download known failures", exact: true}).getAttribute("href");
        const downloaded = await page.request.get(origin + report);
        assert.equal(downloaded.status(), 200);
        assert((await downloaded.text()).includes("CF --- Regression/Reference/B.c"));
        await page.getByLabel("Include failure codes").fill("CF");
        await page.getByRole("button", {name: "Apply filters", exact: true}).click();
        await first.getByRole("link", {name: "Details", exact: true}).nth(1).waitFor({state: "detached"});
        assert.equal(await first.getByRole("link", {name: "Details", exact: true}).count(), 1);
        await page.reload();
        assert.equal(await page.getByLabel("Include failure codes").inputValue(), "CF");

        const snapshot = path.join(root, "failures.json");
        const original = fs.readFileSync(snapshot);
        const tampered = JSON.parse(original);
        const bucket = tampered.buckets.find(item => item.view === "alpha");
        const entry = bucket.cells.fri.failures.find(item => item.test === "Regression/Reference/B.c");
        entry.type = "Obsolete cached result";
        function replaceExport(data) {
            fs.writeFileSync(snapshot + ".next", data);
            fs.renameSync(snapshot + ".next", snapshot);
        }
        replaceExport(JSON.stringify(tampered));
        await first.getByText("Cached failures differ from the current log.").waitFor({timeout: 12000});
        assert.equal(await first.getByRole("link", {name: "Open in Terminal", exact: true}).count(), 0);
        assert.equal(await first.getByRole("link", {name: "Details", exact: true}).count(), 0);
        replaceExport(original);
        await first.getByRole("link", {name: "Open in Terminal", exact: true}).waitFor({timeout: 12000});

        const mtime = fs.statSync(log).mtime;
        fs.appendFileSync(log, "\n# Reused log slot\n");
        fs.utimesSync(log, mtime, mtime);
        await first.getByRole("link", {name: "Open in Terminal", exact: true}).waitFor({state: "detached", timeout: 12000});
        assert.equal(await first.getByRole("link", {name: "Details", exact: true}).count(), 0);
        assert.equal((await page.request.get(origin + "/v1/classic-failures/reference?sched=/tmp/unknown")).status(), 400);
        assert.equal((await page.request.get(origin + "/v1/classic-failures/unregistered")).status(), 404);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({filter_profiles: Object.keys(views), classic_case_links_match: true,
            registered_terminal_uri_matches: true, stale_log_hides_debug_links: true, rerun_and_known_failure_handoffs: true,
            stale_cache_entry_blocks_debug_links: true, atomic_export_refresh_recovers_links: true,
            ascii_report: true, persisted_filter_controls: true, registered_exports_only: true}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

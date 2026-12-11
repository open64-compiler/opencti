const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [origin, classic, fixtures, activeLog] = process.argv.slice(2);

function normalize({oracle, classic}) {
    const old = new DOMParser().parseFromString(oracle, "text/html");
    const oldTable = [...old.querySelectorAll("table")].find(table => table.tHead);
    const modern = document.querySelector(".schedule-table");
    const textLines = cell => {
        const copy = cell.cloneNode(true);
        for (const br of copy.querySelectorAll("br")) br.replaceWith(" | ");
        return copy.textContent;
    };
    const count = (cell, stock) => (stock ? textLines(cell) : cell.querySelector("div")?.textContent ?? "")
        .match(/\d+\s*\/\s*\d+/)?.[0].replace(/\s/g, "") ?? null;
    const stamp = (cell, stock) => (stock ? textLines(cell) : cell.querySelector("small")?.textContent ?? "").match(/\b[A-Z][a-z]{2}\s+\d{1,2}(?![\d:])/)?.[0] ?? null;
    const times = cell => [...cell.textContent.matchAll(/\d{2}:\d{2}:\d{2}/g)].map(match => match[0]);
    const reference = link => {
        if (!link) return null;
        const url = new URL(link.getAttribute("href"), classic + "/cgi-bin/show-schedule.cgi");
        return [url.pathname, ...[...url.searchParams].sort()];
    };
    const legacy = {green: "passed", blueviolet: "failed", orange: "running"};
    const parse = (table, stock) => {
        const rows = [...table.tBodies[0].rows];
        const total = stock ? rows.pop() : table.tFoot.rows[0];
        return {
            columns: [...table.tHead.rows[0].cells].slice(1, 9).map(cell => cell.textContent.trim()),
            totals: [...total.cells].slice(1, 9).map(cell => {
                const subtotal = cell.querySelector("b, strong").textContent;
                return {count: subtotal.replace(/\s/g, ""), times: times(cell),
                    percent: cell.textContent.slice(subtotal.length).match(/\d+\.\d+\s*%/)?.[0] ?? null};
            }),
            rows: rows.map(row => ({
                option: reference(row.cells[0].querySelector("a")),
                tmout: reference(row.cells[9].querySelector("a")),
                actions: row.cells[10]?.textContent.trim() ?? null,
                cells: [...row.cells].slice(1, 9).map(cell => {
                    const marker = stock ? cell.querySelector("a font") : cell.querySelector("[data-state]");
                    if (!marker || !marker.textContent.trim()) return null;
                    const status = stock
                        ? legacy[marker.getAttribute("color").toLowerCase()] ||
                          (marker.textContent === "old_log" ? "outdated" : "setup")
                        : marker.dataset.state;
                    return {status, count: count(cell, stock), times: times(cell), stamp: stamp(cell, stock),
                        link: reference(cell.querySelector("a"))};
                }),
            })),
        };
    };
    const expected = parse(oldTable, true);
    const observed = parse(modern, false);
    for (const shape of [expected, observed]) {
        shape.columns = shape.columns.map(text => text.toLowerCase().replace(/\s/g, ""));
    }
    return {expected, observed};
}

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1360, height: 960}});
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/");
        await page.getByRole("link", {name: "Classic schedules", exact: true}).click();
        try {
            await page.locator(".schedule-table").waitFor({timeout: 7000});
        } catch (error) {
            const api = await page.request.get(origin + "/v1/classic-schedules/reference");
            throw new Error((await page.locator("body").innerText()) + "\n" + api.status() + " " + (await api.text()).slice(0, 1000)
                            + "\n" + errors.join("\n"), {cause: error});
        }
        await page.getByLabel("Run durations").check();
        await page.getByLabel("Compiler versions").check();
        await page.getByLabel("Show setup gaps").check();
        await page.locator(".schedule-table thead").getByText("gcc-13.3.0").first().waitFor();
        await page.locator('.schedule-table [data-state="setup"]').first().waitFor();
        async function compare(name) {
            const oracle = fs.readFileSync(path.join(fixtures, name + ".html"), "utf8");
            const {expected, observed} = await page.evaluate(normalize, {oracle, classic});
            assert.deepEqual(observed, expected, name);
            return observed.rows.flatMap(row => row.cells).filter(Boolean).map(item => item.status);
        }
        const datedStates = await compare("dated");
        if (process.env.CTI_SCHEDULE_SCREENSHOT) await page.screenshot({path: process.env.CTI_SCHEDULE_SCREENSHOT});
        assert(datedStates.includes("outdated") && datedStates.includes("setup") && datedStates.includes("running"));
        assert(datedStates.includes("passed") && datedStates.includes("failed"));
        assert.equal(await page.locator(".schedule-table tbody tr").first().locator("th").evaluate(
            th => getComputedStyle(th).backgroundColor), "rgb(221, 238, 255)");
        assert.equal(await page.getByRole("link", {name: "Schedule help", exact: true}).getAttribute("href"), classic.replace(/\/CTI$/, "") + "/help");
        assert((await page.getByRole("link", {name: "Start tests", exact: true}).getAttribute("href")).startsWith(classic + "/cgi-bin/start_tests.cgi?"));
        await page.goto(origin + "/classic-schedule?schedule=reference&old_log=1&show_setup=0&show_version=1&time_taken=1&actions=0&cellcolor=0");
        await page.locator(".schedule-table thead").getByText("gcc-13.3.0").first().waitFor();
        await compare("older");
        assert.equal(await page.locator(".schedule-table tbody tr").first().getAttribute("class"), null);
        await page.reload();
        await page.locator(".schedule-table").waitFor();
        assert(await page.getByLabel("Include older logs").isChecked());
        assert.equal(await page.getByLabel("Actions column").isChecked(), false);
        assert.equal((await page.request.get(origin + "/v1/classic-schedules/not-registered")).status(), 404);
        assert.equal((await page.request.get(origin + "/v1/classic-schedules/reference?sched=/tmp/unregistered.sched")).status(), 400);

        const running = page.getByRole("row").filter({hasText: "alpha"}).locator("td").nth(1);
        await running.getByText("Running", {exact: true}).waitFor();
        const modified = fs.statSync(activeLog).mtime;
        fs.appendFileSync(activeLog, "\n# TOTAL TESTS=5, PASS=5, FAIL=0\n# End Time was Thu\n");
        fs.utimesSync(activeLog, modified, modified);
        await running.getByText("Passed", {exact: true}).waitFor({timeout: 12000});
        await page.getByLabel("Schedule", {exact: true}).selectOption("second");
        await page.getByRole("heading", {name: "Second Classic schedule"}).waitFor();
        assert.equal(new URL(page.url()).searchParams.get("schedule"), "second");
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({profiles: ["dated", "older"], days: 8, rows: 2,
            states: [...new Set(datedStates)].sort(), matrix_counts_totals_times_versions_and_links_match: true,
            option_controls_and_reload: true, live_log_refresh: true, named_schedule_selection: true, registered_schedule_only: true}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

const assert = require("node:assert/strict");
const {spawnSync} = require("node:child_process");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [origin, image, sessionCLI, sessionRoot, screenshot, mode] = process.argv.slice(2);
const livePhases = mode === "phases";
const first = "Regression/Progress/a_failure.c";
const second = "Regression/Progress/b_slow.c";

async function json(response) {
    assert.equal(response.status(), 200, await response.text());
    return (await response.json()).data;
}

function phaseState(page, name, state) {
    return page.getByRole("row").filter({hasText: second}).getByRole("listitem")
        .filter({has: page.getByText(name, {exact: true})}).getByText(state, {exact: true});
}

async function selectTest(page, name) {
    const option = page.getByRole("checkbox", {name: "Select " + name, exact: true});
    if (!await option.isVisible()) {
        const nameFilter = page.getByLabel("Filter by name");
        if (!await nameFilter.isVisible()) await page.getByText("Filter tests", {exact: true}).click();
        await nameFilter.fill("Regression/Progress");
    }
    await option.check();
}

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        let page = await browser.newPage({viewport: {width: 1280, height: 800}});
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/launch");
        await page.getByLabel("Target machine").selectOption("local");
        await page.getByLabel("Compiler version").selectOption(image);
        await selectTest(page, first);
        await selectTest(page, second);

        const [posted] = await Promise.all([
            page.waitForResponse(response => response.url().endsWith("/v1/test-launch/submissions")
                && response.request().method() === "POST"),
            page.getByRole("button", {name: "Submit run"}).click(),
        ]);
        const [job] = (await json(posted)).jobs;
        assert.deepEqual(job.tests, [first, second]);
        await page.getByRole("link", {name: "View run in Run matrix"}).click();
        await page.locator(".matrix-activity").getByRole("link", {name: "Run progress", exact: true}).click();
        const progressURL = origin + "/run-progress?run=" + job.run_id;
        await page.waitForURL(progressURL);
        const progress = origin + "/v1/runs/" + job.run_id + "/progress";
        if (livePhases) {
            await phaseState(page, "Compile", "Running").waitFor({timeout: 45000});
            await page.close();
            page = await browser.newPage({viewport: {width: 1280, height: 800}});
            page.on("pageerror", error => errors.push(error.message));
            await page.goto(progressURL);
            await phaseState(page, "Compile", "Running").waitFor();
            await phaseState(page, "Run", "Running").waitFor();
            assert(await phaseState(page, "Compile", "Passed").isVisible());
        }
        const failed = page.getByRole("row").filter({hasText: first});
        const slow = page.getByRole("row").filter({hasText: second});
        await failed.getByText("DiffPgmOut", {exact: true}).waitFor({timeout: 45000});
        await slow.locator("td").first().getByText("Running", {exact: true}).waitFor();
        await page.getByText("Running · 1 of 2 attempts finished", {exact: true}).waitFor();
        if (screenshot) await page.screenshot({path: screenshot, fullPage: true});

        const active = await json(await page.request.get(progress + "?limit=1"));
        assert.equal(active.run.state, "running");
        assert.deepEqual(active.counts, {failed: 1, running: 1});
        assert.equal(active.attempts.next_offset, 1);
        const failedId = active.attempts.items[0].id;
        const attemptURL = origin + "/v1/attempts/" + failedId;
        const before = await json(await page.request.get(attemptURL + "/baseline"));
        assert(before.original.sha256);
        assert.equal((await page.request.post(attemptURL + "/session")).status(), 401);

        const [opened] = await Promise.all([
            page.waitForResponse(response => response.url() === attemptURL + "/session"
                && response.request().method() === "POST"),
            failed.getByRole("button", {name: "Open debugging session"}).click(),
        ]);
        const receipt = await json(opened);
        assert.equal(receipt.attempt_id, failedId);
        assert.equal(receipt.readiness.replay_ready, true);
        await failed.getByText("Debugging session ready.", {exact: false}).waitFor();
        await slow.locator("td").first().getByText("Running", {exact: true}).waitFor();
        const replay = spawnSync(sessionCLI, ["--state-dir", sessionRoot, "phase", receipt.session_id, "compare"],
                                 {encoding: "utf8", timeout: 8000});
        assert.equal(replay.status, 1, replay.error?.message ?? replay.stdout + replay.stderr);
        const after = await json(await page.request.get(progress));
        assert.equal(after.run.state, "running");
        assert.deepEqual(after.counts, {failed: 1, running: 1});
        assert.deepEqual(await json(await page.request.get(attemptURL + "/baseline")), before);

        await page.route(progress + "?*", route => route.fulfill({
            status: 503, contentType: "application/json", body: '{"error":{"message":"Temporary interruption"}}',
        }));
        await page.getByText("Showing the last saved view.", {exact: false}).waitFor();
        assert(await failed.getByText("DiffPgmOut").isVisible());
        await page.unroute(progress + "?*");
        await page.reload();
        await failed.getByText("DiffPgmOut").waitFor();
        if (livePhases) {
            await phaseState(page, "Compare", "Running").waitFor({timeout: 45000});
            assert(await phaseState(page, "Run", "Passed").isVisible());
        }
        await slow.locator("td").first().getByText("Passed", {exact: true}).waitFor({timeout: 45000});
        await page.getByText("Completed · 2 of 2 attempts finished", {exact: true}).waitFor();
        assert.deepEqual(await json(await page.request.get(attemptURL + "/baseline")), before);
        assert.equal((await json(await page.request.get(progress))).total, 2);
        await failed.getByRole("link", {name: "Attempt details"}).click();
        await page.waitForURL(origin + "/?run=" + job.run_id + "#attempt-" + failedId);
        await page.locator("#detail-heading").filter({hasText: first}).waitFor();
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({selected_tests: [first, second],
            active_counts_when_replayed: after.counts, replay_compare_exit: replay.status,
            unchanged_baseline_sha256: before.original.sha256, recovered_after_interruption: true,
            ...(livePhases && {observed_live_phases: ["compile", "run", "compare"], reopened_during_compile: true}),
            completed_counts: (await json(await page.request.get(progress))).counts}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

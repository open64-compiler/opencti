// Drive the shipped pages. Observe the real responses to correlate runs with the lab's store.
"use strict";

const assert = require("node:assert/strict");
const readline = require("node:readline");
const {chromium} = require("playwright-core");
const origin = process.argv[2];
const submissions = new Map();

const link = (root, name) => root.getByRole("link", {name, exact: true});
const button = (root, name) => root.getByRole("button", {name, exact: true});

async function post(page, name, path) {
    const [response] = await Promise.all([
        page.waitForResponse(r => r.url() === origin + path && r.request().method() === "POST", {timeout: 90000}),
        button(page, name).click(),
    ]);
    const body = await response.json();
    assert(response.ok(), `${name} returned ${response.status()} ${body.error?.message}`);
    return body.data;
}

async function enroll(page, {alias, ref, revision, path, destination, test}) {
    await page.goto(origin);
    await link(page, "Add tests").click();
    const git = page.locator(".git-sources");
    await git.locator("summary").first().click();
    await git.getByPlaceholder("cti_groups/Perf").waitFor();
    const repository = git.getByLabel("Repository");
    if (await repository.inputValue() !== alias) await repository.selectOption(alias);
    await git.getByLabel("Branch, tag or commit").fill(ref);
    await button(git, "Browse revision").click();
    await git.locator("fieldset").getByText(revision, {exact: true}).waitFor();
    await git.getByPlaceholder("cti_groups/Perf").fill(path);
    await git.getByPlaceholder("Perf/MyBenchmark").fill(destination);
    const review = await post(page, "Discover tests", "/v1/repositories/preview");
    assert.deepEqual(review.tests, [test]);
    assert.equal(review.revision, revision);
    const selected = git.getByRole("checkbox");
    assert(await selected.isChecked());
    assert.equal(await git.locator(".git-tree label span").evaluate(span => span.firstChild.textContent), test);
    await button(git, "Enroll selected tests").click();
    const receipt = git.getByRole("status").filter({hasText: "Enrolled 1 test"});
    await receipt.getByText(review.id, {exact: true}).waitFor();
    // Check the filtered inventory in another tab without losing the enrollment receipt.
    const inventory = await page.context().newPage();
    try {
        const href = await link(receipt, "All tests").getAttribute("href");
        await inventory.goto(origin + href);
        assert.equal(new URL(inventory.url()).searchParams.get("q"), test);
        const row = inventory.locator(`tr[data-test-id="${test}"]`);
        await link(row, "Submission options").waitFor();
    } finally {
        await inventory.close();
    }
    return review;
}

async function selectCase(page, {test, review}) {
    // A second SPEC attempt uses the same enrollment and operator plan.
    if (!submissions.has(review)) {
        await link(page.locator(".git-sources"), "Submit tests").click();
    } else {
        await page.goto(submissions.get(review));
    }
    await page.waitForURL(url => url.pathname === "/launch" && url.searchParams.get("test") === test
        && url.searchParams.get("source_review") === review);
    submissions.set(review, page.url());
    const choice = page.getByRole("checkbox", {name: "Select " + test, exact: true});
    await choice.waitFor();
    return choice;
}

async function unregistered(page, request) {
    const choice = await selectCase(page, request);
    assert(await choice.isDisabled());
    assert.match(await page.locator("#launch-intro").innerText(), /No qualified plan for enrolled Git revision/);
    return {};
}

async function start(page, {test, plan, options}) {
    await page.goto(origin);
    await link(page, "Start tests").click();
    await page.waitForURL(origin + "/classic-start");
    const schedule = page.getByRole("combobox", {name: "Schedule", exact: true});
    await schedule.selectOption("unbound");
    await page.getByText(/No site launch approval/).waitFor();
    assert(await button(page, "Preview schedule").isDisabled());
    const native = link(page, "Review native plan");
    assert.equal(await native.count(), 0);

    await schedule.selectOption("lno");
    await page.getByText(options, {exact: true}).waitFor();
    assert.equal(await native.getAttribute("href"), "/launch?classic=lno");
    assert(await button(page, "Preview schedule").isDisabled());
    await native.click();
    await page.waitForURL(origin + "/launch?classic=lno");
    await page.locator("#launch-intro").filter({hasText: "Approved plan " + plan.slice(0, 12)}).waitFor();
    assert.equal(await page.locator("#preset").inputValue(), "Classic schedule · lno");
    assert.equal(await page.locator("#count").innerText(), "1 selected");
    // Filter across catalog pages. The schedule must have selected the case itself.
    await page.locator("#search").fill(test);
    const choice = page.getByRole("checkbox", {name: "Select " + test, exact: true});
    assert(await choice.isEnabled() && await choice.isChecked());
    return {};
}

async function submit(page, request) {
    const {test, image, tag, phases, status} = request;
    if (!request.scheduled) {
        const choice = await selectCase(page, request);
        await choice.check();
    }
    assert.equal(await page.locator("#target").inputValue(), "local");
    assert.equal(await page.locator("#compiler").inputValue(), image);
    const submitted = await post(page, "Submit run", "/v1/test-launch/submissions");
    assert.equal(submitted.jobs.length, 1);
    const [job] = submitted.jobs;
    assert.deepEqual(job.tests, [test]);
    const run = job.run_id;
    await link(page, "View run in Run matrix").click();
    await page.waitForURL(url => url.pathname === "/run-matrix" && url.searchParams.get("submission") === submitted.id);
    // The launcher may still fail after committing a terminal attempt.
    const activity = page.locator(".matrix-activity:not([data-refresh])");
    await activity.waitFor({timeout: 90000});
    const passed = Number(status === "passed");
    assert(await activity.getByText(`${passed} / 1 passed`, {exact: true}).isVisible(),
        `Launcher error for ${run}: ${await activity.innerText()}`);
    const progress = "/run-progress?run=" + run;
    await activity.locator(`a[href="${progress}"]`).click();
    await page.waitForURL(origin + progress);
    const summary = page.locator(".progress-summary");
    await summary.getByText("Completed · 1 of 1 attempts finished", {exact: true}).waitFor();
    assert.equal(await summary.locator("#run-progress-label").innerText(), job.run_key);
    assert.deepEqual(await summary.locator(".progress-counts span").allTextContents(),
        ["0 queued", "0 running", `${passed} passed`, `${1 - passed} failed`]);
    const row = page.getByRole("row").filter({hasText: test});
    assert.equal(await row.locator(".progress-test").innerText(), test);
    assert.equal(await row.locator("td > .progress-status").getAttribute("data-state"), status);
    assert.equal(await row.locator(".progress-tag").innerText(), tag);
    await link(row, "Attempt details").click();
    await page.waitForURL(url => url.searchParams.get("run") === run && url.hash.startsWith("#attempt-"));
    const attempt = new URL(page.url()).hash.slice("#attempt-".length);
    const fields = page.locator("#detail-fields");
    for (const value of [test, attempt, tag]) await fields.getByText(value, {exact: true}).waitFor();
    const recipes = await page.locator("#phases li").allTextContents();
    assert.deepEqual(recipes.map(line => line.split(" · ")[0]), phases);
    await link(page.locator("#artifacts"), "observation.json").waitFor();
    const receipt = {submission: submitted.id, run_id: run, run_key: job.run_key, attempt};
    if (status === "failed") receipt.preview = await comparison(page);
    return receipt;
}

async function comparison(page) {
    const artifact = page.locator("#artifacts li").filter({has: link(page, "compare.results")});
    await button(artifact, "Preview").click();
    const preview = page.locator("#preview");
    await preview.waitFor();
    return preview.textContent();
}

async function reopen(page, request) {
    // The restored revision also has this test name. Follow the failed run in
    // the new dashboard's history, without an old tab, bookmark or server URL.
    assert.equal(page.url(), "about:blank");
    await page.goto(origin);
    const {run, label, test, attempt, diff} = request;
    const history = link(page.locator("#run-rows"), label);
    assert.equal(await history.getAttribute("href"), "/?run=" + run);
    await page.locator("#attempt-rows tr").first().waitFor();
    await history.click();
    await page.waitForURL(origin + "/?run=" + run);
    const failed = link(page.locator("#attempt-rows"), test);
    assert.equal(await failed.getAttribute("href"), "#attempt-" + attempt);
    await failed.click();
    await page.waitForURL(origin + "/?run=" + run + "#attempt-" + attempt);
    const fields = page.locator("#detail-fields");
    for (const value of [label, test, attempt, "failed", "DiffPgmOut"]) {
        await fields.getByText(value, {exact: true}).waitFor();
    }
    assert.equal(await comparison(page), diff);
    return replayFailure(page, request);
}

async function replay(page, request) {
    await page.goto(origin + "/?run=" + request.run + "#attempt-" + request.attempt);
    await page.locator("#native-rerun").waitFor();
    return replayFailure(page, request);
}

async function replayFailure(page, {attempt, revision, diff, test}) {
    await link(page, "Triage failure").click();
    await page.waitForURL(origin + "/triage?attempt=" + attempt);
    await page.getByRole("heading", {name: test, exact: true}).waitFor();
    await page.locator(".facts").getByText(revision.slice(0, 12), {exact: true}).waitFor();
    const log = page.locator(".diagnostic pre");
    if (!await log.isVisible()) await page.locator("details.diagnostic summary").click();
    assert.equal(await log.textContent(), diff);
    const result = await post(page, "Replay in a fresh workspace", `/v1/attempts/${attempt}/triage-replay`);
    const receipt = page.locator(".receipt");
    const summary = receipt.locator("summary");
    assert.match(await summary.innerText(), /Failed during run · Diagnostic matches the original/);
    await summary.click();
    assert.equal(await receipt.locator("code").innerText(), result.session_id.slice(0, 12));
    assert((await receipt.innerText()).includes(diff.trim()));
    return result;
}

async function main() {
    const browser = await chromium.launch({executablePath: process.env.CTI_CHROME_PATH, headless: true});
    try {
        const context = await browser.newContext();
        context.setDefaultTimeout(30000);
        const errors = [];
        context.on("weberror", error => errors.push(error.error().message));
        await context.route("**/*", route => new URL(route.request().url()).origin === origin
            ? route.continue() : route.abort());
        const page = await context.newPage();
        const actions = {enroll, start, submit, unregistered, replay, reopen};
        for await (const line of readline.createInterface({input: process.stdin})) {
            const request = JSON.parse(line);
            try {
                const result = await actions[request.action](page, request);
                assert.deepEqual(errors, []);
                console.log(JSON.stringify(result));
            } catch (error) {
                console.log(JSON.stringify({browser_error: error.stack || error.message}));
                process.exitCode = 1;
                break;
            }
        }
    } finally {
        process.stdin.destroy();
        await browser.close();
    }
}

main().catch(error => {
    console.error(error);
    process.exitCode = 1;
});

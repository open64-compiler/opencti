const assert = require("node:assert/strict");
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || "../../web/node_modules/playwright-core");

const [origin, perf, compiler, incomplete] = process.argv.slice(2);
const sessions = new Set();

async function post(page, button, endpoint) {
    const response = page.waitForResponse(r => r.url() === endpoint && r.request().method() === "POST", {timeout: 90000});
    await button.click();
    const result = await response;
    assert.equal(result.status(), 200, await result.text());
    const {data} = await result.json();
    assert.match(data.session_id, /^[0-9a-f]{32}$/);
    assert(!sessions.has(data.session_id), "A workspace was reused");
    sessions.add(data.session_id);
    return data;
}

async function exercise(page, id) {
    const base = origin + "/v1/attempts/" + id;
    const url = origin + "/triage?attempt=" + id;
    const failure = (await (await page.request.get(base + "/triage")).json()).data;
    const compare = id === perf;
    const phase = compare ? "run" : "compile";
    const diagnostic = compare ? "< 98\n---\n> 97" : "compiler_error.c:1:2: error: #error OPENCTI_TRIAGE_COMPILER_ERROR";

    await page.goto(origin + "/run-progress?run=" + failure.run_id);
    await page.getByRole("link", {name: "Triage failure"}).click();
    await page.waitForURL(url);
    await page.getByRole("heading", {name: failure.test, exact: true}).waitFor();
    assert.equal(await page.locator(".command pre").textContent(), failure.command);
    const facts = await page.locator(".facts").innerText();
    assert(facts.includes(failure.compiler) && facts.includes(failure.revision.slice(0, 12)) && facts.includes(phase));
    if (compare) {
        assert.deepEqual(await page.locator(".changed code").allTextContents(), ["97", "98"]);
        assert.deepEqual(await page.locator("mark").allTextContents(), ["7", "8"]);
        await page.getByText(/First difference .*line 1, column 2/).waitFor();
    } else {
        assert.equal(await page.locator(".pair").count(), 0);
        assert((await page.locator(".diagnostic pre").textContent()).includes(diagnostic));
    }
    const log = page.getByRole("link", {name: compare ? "compare.results" : "compiler_error.err", exact: true});
    const full = await page.request.get(new URL(await log.getAttribute("href"), origin).href);
    assert.equal(full.status(), 200);
    assert((await full.text()).includes(diagnostic));
    await page.setViewportSize({width: 390, height: 844});
    assert(await page.evaluate(() => document.body.scrollWidth <= innerWidth));
    await page.setViewportSize({width: 1280, height: 900});

    // No unauthenticated request or client-supplied command may start Docker.
    const endpoint = base + "/triage-replay";
    assert.equal((await page.request.post(endpoint, {data: {}})).status(), 401);
    assert.equal(await page.evaluate(async endpoint => {
        const meta = name => document.querySelector('meta[name="cti-browser-' + name + '"]').content;
        const response = await fetch(endpoint, {method: "POST", body: JSON.stringify({command: "false"}), headers: {
            Authorization: "Bearer " + meta("token"), "X-CTI-Intent": meta("intent"), "Content-Type": "application/json",
        }});
        return response.status;
    }, endpoint), 400);

    // Keep a private session open while both replays run. Its failed tree and logs
    // must still exist when the Python verifier inspects it after the browser exits.
    const terminal = await post(page, page.getByRole("button", {name: "Open in Terminal"}), base + "/session");
    assert.equal(terminal.terminal_opened, false);
    assert(terminal.attach_command.includes(terminal.session_id));
    await page.getByText(terminal.attach_command, {exact: true}).waitFor();
    const runs = [];
    for (let n = 1; n <= 2; n++) {
        const replay = await post(page, page.getByRole("button", {name: "Replay in a fresh workspace"}), endpoint);
        assert.equal(replay.outcome, "failed");
        assert.equal(replay.failure_phase, phase);
        assert.equal(replay.cleaned_up, true);
        assert.equal(replay.diagnostic_match, true, JSON.stringify(replay.phases));
        const final = replay.phases.at(-1);
        assert(final.output.includes(diagnostic));
        const receipt = page.locator(".receipt").nth(n - 1);
        await receipt.locator("summary").click();
        assert((await receipt.innerText()).includes("Diagnostic matches the original"));
        assert((await receipt.innerText()).includes(replay.session_id.slice(0, 12)));
        runs.push(replay.phases.map(p => [p.name, p.exit_code]));
    }
    assert.deepEqual(runs[0], runs[1]);
    await page.getByRole("link", {name: "Attempt details", exact: true}).click();
    await page.locator("a#triage").waitFor();
    assert.equal(await page.locator("#triage").getAttribute("href"), "/triage?attempt=" + id);
    await page.goto(origin + "/all-tests?q=" + encodeURIComponent(failure.test));
    await page.locator('a[href="/triage?attempt=' + id + '"]').first().waitFor();
    return {attempt: id, test: failure.test, compiler: failure.compiler, tag: failure.tag,
            first_difference: compare ? [failure.first_difference, failure.first_column] : null,
            replays: runs, both_diagnostics_match: true, full_log_verified: true};
}

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/sources/1/triage?attempt=" + incomplete);
        await page.getByText("Inspection only", {exact: true}).waitFor();
        const reason = await page.locator(".reason").innerText();
        assert(reason.includes("missing.env") && reason.includes("missing.compile.sh"));
        assert(await page.getByRole("button", {name: "Open in Terminal"}).isDisabled());
        assert(await page.getByRole("button", {name: "Replay in a fresh workspace"}).isDisabled());
        assert.match(await page.getByRole("link", {name: "Attempt details"}).getAttribute("href"), /^\/sources\/1\//);
        const result = {perf: await exercise(page, perf), compiler: await exercise(page, compiler),
                        inspection_only_verified: true};
        assert.deepEqual(errors, []);
        assert.equal(sessions.size, 6);
        console.log(JSON.stringify({...result, distinct_workspaces: sessions.size}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

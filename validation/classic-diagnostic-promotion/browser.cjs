const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("../../web/node_modules/playwright-core");

const [origin, state, rawCases, oldHash, actualHash, phase, diagnosticLine] = process.argv.slice(2);
const cases = JSON.parse(rawCases);
const diagnostic = "Regression/DiagnosticPromotion/negative.c";
const runtime = "Regression/DiagnosticPromotion/runtime.c";
const phaseLabel = phase === "link" ? "linker" : "compiler";
const action = name => "/v1/classic-details/demo/" + cases[name] + "/baseline-promotion";
const batchAction = "/v1/classic-details/demo/baseline-promotions";
const reviewInput = {reviewer: "Fixture Maintainer", reason: "Review the captured diagnostic and runtime output."};

async function authenticated(page, url, body) {
    return page.evaluate(async ({url, body}) => {
        const meta = name => document.querySelector(`meta[name="${name}"]`).content;
        const headers = {Authorization: "Bearer " + meta("cti-browser-token"), "X-CTI-Intent": meta("cti-browser-intent")};
        if (body !== undefined) headers["Content-Type"] = "application/json";
        const response = await fetch(url, {method: "POST", headers, body: JSON.stringify(body)});
        return {status: response.status, envelope: await response.json()};
    }, {url, body});
}

async function review(page, endpoint) {
    await page.getByLabel("Reviewer", {exact: true}).fill(reviewInput.reviewer);
    await page.getByLabel("Reason", {exact: true}).fill(reviewInput.reason);
    const [response] = await Promise.all([
        page.waitForResponse(res => res.url() === origin + endpoint && res.request().method() === "POST"),
        page.getByRole("button", {name: "Preview promotion", exact: true}).click(),
    ]);
    const {data, error} = await response.json();
    assert.equal(response.status(), 200, JSON.stringify(error));
    return data;
}

async function check() {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(15000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/classic-failure-details?schedule=demo&case=" + cases.matching);
        await page.getByText("The original log slot has changed or is unavailable.", {exact: false}).waitFor();
        const rejectedCases = [
            ["wrong-stderr", "classic_promotion_actual"],
            ["missing-stderr", "classic_promotion_actual"],
            ["wrong-compiler-exit", "classic_promotion_diagnostic_exit"],
            ["unexpected-success", "classic_promotion_evidence"],
            ["missing-compare-script", "classic_promotion_classic_comparator"],
            ["custom-compare-script", "classic_promotion_classic_comparator"],
            ["missing-meta-script", "classic_promotion_classic_comparator"],
            ["wrong-compile-guard", "classic_promotion_classic_comparator"],
            ["wrong-classic-result", "classic_promotion_classic_comparator"],
        ];
        if (phase === "link") rejectedCases.push(
            ["compile-failed", "classic_promotion_evidence"],
            ["missing-link-script", "classic_promotion_classic_comparator"],
            ["wrong-link-guard", "classic_promotion_classic_comparator"],
            ["compile-contaminated-stderr", "classic_promotion_actual"],
        );
        for (const [variant, code] of rejectedCases) {
            const rejected = await authenticated(page, action(variant), reviewInput);
            assert.equal(rejected.status, 409, JSON.stringify({variant, ...rejected}));
            assert.equal(rejected.envelope.error.code, code, JSON.stringify({variant, ...rejected}));
        }
        const empty = folder => assert.deepEqual(fs.readdirSync(path.join(state, folder)), []);
        empty("plans");
        empty("staging");
        empty("ready");

        await page.getByRole("button", {name: "Review baseline promotion", exact: true}).click();
        const single = await review(page, action("matching"));
        assert.equal(single.changes.length, 1);
        assert.equal(single.changes[0].path, "cti_groups/" + diagnostic.replace("/negative.c", "/Masters/negative.err"));
        assert.equal(single.changes[0].before.sha256, oldHash);
        assert.equal(single.changes[0].after_sha256, actualHash);
        const expectedDiagnostic = {baseline: "negative.err", exit_code: 1, ...(phase === "link" && {phase})};
        assert.deepEqual(single.promotion.diagnostic, expectedDiagnostic);
        assert.equal(single.promotion.comparison_artifact, "negative.err");
        await page.getByText("Compared " + phaseLabel + " stderr", {exact: true}).waitFor();
        await page.getByText("Expected " + phaseLabel + " exit", {exact: true}).waitFor();
        await page.getByText("+" + diagnosticLine, {exact: false}).waitFor();
        empty("staging");
        empty("ready");

        await page.getByRole("link", {name: "Review multiple baselines", exact: true}).click();
        const selected = page.getByRole("checkbox", {name: diagnostic, exact: true});
        await selected.waitFor();
        assert(await selected.isChecked());
        await page.getByRole("checkbox", {name: runtime, exact: true}).check();
        const batch = await review(page, batchAction);
        assert.equal(batch.changes.length, 2);
        const stagedDiagnostic = batch.promotion.cases.find(item => item.test === diagnostic);
        assert.deepEqual(stagedDiagnostic.diagnostic, single.promotion.diagnostic);
        assert.equal(stagedDiagnostic.candidate_sha256, actualHash);
        assert.equal(batch.promotion.cases.find(item => item.test === runtime).diagnostic, undefined);
        await page.getByText("Compared " + phaseLabel + " stderr", {exact: true}).waitFor();
        await page.getByText("+observed runtime", {exact: false}).waitFor();
        await page.getByRole("button", {name: "Stage baseline generation", exact: true}).click();
        await page.getByRole("link", {name: "Open saved generation review", exact: true}).click();
        await page.getByText("Ready to use", {exact: true}).waitFor();
        await page.getByText("Expected " + phaseLabel + " exit", {exact: true}).waitFor();
        assert.deepEqual(fs.readdirSync(path.join(state, "ready")), [batch.id + ".json"]);
        const saved = await authenticated(page, "/v1/adoption-plans/" + batch.id + "/review");
        assert.equal(saved.status, 200);
        assert.deepEqual(saved.envelope.data.promotion, batch.promotion);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({plan: batch.id, exact_stderr_previewed: true,
            wrong_or_missing_stderr_rejected: true, incorrect_exit_and_unexpected_success_rejected: true,
            changed_or_missing_classic_scripts_rejected: true, mixed_diagnostic_and_runtime_generation: true,
            ...(phase === "link" && {compile_failure_and_contaminated_diagnostic_rejected: true})}));
    } finally {
        await browser.close();
    }
}

check().catch(error => {console.error(error); process.exitCode = 1;});

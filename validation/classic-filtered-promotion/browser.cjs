const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("../../web/node_modules/playwright-core");

const [origin, state, rawCases, checkoutFilter, baselineHash, finalHash] = process.argv.slice(2);
const cases = JSON.parse(rawCases);
const promotion = name => "/v1/classic-details/demo/" + cases[name] + "/baseline-promotion";
const reviewInput = {reviewer: "Fixture Maintainer", reason: "Review the saved final filtered output."};

async function authenticated(page, url, body) {
    return page.evaluate(async ({url, body}) => {
        const meta = name => document.querySelector(`meta[name="${name}"]`).content;
        const headers = {Authorization: "Bearer " + meta("cti-browser-token"), "X-CTI-Intent": meta("cti-browser-intent")};
        if (body !== undefined) headers["Content-Type"] = "application/json";
        const res = await fetch(url, {method: "POST", headers, body: JSON.stringify(body)});
        return {status: res.status, envelope: await res.json()};
    }, {url, body});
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
        for (const [name, code] of [
            ["raw", "classic_promotion_actual"],
            ["intermediate", "classic_promotion_actual"],
            ["missing", "classic_promotion_actual"],
            ["missing-script", "classic_promotion_classic_comparator"],
            ["custom-comparator", "classic_promotion_classic_comparator"],
            ["wrong-filter-order", "classic_promotion_classic_comparator"],
            ["wrong-final-stage", "classic_promotion_classic_comparator"],
            ["native-filter-failed", "classic_promotion_evidence"],
        ]) {
            const rejected = await authenticated(page, promotion(name), reviewInput);
            assert.equal(rejected.status, 409, JSON.stringify({name, ...rejected}));
            assert.equal(rejected.envelope.error.code, code, JSON.stringify({name, ...rejected}));
        }
        const empty = folder => assert.deepEqual(fs.readdirSync(path.join(state, folder)), []);
        empty("plans");
        empty("staging");
        empty("ready");

        await page.getByRole("button", {name: "Review baseline promotion", exact: true}).click();
        await page.getByLabel("Reviewer", {exact: true}).fill(reviewInput.reviewer);
        await page.getByLabel("Reason", {exact: true}).fill(reviewInput.reason);
        const [response] = await Promise.all([
            page.waitForResponse(res => res.url() === origin + promotion("matching") && res.request().method() === "POST"),
            page.getByRole("button", {name: "Preview promotion", exact: true}).click(),
        ]);
        const {data: review, error} = await response.json();
        assert.equal(response.status(), 200, JSON.stringify(error));
        assert.equal(review.changes.length, 1);
        assert.equal(review.changes[0].before.sha256, baselineHash);
        assert.equal(review.changes[0].after_sha256, finalHash);
        assert.equal(review.promotion.comparison_artifact, "a_failure.out.filter-2");
        assert.deepEqual(review.promotion.filters.map(filter => path.basename(filter.path)),
            ["fixture-stage-one.sh", "fixture-stage-two.sh"]);
        await page.getByText("+final-filtered", {exact: false}).waitFor();
        await page.getByText("a_failure.out.filter-2", {exact: true}).waitFor();
        empty("staging");
        empty("ready");

        const originalHelper = fs.readFileSync(checkoutFilter);
        try {
            fs.appendFileSync(checkoutFilter, "\n# Modified after review\n");
            const stale = await authenticated(page, "/v1/adoption-plans/" + review.id + "/apply");
            assert.equal(stale.status, 409, JSON.stringify(stale));
            assert.equal(stale.envelope.error.code, "precondition_changed");
            empty("staging");
            empty("ready");
        } finally {
            fs.writeFileSync(checkoutFilter, originalHelper);
        }
        await page.getByRole("button", {name: "Stage baseline generation", exact: true}).click();
        await page.getByRole("link", {name: "Open saved generation review", exact: true}).click();
        await page.getByText("Ready to use", {exact: true}).waitFor();
        await page.getByText("a_failure.out.filter-2", {exact: true}).waitFor();
        const saved = await authenticated(page, "/v1/adoption-plans/" + review.id + "/review");
        assert.deepEqual(saved.envelope.data.promotion, review.promotion);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({plan: review.id, raw_intermediate_and_missing_output_rejected: true,
            unsupported_or_missing_classic_comparator_rejected: true, failed_native_filter_rejected: true,
            recipe_and_final_operand_visible_in_review: true, changed_git_helper_rejected: true}));
    } finally {
        await browser.close();
    }
}

check().catch(error => {console.error(error); process.exitCode = 1;});

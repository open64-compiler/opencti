const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("../../web/node_modules/playwright-core");

const [origin, matching, wrongMaster, wrongActual, filtered, state, sourceFile, masterFile, expectedHash, actualHash] =
    process.argv.slice(2);
const details = identifier => origin + "/classic-failure-details?schedule=demo&case=" + identifier;
const promotion = identifier => "/v1/classic-details/demo/" + identifier + "/baseline-promotion";
const reviewInput = {reviewer: "Fixture Maintainer", reason: "The new output is the reviewed expected result."};

async function authenticated(page, url, body) {
    return page.evaluate(async ({url, body}) => {
        const meta = name => document.querySelector(`meta[name="${name}"]`).content;
        const headers = {
            Authorization: "Bearer " + meta("cti-browser-token"),
            "X-CTI-Intent": meta("cti-browser-intent"),
        };
        if (body !== undefined) headers["Content-Type"] = "application/json";
        const response = await fetch(url, {method: "POST", headers, body: JSON.stringify(body)});
        return {status: response.status, data: await response.json()};
    }, {url, body});
}

async function check() {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(details(matching));
        await page.getByText("The original log slot has changed or is unavailable.", {exact: false}).waitFor();
        const unauthorized = await page.request.post(origin + promotion(matching), {data: reviewInput});
        assert.equal(unauthorized.status(), 401);
        const forged = await authenticated(page, promotion(matching), {...reviewInput, path: "cti_groups/invalid"});
        assert.equal(forged.status, 400);
        for (const identifier of [wrongMaster, wrongActual, filtered]) {
            const mismatch = await authenticated(page, promotion(identifier), reviewInput);
            assert.equal(mismatch.status, 409, JSON.stringify(mismatch));
            if (identifier === filtered) assert.equal(mismatch.data.error.code, "classic_promotion_comparator");
        }
        const originalSource = fs.readFileSync(sourceFile);
        try {
            fs.appendFileSync(sourceFile, "\n/* local source edit */\n");
            const stale = await authenticated(page, promotion(matching), reviewInput);
            assert.equal(stale.status, 409, JSON.stringify(stale));
        } finally {
            fs.writeFileSync(sourceFile, originalSource);
        }
        assert.deepEqual(fs.readdirSync(path.join(state, "staging")), []);
        assert.deepEqual(fs.readdirSync(path.join(state, "plans")), []);

        await page.getByRole("button", {name: "Review baseline promotion", exact: true}).click();
        await page.getByLabel("Reviewer", {exact: true}).fill(reviewInput.reviewer);
        await page.getByLabel("Reason", {exact: true}).fill(reviewInput.reason);
        const [reviewResponse] = await Promise.all([
            page.waitForResponse(res => res.url() === origin + promotion(matching) && res.request().method() === "POST"),
            page.getByRole("button", {name: "Preview promotion", exact: true}).click(),
        ]);
        const {data: review} = await reviewResponse.json();
        assert.equal(reviewResponse.status(), 200, JSON.stringify(review));
        assert.match(review.id, /^[a-f0-9]{64}$/);
        assert.equal(review.changes.length, 1);
        assert.equal(review.changes[0].before.sha256, expectedHash);
        assert.equal(review.changes[0].after_sha256, actualHash);
        assert.equal(review.promotion.reviewer, reviewInput.reviewer);
        assert.equal(review.promotion.reason, reviewInput.reason);
        await page.getByText("+actual", {exact: false}).waitFor();
        await page.getByText(expectedHash, {exact: true}).waitFor();
        await page.getByText(actualHash, {exact: true}).waitFor();
        assert.deepEqual(fs.readdirSync(path.join(state, "staging")), []);
        const stage = page.getByRole("button", {name: "Stage baseline generation", exact: true});
        const reason = page.getByLabel("Reason", {exact: true});
        await reason.fill("Edited after review.");
        assert(await stage.isDisabled());
        await reason.fill(reviewInput.reason);

        const originalMaster = fs.readFileSync(masterFile);
        try {
            fs.appendFileSync(masterFile, "local edit after preview\n");
            const stale = await authenticated(page, "/v1/adoption-plans/" + review.id + "/apply");
            assert.equal(stale.status, 409, JSON.stringify(stale));
            assert.deepEqual(fs.readdirSync(path.join(state, "staging")), []);
        } finally {
            fs.writeFileSync(masterFile, originalMaster);
        }
        await stage.click();
        await page.getByRole("link", {name: /open.*generation|open.*review/i}).click();
        await page.getByText("Ready to use", {exact: true}).waitFor();
        assert.equal(new URL(page.url()).hash, "#" + review.id);
        await page.reload();
        await page.getByText("Ready to use", {exact: true}).waitFor();
        const saved = await authenticated(page, "/v1/adoption-plans/" + review.id + "/review");
        assert.equal(saved.status, 200);
        assert.deepEqual(saved.data.data.promotion, review.promotion);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({plan: review.id, preview_required: true,
            authorization_and_server_derived_path_required: true, different_master_and_actual_blocked: true,
            raw_output_of_filtered_comparison_blocked: true,
            stale_source_and_edited_baseline_blocked: true, reviewed_generation_reopened: true,
            reviewer_and_reason_preserved: true, changed_reason_cannot_stage_stale_review: true}));
    } finally {
        await browser.close();
    }
}

check().catch(error => {console.error(error); process.exitCode = 1;});

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("../../web/node_modules/playwright-core");

const [origin, state, checkout, rawCases] = process.argv.slice(2);
const cohorts = JSON.parse(rawCases);
const [first, second, invalid] = Object.keys(cohorts.primary);
const selected = [first, second].map(name => cohorts.primary[name]);
const route = "/v1/classic-details/demo/baseline-promotions";
const metadata = {reviewer: "Fixture Maintainer", reason: "Verify both reviewed output baselines."};

async function authenticated(page, url, body) {
    return page.evaluate(async ({url, body}) => {
        const meta = name => document.querySelector(`meta[name="${name}"]`).content;
        const headers = {
            Authorization: "Bearer " + meta("cti-browser-token"),
            "X-CTI-Intent": meta("cti-browser-intent"),
        };
        if (body !== undefined) headers["Content-Type"] = "application/json";
        const response = await fetch(url, {method: "POST", headers, body: JSON.stringify(body)});
        return {status: response.status, envelope: await response.json()};
    }, {url, body});
}

async function check() {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(15000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/classic-failure-details?schedule=demo&case=" + selected[0]);
        await page.getByRole("link", {name: "Review multiple baselines", exact: true}).click();
        const preselected = page.getByRole("checkbox", {name: first, exact: true});
        await preselected.waitFor();
        assert(await preselected.isChecked());

        await page.goto(origin + "/classic-failures?schedule=demo");
        const listing = await page.request.get(origin + route);
        assert.equal(listing.status(), 200);
        const {data: {runs}} = await listing.json();
        assert.equal(runs.length, 1, "Only the original run with at least two saved cases is offered");
        assert.deepEqual(runs[0].cases.map(item => item.test), [first, second, invalid]);
        const request = {...metadata, cases: selected};
        assert.equal((await page.request.post(origin + route, {data: request})).status(), 401);
        for (const [invalidCase, status] of [
            [{...request, cases: [...selected, cohorts.primary[invalid]]}, 409],
            [{...request, cases: [selected[1], cohorts.other[first]]}, 409],
            [{...request, cases: [selected[0], selected[0]]}, 400],
            [{...request, path: "cti_groups/Regression/Other/Masters/arbitrary.out"}, 400],
        ]) {
            const rejected = await authenticated(page, route, invalidCase);
            assert.equal(rejected.status, status, JSON.stringify(rejected));
        }
        const empty = folder => assert.deepEqual(fs.readdirSync(path.join(state, folder)), []);
        empty("plans");
        empty("staging");
        empty("ready");

        await page.getByRole("button", {name: "Review baseline promotions", exact: true}).click();
        const savedRun = page.getByRole("combobox", {name: /Saved run/});
        await savedRun.selectOption(runs[0].id);
        for (const name of [first, second]) {
            await page.getByRole("checkbox", {name, exact: false}).check();
        }
        await page.getByLabel("Reviewer", {exact: true}).fill(metadata.reviewer);
        await page.getByLabel("Reason", {exact: true}).fill(metadata.reason);
        // Refresh the report while a review is open. The matrix and the review
        // must keep independent identities, with just one live draft.
        await Promise.all([
            page.waitForResponse(res => res.url().startsWith(origin + "/v1/classic-failures/demo?")),
            page.getByRole("button", {name: "Apply filters", exact: true}).click(),
        ]);
        assert.equal(await page.getByRole("region", {name: "Multiple baseline promotion"}).count(), 1);
        assert.equal(await page.getByLabel("Reviewer", {exact: true}).inputValue(), metadata.reviewer);
        const [response] = await Promise.all([
            page.waitForResponse(res => res.url() === origin + route && res.request().method() === "POST"),
            page.getByRole("button", {name: "Preview promotion", exact: true}).click(),
        ]);
        const {data: review} = await response.json();
        assert.equal(response.status(), 200, JSON.stringify(review));
        assert.deepEqual(review.changes.map(row => row.path), [
            "cti_groups/Regression/BatchA/Masters/a.out", "cti_groups/Regression/BatchB/Masters/b.out"]);
        assert.deepEqual(review.promotion.cases.map(item => item.test).sort(), [first, second]);
        assert.equal(review.promotion.reviewer, metadata.reviewer);
        assert.equal(review.promotion.reason, metadata.reason);
        await page.getByText("+observed a", {exact: false}).waitFor();
        await page.getByText("+observed b", {exact: false}).waitFor();
        const stage = page.getByRole("button", {name: "Stage baseline generation", exact: true});
        const secondSelection = page.getByRole("checkbox", {name: second, exact: true});
        await secondSelection.uncheck();
        assert(await stage.isDisabled());
        await secondSelection.check();
        empty("staging");
        empty("ready");
        const reversed = await authenticated(page, route, {...request, cases: [...selected].reverse()});
        assert.equal(reversed.status, 200, JSON.stringify(reversed));
        assert.equal(reversed.envelope.data.id, review.id);

        const editedSource = path.join(checkout, "cti_groups/Regression/BatchB/Src/b.c");
        const original = fs.readFileSync(editedSource);
        try {
            fs.appendFileSync(editedSource, "\n/* Edited after review */\n");
            const stale = await authenticated(page, "/v1/adoption-plans/" + review.id + "/apply");
            assert.equal(stale.status, 409, JSON.stringify(stale));
            empty("staging");
            empty("ready");
        } finally {
            fs.writeFileSync(editedSource, original);
        }
        await stage.click();
        await page.getByRole("alert").getByText("Simulated interruption while staging.", {exact: true}).waitFor();
        const staged = path.join(state, "staging", review.id);
        const both = review.changes.map(row => fs.readFileSync(path.join(staged, row.path), "utf8"));
        assert.deepEqual(both, ["observed a\n", "original b\n"]);
        empty("ready");

        await page.getByRole("link", {name: /open.*generation|open.*review/i}).click();
        await page.getByText("Staging incomplete", {exact: true}).waitFor();
        await page.getByRole("button", {name: "Resume staging", exact: true}).click();
        await page.getByText("Ready to use", {exact: true}).waitFor();
        assert.deepEqual(fs.readdirSync(path.join(state, "ready")), [review.id + ".json"]);
        await page.reload();
        await page.getByText("Ready to use", {exact: true}).waitFor();
        const saved = await authenticated(page, "/v1/adoption-plans/" + review.id + "/review");
        assert.deepEqual(saved.envelope.data.promotion, review.promotion);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({plan: review.id, duplicate_mixed_and_invalid_selections_blocked: true,
            reviewed_selection_is_order_independent: true, changed_source_in_second_case_blocked_staging: true,
            missing_ready_reference_after_interruption: true, retry_published_one_complete_generation: true,
            durable_multi_case_review_reopened: true, changed_selection_requires_review: true,
            details_handoff_preselects_saved_case: true}));
    } finally {
        await browser.close();
    }
}

check().catch(error => {console.error(error); process.exitCode = 1;});

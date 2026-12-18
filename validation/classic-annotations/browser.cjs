const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin, root, cases, registration] = process.argv.slice(2);
const expected = JSON.parse(fs.readFileSync(path.join(root, "expected.json")));
const saved = path.join(root, "state", "classic-annotations", "target.json");
const endpoint = origin + "/v1/classic-annotations/target";
const evidence = [];

function check(name) {
    const state = JSON.parse(fs.readFileSync(saved));
    const actual = state.annotations.map(item => [
        path.relative(cases, item.log), item.test, item.type, item.has_message ? item.message : null, item.comment, item.date,
    ]);
    assert.deepEqual(actual, expected[name], name);
    evidence.push(name);
}

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
        page.setDefaultTimeout(10000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(origin + "/classic-failures?schedule=target&known_failures=1&old_log=1");
        const cell = page.locator("tbody tr").filter({hasText: "alpha"}).locator('[data-day="fri"]');
        await cell.getByRole("link", {name: "Edit known", exact: true}).click();
        await page.waitForURL("**/classic-known-failures?**");
        const bucket = new URL(page.url()).searchParams.get("bucket");
        assert.match(bucket, /^[a-f0-9]{64}$/);
        const scope = "?bucket=" + bucket + "&day=fri";
        const details = page.getByRole("link", {name: "Details", exact: true});
        await details.first().waitFor();
        assert.equal(await details.count(), 3);
        assert.equal(await page.getByRole("link", {name: "Open in Terminal", exact: true}).getAttribute("href"),
            "opencti-session://failure/" + registration);
        assert.equal(await page.getByLabel("Reference day").inputValue(), "fri");
        const filtered = (await (await page.request.get(endpoint + scope + "&filterin=CF")).json()).data;
        assert.deepEqual(filtered.daily.map(item => item.code), ["CF"]);
        const auth = {
            Authorization: "Bearer " + await page.locator('meta[name="cti-browser-token"]').getAttribute("content"),
            "X-CTI-Intent": await page.locator('meta[name="cti-browser-intent"]').getAttribute("content"),
            Origin: origin,
        };

        async function apply(name, preview, label = "Apply changes") {
            await page.getByRole("button", {name: preview, exact: true}).click();
            await page.getByRole("heading", {name: "Review changes"}).waitFor();
            if (name === "import" && process.env.CTI_ANNOTATION_SCREENSHOT) {
                await page.screenshot({path: process.env.CTI_ANNOTATION_SCREENSHOT, fullPage: true});
            }
            await page.getByRole("button", {name: label, exact: true}).click();
            await page.getByRole("status").filter({hasText: "Revision " + (evidence.length + 1) + "."}).waitFor();
            await page.getByText("Annotation revision " + (evidence.length + 1), {exact: true}).waitFor();
            check(name);
        }
        const name = letter => "Regression/Reference/" + letter + ".c";
        const comment = letter => page.getByLabel("Comment for " + name(letter), {exact: true});
        const remove = (letter, bucket = "reference.opt / alpha") =>
            page.getByRole("checkbox", {name: "Remove " + name(letter) + " from " + bucket, exact: true});
        async function annotate(letter, text, mode, pattern, requirement) {
            await comment(letter).fill(text);
            await page.getByLabel("Add mode").selectOption(mode);
            if (pattern) await page.getByRole("textbox", {name: "Diagnostic pattern", exact: true}).fill(pattern);
            await apply(requirement, "Preview add");
        }
        async function removeWithMode(letter, mode, requirement) {
            await remove(letter).check();
            await page.getByLabel("Delete mode").selectOption(mode);
            await apply(requirement, "Preview delete");
        }

        const initial = (await (await page.request.get(endpoint + scope)).json()).data;
        const selected = initial.known.find(item => item.test === name("B")).id;
        const priorDelete = {operation: "delete", mode: "selected", selected: [selected]};
        assert.equal((await page.request.post(endpoint + "/preview" + scope, {data: priorDelete})).status(), 401);
        assert.equal((await page.request.post(endpoint + "/preview" + scope, {data: priorDelete,
            headers: {...auth, Origin: "https://different.example.test"}})).status(), 403);
        const stale = await page.request.post(endpoint + "/preview" + scope, {data: priorDelete, headers: auth});
        assert.equal(stale.status(), 200);
        assert.equal(fs.existsSync(saved), false);
        const originalReview = (await stale.json()).data.review;

        await annotate("C", "One failure", "selected", "", "selected_add");
        assert.equal((await page.request.post(endpoint + "/apply" + scope, {headers: auth,
            data: {...priorDelete, review: originalReview}})).status(), 409);
        const daily = (await (await page.request.get(endpoint + scope)).json()).data.daily;
        const c = daily.find(item => item.test === name("C"));
        assert(c.known);
        const staleChoice = {operation: "add", mode: "selected", comments: {[c.id]: "Stale log"}, pattern: ""};
        const newReview = (await (await page.request.post(endpoint + "/preview" + scope, {headers: auth, data: staleChoice})).json()).data.review;
        const log = path.join(cases, "alpha", "fri", "summary.log");
        const stat = fs.statSync(log);
        const old = fs.readFileSync(log);
        try {
            fs.appendFileSync(log, "\n# Simulated weekday slot reuse\n");
            assert.equal((await page.request.post(endpoint + "/apply" + scope, {headers: auth,
                data: {...staleChoice, review: newReview}})).status(), 409);
        } finally {
            fs.writeFileSync(log, old);
            fs.utimesSync(log, stat.atime, stat.mtime);
        }
        const invalidPattern = await page.request.post(endpoint + "/preview" + scope, {headers: auth,
            data: {...staleChoice, mode: "pattern", pattern: "["}});
        assert.equal(invalidPattern.status(), 400);

        await annotate("B", "Shared diagnostic", "same_message", "", "same_message_add");
        await removeWithMode("B", "same_message", "same_message_delete");
        await annotate("D", "Pattern match", "pattern", "^< actual", "pattern_add");
        await removeWithMode("D", "same_comment", "same_comment_delete");
        await annotate("C", "Sample without diagnostic", "pattern", "no core dump", "missing_diagnostic_add");
        await removeWithMode("C", "selected", "selected_delete");

        await page.getByRole("combobox", {name: "Bucket", exact: true}).selectOption("");
        await page.getByRole("button", {name: "Load scope"}).click();
        await page.getByLabel("Shared comment").fill("Shared note");
        await page.getByRole("checkbox", {name: "Add " + name("B") + " from reference.opt / alpha", exact: true}).check();
        await page.getByRole("checkbox", {name: "Add " + name("B") + " from second.opt / beta", exact: true}).check();
        await apply("bulk_add", "Preview add");
        await remove("B").check();
        await apply("bulk_delete", "Preview delete");

        await page.goto(origin + "/classic-failures?schedule=target&known_failures=1&old_log=1");
        await page.getByRole("link", {name: "Import known failures", exact: true}).click();
        await page.getByRole("heading", {name: "Import known failures", exact: true}).waitFor();
        await page.getByLabel("Source schedule").selectOption("source");
        await apply("import", "Preview import", "Replace destination annotations");
        const backup = JSON.parse(fs.readFileSync(saved.replace(/\.json$/, ".before-import.json")));
        assert.equal(backup.revision, evidence.length - 1);
        assert.deepEqual(backup.annotations.map(item => [
            path.relative(cases, item.log), item.test, item.type, item.has_message ? item.message : null, item.comment, item.date,
        ]), expected.bulk_delete);
        await page.getByRole("link", {name: "Back to failures", exact: true}).click();
        await page.locator(".classic-failure-table").getByText("Imported annotation", {exact: true}).waitFor();
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({
            matched_classic_writes: evidence, preview_and_apply_required: true, stale_preview_rejected: true,
            stale_failure_log_rejected: true, invalid_regex_rejected: true, unauthenticated_and_cross_origin_rejected: true,
            debug_link_identity_preserved: true, failure_matrix_reflects_local_annotations: true,
            import_preserves_prior_destination: true, editor_code_filter: true,
        }));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("../../web/node_modules/playwright-core");

const [origin, root, classic, log, work, source, primary, application, registration] = process.argv.slice(2);
const web = id => origin + "/classic-failure-details?schedule=demo&case=" + id;
const api = id => origin + "/v1/classic-details/demo/" + id;
const run = origin + "/classic-failures?schedule=demo&old_log=1";
const saved = id => JSON.parse(fs.readFileSync(path.join(root, "archive", "cases", id + ".json")));
const options = path.join(source, "reference.opt");

function classicFiles(html) {
    const oracle = new DOMParser().parseFromString(html, "text/html");
    const first = oracle.querySelector("pre");
    const artifacts = [...first.querySelectorAll('a[href^="#"]')].map(anchor => anchor.hash.slice(1));
    const fields = first.innerText || first.textContent;
    return {artifacts, fields, detailText: oracle.body.textContent};
}

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
        page.setDefaultTimeout(10000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(run);
        const alpha = page.locator("tbody tr").filter({hasText: "alpha"}).locator('[data-day="fri"]');
        const testDetails = letter => alpha.locator("li").filter({hasText: "Regression/Reference/" + letter + ".c"})
            .getByRole("link", {name: "Details", exact: true});
        await testDetails("B").waitFor();
        const editorHref = await alpha.getByRole("link", {name: "Edit known", exact: true}).getAttribute("href");
        assert.equal(await testDetails("B").getAttribute("href"), web(primary).slice(origin.length));
        assert((await testDetails("C").getAttribute("href")).startsWith(classic + "/cgi-bin/chk_test_errors.cgi"));
        await testDetails("B").click();
        await page.waitForURL(web(primary));
        const artifactPanel = name => page.locator("section.classic-file").filter({
            has: page.getByRole("heading", {name, exact: true}),
        });
        const reopen = () => page.getByRole("link", {name: "Open in Terminal", exact: true});
        await reopen().waitFor();
        assert.equal(await reopen().getAttribute("href"), "opencti-session://failure/" + registration);
        const oldLink = new URL(await page.getByRole("link", {name: "Open Classic details"}).getAttribute("href"));
        assert.equal(oldLink.pathname, "/CTI/cgi-bin/chk_test_errors.cgi");
        assert.equal(oldLink.searchParams.get("log"), log);
        assert.equal(oldLink.searchParams.get("arg"), "Regression/Reference/B.c");
        const liveLog = new URL(await page.getByRole("link", {name: "Open Classic run log"}).getAttribute("href"));
        assert.equal(liveLog.pathname, "/CTI/cgi-bin/get-log-file.cgi");
        assert.equal(liveLog.searchParams.get("log"), log);

        async function parity(id, caseName, directory, host, core) {
            await page.goto(web(id));
            await page.getByRole("heading", {name: "Regression/Reference/" + caseName, exact: true}).waitFor();
            const oracle = await page.evaluate(classicFiles, fs.readFileSync(path.join(root, caseName + ".html"), "utf8"));
            const manifest = saved(id);
            const visible = await page.getByRole("navigation", {name: "Saved files"}).getByRole("link").allTextContents();
            const shown = visible.filter(name => !["summary.log", "reference.opt", "B.unsafe.log", "B.large.log"].includes(name));
            assert.deepEqual(shown.sort(), oracle.artifacts.sort(), caseName);
            const metadata = await page.locator(".classic-metadata").textContent();
            for (const expected of [log, directory, options, host, core, "None"]) {
                assert(oracle.fields.includes(expected), "Classic page missing " + expected);
                assert(metadata.includes(expected), "React page missing " + expected);
            }
            return {manifest, oracle};
        }
        const {manifest, oracle} = await parity(primary, "B.c", path.join(work, "Regression/Reference"), "fixture-worker", "B.core");
        assert(oracle.detailText.includes("file truncated"));
        assert(oracle.detailText.includes("preserved compile failure"));
        const nav = page.getByRole("navigation", {name: "Saved files"});
        await nav.getByRole("link", {name: "B.compile.log", exact: true}).click();
        await page.waitForURL(url => url.hash === "#B.compile.log");
        const compile = artifactPanel("B.compile.log");
        await compile.getByText("Preview shortened. Download the full file.").waitFor();
        assert((await compile.locator("pre").first().textContent()).includes("line 0000"));
        assert((await compile.locator("pre").last().textContent()).includes("line 1199"));
        assert(!(await compile.locator("pre").allTextContents()).join("").includes("line 0599"));
        const compileDownload = await compile.getByRole("link", {name: "Download"}).getAttribute("href");
        const downloaded = await page.request.get(origin + compileDownload);
        assert.equal(downloaded.status(), 200);
        assert.match(downloaded.headers()["content-disposition"], /filename\*=UTF-8''B\.compile\.log/);
        assert.deepEqual(await downloaded.body(), fs.readFileSync(path.join(work, "Regression/Reference/B.compile.log")));

        await nav.getByRole("link", {name: "B.diagnostic", exact: true}).click();
        await artifactPanel("B.diagnostic").getByText("literal <script>Never execute</script>").waitFor();
        assert.equal(await artifactPanel("B.diagnostic").locator("script").count(), 0);
        assert.equal(await artifactPanel("B.diagnostic.master").getByRole("link", {name: "Download"}).count(), 0);
        await artifactPanel("B.diagnostic.master").getByText("Missing at capture").waitFor();
        await artifactPanel("B.unsafe.log").getByText("Outside the configured capture roots").waitFor();
        assert.equal(await artifactPanel("B.unsafe.log").getByRole("link").count(), 0);
        await artifactPanel("B.large.log").getByText("Exceeded the 16 MiB capture limit").waitFor();
        assert.equal(await artifactPanel("B.large.log").getByRole("link").count(), 0);
        await nav.getByRole("link", {name: "B.remote_run", exact: true}).click();
        await artifactPanel("B.remote_run").getByText("Binary file. Download to inspect the saved bytes.").waitFor();

        await parity(application, "D.c", path.join(work, "Regression/Reference/D.c"), "fixture-application-worker", "nested/core");
        assert.equal(await reopen().count(), 0);

        await page.goto(origin + editorHref);
        const editorRow = page.getByRole("row").filter({hasText: "Regression/Reference/B.c"}).filter({
            has: page.getByRole("link", {name: "Details", exact: true}),
        });
        const editorLink = editorRow.getByRole("link", {name: "Details", exact: true});
        await editorLink.waitFor();
        assert.equal(await editorLink.getAttribute("href"), web(primary).slice(origin.length));

        // An existing bookmark remains bound to saved bytes when the work tree disappears
        // and the scheduler's original log name is used for another run.
        fs.renameSync(work, work + ".moved");
        fs.renameSync(source, source + ".moved");
        fs.appendFileSync(log, "\nReused weekday slot\n");
        await page.goto(web(primary) + "#B.c");
        await page.getByText("The original log slot has changed or is unavailable. This page shows the saved copy.").waitFor();
        await artifactPanel("B.c").getByText("#error preserved compile failure").waitFor();
        assert.equal(await page.getByRole("link", {name: "Open Classic details"}).count(), 0);
        assert.equal(await page.getByRole("link", {name: "Open Classic run log"}).count(), 0);
        assert.equal(await reopen().getAttribute("href"), "opencti-session://failure/" + registration);
        const summary = await artifactPanel("summary.log").getByRole("link", {name: "Download"}).getAttribute("href");
        assert(!(await (await page.request.get(origin + summary)).text()).includes("Reused weekday slot"));

        const object = manifest.artifacts.find(item => item.name === "B.trace").object;
        fs.writeFileSync(path.join(root, "archive", "objects", object), "corrupt");
        await nav.getByRole("link", {name: "B.trace", exact: true}).click();
        await artifactPanel("B.trace").getByRole("alert").filter({hasText: "fails its integrity check"}).waitFor();
        assert.equal((await page.request.get(api(primary) + "?path=/etc/passwd")).status(), 400);
        assert.equal((await page.request.get(api("0".repeat(64)))).status(), 404);
        assert.equal((await page.request.get(api(primary) + "/artifacts/999/download")).status(), 404);
        assert.equal((await page.request.post(api(primary), {data: {path: "file"}})).status(), 405);
        assert.deepEqual(errors, []);
        console.log(JSON.stringify({classic_profiles: ["regression", "application_directory"],
            artifact_inventory_and_metadata_match: true, matrix_and_editor_details_links: true, uncaptured_case_uses_classic: true,
            terminal_uri_matches: true, anchored_previews_and_full_download: true, binary_and_missing_artifacts: true,
            oversized_and_outside_root_artifacts_withheld: true, saved_after_workspace_relocation_and_log_reuse: true,
            corrupt_archive_object_rejected: true, opaque_read_only_routes: true}));
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

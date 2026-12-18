const assert = require("node:assert/strict");
const {chromium} = require("../../web/node_modules/playwright-core");
const links = JSON.parse(process.argv[2]);
const terminal = process.argv[3];
const origin = new URL(links.report).origin;
const api = origin + "/v1/classic-failures/demo";
(async () => {
    const browser = await chromium.launch({executablePath: process.env.CTI_CHROME_PATH, headless: true});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(10000);
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        page.on("request", req => {if (!req.url().startsWith(origin + "/")) errors.push(req.url());});
        const link = name => page.getByRole("link", {name, exact: true});
        const button = name => page.getByRole("button", {name, exact: true});
        await page.goto(links.matrix);
        await link("Show failures").click();
        await link("Show schedule").click();
        await link("Show failures").waitFor();
        assert.equal(new URL(page.url()).searchParams.get("old_log"), "1");
        await page.goto(links.report);
        assert.equal(await link("Open in Terminal").first().getAttribute("href"), terminal);
        await page.locator('[data-day="fri"]').first().getByRole("link", {name:"Edit known"}).click();
        await link("Back to failures").waitFor();
        assert.equal(await page.getByLabel("Include failure codes").inputValue(), "CF");
        await page.reload();
        await link("Back to failures").click();
        await link("Show schedule").waitFor();
        assert.equal(await page.getByLabel("Include buckets").inputValue(), "alpha");
        assert.equal(await page.getByLabel("Include failure codes").inputValue(), "CF");
        await page.goto(links.edit);
        await link("Back to failures").waitFor();
        assert.equal(await page.getByLabel("Reference day").inputValue(), "fri");
        assert.equal(await page.getByLabel("Bucket", {exact:true}).inputValue(), "0");
        assert.equal(await page.getByLabel("Include failure codes").inputValue(), "CF");
        await link("Back to failures").click();
        await link("Show schedule").waitFor();
        assert.equal(await page.getByLabel("Include failure codes").inputValue(), "CF");
        const edit = new URL(links.edit);
        edit.searchParams.delete("filterin");
        await page.goto(edit.href);
        await page.getByLabel("Comment for Regression/Reference/C.c", {exact: true}).fill("Review after refresh");
        await button("Preview add").click();
        await button("Apply changes").click();
        await page.getByText("Annotation revision 1", {exact: true}).waitFor();
        await page.goto(links.bulk);
        await link("Back to failures").waitFor();
        assert.equal(await page.getByLabel("Bucket", {exact:true}).inputValue(), "");
        assert.equal(await page.getByLabel("Reference day").inputValue(), "fri");
        await page.goto(links.import);
        assert.equal(await button("Import from schedule").getAttribute("aria-pressed"), "true");
        assert.match(await (await page.request.get(links.ascii)).text(), /reference\.opt/);
        await page.goto(links.refresh);
        await page.getByText(/Select Refresh for FRI/).waitFor();
        assert.equal(await link("rerun.p2.log").count(), 0);
        const targets = await page.locator("a").evaluateAll(items => items.map(item => item.href));
        assert(!targets.some(url => /\/(show-schedule|show-failures|update_cache|update_(all_)?known_failures)\.cgi/.test(url)));
        const auth = {
            Authorization: "Bearer " + await page.locator('meta[name="cti-browser-token"]').getAttribute("content"),
            "X-CTI-Intent": await page.locator('meta[name="cti-browser-intent"]').getAttribute("content"),
            Origin: origin,
        };
        const snapshot = async () => (await (await page.request.get(api)).json()).data.refresh_revision;
        const revision = await snapshot();
        const refresh = api + "/refresh";
        const body = {day:"fri", force:false, revision};
        const send = async (data, headers = auth, url = refresh) =>
            (await page.request.post(url, {data, headers})).status();
        assert.equal((await page.request.get(refresh)).status(), 405);
        assert.equal(await send(body, {}), 401);
        assert.equal(await send(body, {...auth, Origin: "https://other.invalid"}), 403);
        assert.equal(await send({...body, file: "/unregistered"}), 400);
        assert.equal(await send({...body, day: "../"}), 400);
        assert.equal(await send({...body, force: "1"}), 400);
        assert.equal(await send(body, auth, refresh + "?day=thu"), 400);
        assert.equal(await send(body), 409);
        assert.equal(await snapshot(), revision);
        assert.equal(await send({...body, day:"thu"}), 200);
        await button("Refresh including older logs · FRI").click();
        await page.getByText(/FRI refreshed/).waitFor();
        await link("rerun.p2.log").waitFor();
        const report = (await (await page.request.get(api + "?old_log=1")).json()).data;
        const cache = new URL(report.columns.find(col => col.day === "fri").cache, origin);
        const key = cache.searchParams.get("file");
        const daily = await (await page.request.get(origin + "/v1/classic-files/demo/" + key + "/download")).json();
        assert(daily[0].failures.find(item => item.test === "Regression/Reference/C.c").known);
        assert(daily[0].reruns.some(file => file.endsWith("rerun.p2.log")));
        assert.equal(await send({...body, force:true}), 409);
        await link("rerun.p2.log").click();
        await page.getByText("Independent P2 rerun", {exact:true}).waitFor();
        await page.goto(origin + "/classic-failures?schedule=unknown");
        await page.getByText(/not registered/).waitFor();
        assert.equal(await link("Edit known failures").count(), 0);
        assert.deepEqual(errors, []);
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});

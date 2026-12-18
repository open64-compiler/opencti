const assert = require("node:assert/strict");
const {chromium} = require("../../web/node_modules/playwright-core");
const [origin, id, test, linked] = process.argv.slice(2);

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(12000);
        if (id === "create") {
            await page.goto(origin);
            await page.getByRole("link", {name: "Add tests", exact: true}).click();
            const fallback = page.getByRole("link", {name: /Classic Add tests/});
            assert.equal(await fallback.getAttribute("href"), "https://classic.example.test/cgi-bin/addtest.cgi");
            const routes = origin + "/v1/adoption-plans";
            for (const suffix of ["/units", "/regression"]) {
                assert.equal((await page.request.post(routes + suffix)).status(), 401);
                assert.equal((await page.request.get(routes + suffix)).status(), 405);
            }
            await page.locator('option[value="Regression/Existing"]').waitFor({state: "attached"});
            await page.getByLabel("Unit", {exact: true}).fill("Regression/Hello");
            const upload = (name, text) => ({name, mimeType: "text/plain", buffer: Buffer.from(text)});
            await page.getByLabel("Source files").setInputFiles(upload("hello.c",
                '#include <stdio.h>\nint main(void){puts("Hello, OpenCTI!");return 0;}\n' + "/* padding */\n".repeat(450)));
            await page.getByLabel("Output masters").setInputFiles(upload("hello.out", "Hello, OpenCTI!\n"));
            await page.getByText("Test settings", {exact: true}).click();
            await page.getByRole("button", {name: "Add option"}).click();
            await page.getByRole("combobox", {name: "Option 1", exact: true}).selectOption("OPT_LEVEL");
            await page.getByLabel("Value 1").fill("0");
            await page.getByText("Author and comment", {exact: true}).click();
            await page.getByLabel("Author", {exact: true}).fill("Test author");
            const preview = page.getByRole("button", {name: "Preview changes"});
            const stage = page.getByRole("button", {name: "Stage reviewed changes"});
            await preview.click();
            await stage.waitFor();
            const first = page.url();
            await page.getByLabel("Comment", {exact: true}).fill("Retain parent and raw master");
            assert.equal(await stage.count(), 0);
            await preview.click();
            await stage.waitFor();
            assert.notEqual(page.url(), first);
            await page.getByText("+CHILDREN=Existing Hello", {exact: false}).waitFor();
            await stage.click();
            await page.getByText("Ready to use", {exact: true}).waitFor();
            console.log(new URL(page.url()).hash.slice(1));
            return;
        }
        const review = origin + "/test-adoption#" + id;
        const catalog = (await (await page.request.get(origin + "/v1/test-launch/catalog")).json()).data;
        assert.ok(catalog.tests.some(row => row.id === test && row.choices.length));
        await page.goto(review);
        await page.getByRole("button", {name: "Check catalog"}).click();
        if (linked === "False") {
            await page.getByText(/No matching plan/).waitFor();
            assert.equal(await page.getByRole("link", {name: "Submit tests"}).count(), 0);
            return;
        }
        await page.getByRole("link", {name: "All tests", exact: true}).click();
        await page.locator("tbody tr").filter({hasText: test}).waitFor();
        await page.goto(review);
        await page.getByRole("button", {name: "Check catalog"}).click();
        await page.getByRole("link", {name: "Submit tests", exact: true}).click();
        const selection = page.getByRole("checkbox", {name: "Select " + test, exact: true});
        await selection.waitFor();
        assert.equal(await page.locator("#search").inputValue(), test);
        assert.equal(await selection.isChecked(), false);
        assert.equal(await selection.isEnabled(), true);
        assert.equal(await page.locator("#preset").inputValue(), "Reviewed");
        const stale = new URL(page.url());
        assert.match(stale.searchParams.get("binding"), /^[0-9a-f]{64}$/);
        stale.searchParams.set("binding", "0".repeat(64));
        await page.goto(stale.toString());
        await page.locator("#error").filter({hasText: /linked Add tests plan is unavailable/}).waitFor();
        assert.equal(await selection.isEnabled(), false);
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});

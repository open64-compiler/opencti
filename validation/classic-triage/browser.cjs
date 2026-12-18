// Exercise the actual rendered forms without sending a POST or opening a site.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const {chromium} = require("../../web/node_modules/playwright-core");

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        page.setDefaultTimeout(5000);
        await page.route("**/*", route => route.abort());
        for (const path of process.argv.slice(2)) {
            await page.setContent(fs.readFileSync(path, "utf8"));
            const selected = () => page.locator("form").evaluate(form =>
                [...new FormData(form).keys()].filter(name => name.startsWith("ck_")));
            const group = index => page.getByText("check/uncheck group", {exact: true}).nth(index);
            const pass = "ck_PAS_Regression/Unit/pass.c";
            const failures = ["ck_CF_Regression/Unit/compile.c", "ck_CF_Regression/Unit/cadvise.c",
                              "ck_PE_Regression/Unit/pre.c", "ck_PE_Regression/Unit/post.c",
                              "ck_UNK_Regression/Unit/site1.c", "ck_UNK_Regression/Unit/site2.c"];
            assert.deepEqual(await selected(), []);
            for (const [index, name] of failures.entries()) {
                await group(index + 1).click();
                assert.deepEqual(await selected(), [name]);
                await group(index + 1).click();
                assert.deepEqual(await selected(), []);
            }
            const allFailures = page.getByText("check/uncheck all failures", {exact: true});
            await allFailures.click();
            assert.deepEqual(await selected(), failures);
            await group(0).click();  // A pass can still be explicitly requested.
            assert.deepEqual(await selected(), [pass, ...failures]);
            await allFailures.click();
            assert.deepEqual(await selected(), [pass]);
        }
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });

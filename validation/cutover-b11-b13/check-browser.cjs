const assert = require("node:assert/strict");
const {chromium} = require(process.env.OPENCTI_PLAYWRIGHT || "../../web/node_modules/playwright-core");

async function main() {
    const [url] = process.argv.slice(2);
    const browser = await chromium.launch({executablePath: process.env.OPENCTI_BROWSER || process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage();
        const errors = [];
        page.on("pageerror", error => errors.push(error.message));
        await page.goto(url);
        const phases = page.locator("#phases li");
        await phases.last().waitFor();
        const rows = await phases.allTextContents();
        assert.deepEqual(rows.map(text => text.split(" · ")[0]), [
            "pgo-instrument", "pgo-link", "pgo-train", "pgo-save", "compile", "link", "run", "compare",
        ]);
        assert(rows.every(text => /\d+\.\d{3} s elapsed$/.test(text)), rows.join("\n"));
        assert.match(await page.locator("#detail-fields").textContent(), /profile-guided/);
        assert.deepEqual(errors, []);
    } finally {
        await browser.close();
    }
}

main().catch(error => {console.error(error); process.exitCode = 1;});

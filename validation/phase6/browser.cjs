/* Browser qualification of annotations on a disposable results store. */
const assert = require('node:assert/strict');
const {readFileSync, writeFileSync} = require('node:fs');
const path = require('node:path');
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || '../../web/node_modules/playwright-core');

const [url, output] = process.argv.slice(2);

async function verify() {
    const browser = await chromium.launch({executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1280, height: 950}, acceptDownloads: true});
        const errors = [];
        page.on('pageerror', error => errors.push(error.message));
        const response = await page.goto(url);
        assert.equal(response.status(), 200);
        const editor = page.locator('#annotation-editor');
        await editor.waitFor();
        const fields = page.locator('#detail-fields');
        assert.match(await fields.innerText(), /DiffPgmOut/);
        await editor.getByLabel('Editor').fill('Phase 6 fixture reviewer');
        await editor.getByLabel('Reason').fill('Intentional numerical mismatch used for validation.');
        await editor.getByRole('button', {name: 'Mark known'}).click();
        await page.getByText('Saved known-failure note.').waitFor();
        await page.getByLabel('Include').selectOption({label: 'Known failure'});
        await page.getByRole('cell', {name: 'Marked known'}).waitFor();
        const [download] = await Promise.all([
            page.waitForEvent('download'), page.getByRole('link', {name: 'Download known failures'}).click(),
        ]);
        const filename = path.join(output, 'known-failures.txt');
        await download.saveAs(filename);
        assert.match(readFileSync(filename, 'utf8'), /i_diff.c.*Intentional numerical mismatch/);
        await page.screenshot({path: path.join(output, 'marked-failure.png'), fullPage: true});
        await editor.getByLabel('Reason').fill('Withdraw after recording qualification evidence.');
        await editor.getByRole('button', {name: 'Withdraw mark'}).click();
        await page.getByText('Known-failure mark withdrawn.').waitFor();
        await page.getByText('No attempts match this selection.').waitFor();
        await page.getByText('Recent edits', {exact: true}).click();
        assert.equal(await page.locator('#annotation-edits li').count(), 2);
        assert.match(await fields.innerText(), /DiffPgmOut/);
        await page.getByRole('link', {name: 'Reference', exact: true}).click();
        await page.getByRole('heading', {name: 'Test Manager reference'}).waitFor();
        await page.getByText(/Line 69 could not be parsed/).waitFor();
        assert.equal(await page.locator('#results tbody tr').count(), 48);
        assert.deepEqual(errors, []);
        writeFileSync(path.join(output, 'receipt.json'), JSON.stringify({
            mark_and_withdraw: true, raw_result: 'DiffPgmOut', immutable_edit_history: 2,
            filtered_and_exported_known_failure: true, registry_result_tags: 48, javascript_errors: 0,
        }, null, 2) + '\n');
    } finally {
        await browser.close();
    }
}

verify().catch(error => { console.error(error); process.exitCode = 1; });

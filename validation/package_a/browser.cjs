/* Disposable UI/API fixtures only. Session POSTs are mocked; never launch Docker. */
const assert = require('node:assert/strict');
const {readFileSync, writeFileSync} = require('node:fs');
const path = require('node:path');
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || '../../web/node_modules/playwright-core');
const [origin, input, output] = process.argv.slice(2);
const ids = JSON.parse(readFileSync(input, 'utf8'));

async function verify() {
    const browser = await chromium.launch({executablePath: process.env.CTI_CHROME_PATH});
    try {
        const context = await browser.newContext({viewport: {width: 1280, height: 950}, acceptDownloads: true});
        const errors = [], mutations = [];
        context.on('page', page => page.on('pageerror', e => errors.push(e.message)));
        context.on('request', request => {if (request.method() === 'POST') mutations.push(request.url());});
        const compatibility = await context.newPage();
        await compatibility.route('**/v1/runs**', async route => {
            const response = await route.fetch(); const body = await response.json();
            for (const run of body.data.items || [body.data]) delete run.presentation;
            await route.fulfill({response, json: body});
        });
        await compatibility.goto(origin + '/?run=' + ids.run);
        await compatibility.locator('#current').filter({hasText: '4 failed · 1 passed · 5 total'}).waitFor();
        await compatibility.close();
        const page = await context.newPage();
        await page.goto(origin + '/run-matrix?view=times');
        const execution = page.getByRole('row').filter({has: page.getByRole('rowheader', {name: /^Regression\/Continuity\/Execution/})}).first();
        await execution.getByText('0 / 3', {exact: true}).waitFor();
        await page.getByText('Needs reconciliation', {exact: true}).first().waitFor();
        await page.screenshot({path: path.join(output, 'matrix.png'), fullPage: true});
        const [detail] = await Promise.all([page.waitForEvent('popup'), execution.getByRole('link', {name: '0 / 3', exact: true}).click()]);
        await detail.getByRole('heading', {name: 'Attempts · Regression/Continuity/Execution'}).waitFor();
        assert.equal(await detail.locator('#attempt-rows tr').count(), 3);
        assert.equal(await detail.getByLabel('Include', {exact: true}).inputValue(), 'failed');
        const compareName = 'Regression/Continuity/Execution/compare.c';
        await detail.getByRole('link', {name: compareName, exact: true}).click();
        await detail.getByRole('heading', {name: compareName, exact: true}).waitFor();
        assert.match(await detail.locator('#detail-fields').innerText(), /DiffPgmOut[\s\S]*continuity-original/);
        assert.match(await detail.locator('#detail-fields').innerText(), /Fixture compiler - not executed/);
        assert.equal(await detail.locator('#launch').isDisabled(), true);
        assert.match(await detail.locator('#standalone-help').innerText(), /cti-session open --capture/);
        assert.match(await detail.locator('#session-help').innerText(), /does not rerun/);
        const artifact = name => detail.locator('#artifacts li').filter({has: detail.getByRole('link', {name, exact: true})});
        await artifact('logs/phase.log').getByRole('button', {name: 'Preview', exact: true}).click();
        await detail.getByText(/First up to 64 KiB/).waitFor();
        assert.match(await detail.locator('#preview').innerText(), /BEGIN original/);
        assert.doesNotMatch(await detail.locator('#preview').innerText(), /FINAL marker/);
        await detail.getByRole('button', {name: 'Last 64 KiB', exact: true}).click();
        await detail.getByText(/Last up to 64 KiB/).waitFor();
        assert.match(await detail.locator('#preview').innerText(), /FINAL marker/);
        await detail.getByLabel('Filter lines', {exact: false}).fill('FINAL');
        assert.equal((await detail.locator('#preview').innerText()).split('\n').length, 1);
        assert.equal(await detail.evaluate(() => window.fixtureLeak), undefined);
        await detail.getByLabel('Filter lines', {exact: false}).fill('');
        await detail.getByRole('button', {name: 'Inspect comparison', exact: true}).click();
        await detail.locator('#baseline-pane').waitFor();
        assert.equal((await detail.locator('#baseline-preview').innerText()).trim(), 'expected original baseline');
        await detail.screenshot({path: path.join(output, 'failure-artifacts.png'), fullPage: true});
        await detail.getByRole('button', {name: 'Refresh saved artifact', exact: true}).click();
        await detail.getByText(/Last up to 64 KiB/).waitFor();
        assert.equal(await detail.locator('#baseline-pane').isHidden(), true);
        await artifact('empty.log').getByRole('button', {name: 'Preview', exact: true}).click();
        await detail.getByText('(Empty artifact)', {exact: true}).waitFor();
        await artifact('binary.bin').getByRole('button', {name: 'Preview', exact: true}).click();
        await detail.getByText(/Binary artifact: use Download/).waitFor();

        // A broken optional preservation response must not hide source/log/phase access.
        const base = `/v1/attempts/${ids.attempts['compare.c']}`;
        await detail.route('**' + base + '/preservation', route => route.fulfill({status: 409, contentType: 'application/json',
            body: JSON.stringify({error: {message: 'Fixture prerequisite unavailable'}})}));
        await detail.reload();
        await detail.locator('#detail-problems').filter({hasText: 'Fixture prerequisite unavailable'}).waitFor();
        assert.equal(await detail.locator('#artifacts li').count(), 8);
        assert.equal(await detail.locator('#launch').isDisabled(), true);
        await detail.unroute('**' + base + '/preservation');

        // Protocol-only demonstration: no real Terminal, session engine or worker is invoked.
        await detail.route('**' + base + '/preservation', async route => {
            const response = await route.fetch(); const body = await response.json();
            body.data.session_available = true; body.data.session_kind = 'portable'; body.data.portable_bundle = true;
            await route.fulfill({response, json: body});
        });
        await detail.route('**' + base + '/session', route => route.fulfill({json: {data: {
            attach_command: 'cti-session attach fixture-session (mocked; no runtime started)', terminal_opened: false,
        }}}));
        await detail.reload();
        await detail.getByRole('button', {name: 'Open debugging session', exact: true}).waitFor();
        assert.deepEqual(mutations, []);
        await detail.getByRole('button', {name: 'Open debugging session', exact: true}).click();
        await detail.getByText(/fixture-session \(mocked/).waitFor();
        assert.deepEqual(mutations, [origin + base + '/session']);
        await detail.unroute('**' + base + '/preservation');
        await detail.unroute('**' + base + '/session');

        // Annotation history and exact raw verdict are retained through filtering.
        await page.goto(origin + '/?run=' + ids.run + '#attempt-' + ids.attempts['known.c']);
        await page.locator('#detail-fields').filter({hasText: 'DiffPgmOut'}).waitFor();
        await page.getByText('Recent edits', {exact: true}).click();
        assert.equal(await page.locator('#annotation-edits li').count(), 2);
        await page.getByLabel('Include', {exact: true}).selectOption('known');
        await page.getByText('1–1 of 1', {exact: true}).waitFor();
        assert.equal(await page.locator('#attempt-rows tr').count(), 1);

        // Read-only secondary-store routing must stay attached to the correct store.
        await page.goto(origin + '/sources/1/?run=' + ids.run + '#attempt-' + ids.attempts['compile.c']);
        await page.getByRole('heading', {name: 'Regression/Continuity/Compiler/compile.c', exact: true}).waitFor();
        const sourceLink = page.locator('#artifacts li').filter({has: page.getByRole('link', {name: 'source/case.c', exact: true})}).getByRole('link');
        assert.match(await sourceLink.getAttribute('href'), /^\/sources\/1\/v1\/artifacts\//);
        assert.equal(await page.locator('#annotation-editor').isHidden(), true);
        await page.goto(origin + '/all-tests?source=1');
        await page.getByRole('heading', {name: 'All tests', exact: true}).waitFor();
        assert.ok(await page.locator('a[href^="/sources/1/?run="]').count());
        assert.deepEqual(errors, []);
        writeFileSync(path.join(output, 'browser.json'), JSON.stringify({
            qualification: 'synthetic browser/API contract checks, not runtime acceptance',
            matrix_group_drilldown: true, older_service_compatibility: true, explicit_preview_range: true, head_tail_filter_refresh: true,
            retained_baseline_inspection: true, binary_empty_previews: true, independent_detail_fallback: true,
            note_history_and_filters: true, source_store_identity: true, all_tests_navigation: true, implicit_mutations: 0,
            mocked_session_posts: mutations.length, real_sessions_opened: 0, javascript_errors: errors.length,
        }, null, 2) + '\n');
    } finally {await browser.close();}
}
verify().catch(error => {console.error(error); process.exitCode = 1;});

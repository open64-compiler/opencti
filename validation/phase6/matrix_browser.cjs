/* Follow a grouped redirection from the run matrix into a portable debug session. */
const assert = require('node:assert/strict');
const {writeFileSync} = require('node:fs');
const path = require('node:path');
const {chromium} = require(process.env.CTI_PLAYWRIGHT_MODULE || '../../web/node_modules/playwright-core');
const [origin, attempt, output] = process.argv.slice(2);

async function verify() {
    const browser = await chromium.launch({executablePath: process.env.CTI_CHROME_PATH});
    try {
        const page = await browser.newPage({viewport: {width: 1200, height: 870}});
        await page.goto(origin + '/run-matrix');
        await page.getByRole('link', {name: 'By run time'}).click();
        const project = page.getByRole('row').filter({has: page.getByRole('rowheader', {name: /^Regression\/ProjectB/})});
        await project.getByText('1 / 1', {exact: true}).waitFor();
        const pass = project.locator('td.regressed .pass-count');
        assert.equal(await pass.textContent(), '0');
        assert.equal(await pass.evaluate(node => getComputedStyle(node).color), 'rgb(101, 43, 148)');
        await page.screenshot({path: path.join(output, 'run-matrix.png'), fullPage: true});
        const [failures] = await Promise.all([page.waitForEvent('popup'), pass.click()]);
        await failures.getByRole('heading', {name: 'Attempts · Regression/ProjectB'}).waitFor();
        const row = failures.locator('#attempt-rows tr');
        await row.getByText('Regression', {exact: true}).waitFor();
        assert.equal(await row.count(), 1);
        assert.equal(await failures.getByLabel('Include', {exact: true}).inputValue(), 'failed');
        await row.getByRole('link', {name: 'Regression/ProjectB/contract.c', exact: true}).click();
        await failures.getByRole('heading', {name: 'Regression/ProjectB/contract.c', exact: true}).waitFor();
        const route = `/sources/1/v1/attempts/${attempt}/session`;
        const [response] = await Promise.all([
            failures.waitForResponse(result => result.url().endsWith(route) && result.request().method() === 'POST', {timeout: 120000}),
            failures.getByRole('button', {name: 'Open debugging session'}).click(),
        ]);
        assert.equal(response.status(), 200, response.status() === 200 ? undefined : await response.text());
        const {data} = await response.json();
        assert.equal(data.attempt_id, attempt);
        await failures.locator('#launch-result').filter({hasText: /cti-session.*attach/}).waitFor();
        await failures.screenshot({path: path.join(output, 'debug-drilldown.png'), fullPage: true});
        writeFileSync(path.join(output, 'matrix-browser.json'), JSON.stringify({
            purple_regression: true, project_filtered_failures: true, opened_retained_session: true,
            session_id: data.session_id, bundle_sha256: data.bundle_sha256,
        }, null, 2) + '\n');
    } finally {
        await browser.close();
    }
}

verify().catch(error => {console.error(error); process.exitCode = 1;});

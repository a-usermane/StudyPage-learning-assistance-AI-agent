// Start browser_server.py with STUDY_TEST_PICK_FOLDER set to an isolated sample copy.
const {chromium} = require('../.cache/ui-test/node_modules/playwright');
const assert = require('node:assert/strict');

(async () => {
  const browser = await chromium.launch({
    executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', headless: true
  });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.addInitScript(() => localStorage.setItem('study-agent-mode', '"demo"'));
    await page.goto('http://127.0.0.1:8014/');
    await page.click('#home-new');
    await page.waitForSelector('#folder-list input:not(:disabled)');
    await page.fill('#folder-name', '文件夹阅读验证');
    const findFile = name => page.locator('#folder-list label').filter({hasText: name}).locator('input');
    await findFile('selection-probability.txt').check();
    await page.click('#folder-submit');
    await page.waitForURL('**/#/courses/*');
    await page.waitForSelector('#viewer .plain-text');
    assert.equal(await page.locator('#document-select option').count(), 1);
    await page.click('#folder-sync');
    await findFile('optimization.pdf').check();
    await page.click('#folder-submit');
    await page.waitForSelector('#folder-dialog:not([open])', {state: 'attached'});
    const pdf = await page.locator('#document-select option').filter({hasText: 'optimization.pdf'}).getAttribute('value');
    await page.selectOption('#document-select', pdf);
    await page.waitForSelector('#viewer .page .textLayer');
    assert.equal(await page.locator('#document-name').textContent(), 'optimization.pdf');
    page.once('dialog', dialog => dialog.accept());
    await page.click('#delete-document');
    await page.waitForSelector('#viewer .plain-text');
    assert.equal(await page.locator('#document-select option').count(), 1);
    assert.deepEqual(errors, []);
    console.log('Folder preview, confirmation, incremental sync, PDF text layer and hide passed');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

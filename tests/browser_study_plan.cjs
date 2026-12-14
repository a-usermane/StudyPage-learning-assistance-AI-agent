// Isolated browser server and installed Edge; no real API is used.
const {chromium} = require('../.cache/ui-test/node_modules/playwright');
const assert = require('node:assert/strict');

(async () => {
  const browser = await chromium.launch({
    executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', headless: true
  });
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 880}});
    const base = 'http://127.0.0.1:8002';
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const created = await page.request.post(base + '/api/courses', {data: {name: '学习进度验证 ' + Date.now()}});
    assert.equal(created.status(), 201);
    const {id} = await created.json();
    const course = base + '/api/courses/' + id;
    async function upload(name, content) {
      const result = await page.request.post(course + '/documents', {multipart: {
        file: {name, mimeType: 'text/plain', buffer: Buffer.from(content)}
      }});
      assert.equal(result.status(), 201);
    }
    await upload('study-progress.txt', 'Gradient descent updates parameters along the negative gradient.');
    await page.goto(base + '/#/courses/' + id);
    await page.waitForSelector('#study-plan-open:not([disabled])');
    await page.locator('#study-plan-open').hover();
    await page.waitForSelector('#study-plan-preview');
    await page.waitForFunction(() => document.querySelector('#study-plan-mini-text').textContent === '尚未生成计划');
    await page.locator('#study-plan-open').focus();
    await page.keyboard.press('Enter');
    await page.waitForSelector('#study-plan-dialog[open]');
    await page.fill('#study-plan-supplement', '优先复习目标函数。');
    await page.click('#study-plan-generate');
    await page.waitForSelector('#study-plan-publish:not([hidden]):not([disabled])');
    await page.click('#study-plan-publish');
    await page.waitForSelector('#study-plan-tasks input');
    await page.waitForFunction(() => document.querySelector('#study-plan-exam').textContent.includes('未找到明确考纲'));
    await page.click('#study-plan-topics summary');
    await page.locator('#study-plan-topics .plan-sources button').click();
    await page.waitForSelector('#study-plan-dialog:not([open])', {state: 'attached'});
    const panel = page.locator('#study-plan-composer-menu');
    const toggle = page.locator('#composer-menu-toggle');
    async function assertPanelPlacement() {
      const inputBox = await page.locator('#chat-form').boundingBox();
      const menuBox = await panel.boundingBox();
      assert.ok(menuBox && inputBox);
      assert.ok(menuBox.y >= 0 && menuBox.y + menuBox.height <= inputBox.y);
      assert.ok(Math.abs(menuBox.x - inputBox.x) <= 2);
      assert.ok(Math.abs(menuBox.width - inputBox.width) <= 2);
    }
    await toggle.click();
    await assertPanelPlacement();
    assert.equal(await toggle.getAttribute('aria-expanded'), 'true');
    assert.equal(await page.locator('#composer-plan-tasks input').count(), 2);
    assert.doesNotMatch(await panel.innerText(), /课程概况|考纲|知识点大纲/);
    await page.keyboard.press('ArrowRight');
    assert.equal(await page.locator('#composer-tools-tab').getAttribute('aria-selected'), 'true');
    assert.match(await panel.innerText(), /course-concepts/);
    assert.match(await panel.innerText(), /terminology/);
    assert.equal(await page.locator('#composer-plan-panel').isVisible(), false);
    await page.keyboard.press('Escape');
    assert.equal(await panel.isVisible(), false);
    assert.equal(await toggle.evaluate(el => el === document.activeElement), true);
    await toggle.click();
    await page.locator('#question').click();
    assert.equal(await panel.isVisible(), false);
    await toggle.click();
    await page.click('#composer-plan-tab');
    const taskRun = page.waitForRequest(request => request.url() === course + '/agent/runs' &&
      Boolean(request.postDataJSON()?.study_task_id));
    await page.locator('#composer-plan-tasks .plan-task button').first().click();
    await taskRun;
    assert.equal(await panel.isVisible(), false);
    await page.waitForFunction(() => document.querySelector('#study-plan-mini-current').textContent.includes('学习梯度下降'));
    await page.waitForFunction(() => document.querySelector('.message.assistant .message-body')?.textContent.includes('测试模型回答'));
    await toggle.click();
    const checkbox = page.locator('#composer-plan-tasks .plan-task-checkbox').first();
    assert.equal(await checkbox.evaluate(el => getComputedStyle(el).borderRadius), '50%');
    await checkbox.check();
    await page.waitForFunction(() => document.querySelector('#study-plan-bar').value === 50);
    assert.equal(await checkbox.evaluate(el => getComputedStyle(el).backgroundColor), 'rgb(23, 23, 23)');
    assert.equal(await checkbox.evaluate(el => getComputedStyle(el, '::after').borderBottomColor), 'rgb(255, 255, 255)');
    await page.click('#study-plan-open');
    assert.equal(await page.locator('#study-plan-tasks input').first().isChecked(), true);
    await page.click('#study-plan-close');
    const question = page.locator('#question');
    assert.doesNotMatch(await page.locator('#chat-form').innerText(), /Ctrl\s*\+\s*Enter/);
    await question.fill('第一行');
    const imePrevented = await question.evaluate(el => !el.dispatchEvent(new KeyboardEvent('keydown', {
      key: 'Enter', isComposing: true, bubbles: true, cancelable: true
    })));
    assert.equal(imePrevented, false);
    assert.equal(await question.inputValue(), '第一行');
    await question.press('Shift+Enter');
    await page.keyboard.type('second line');
    assert.equal(await question.inputValue(), '第一行\nsecond line');
    const questionRun = page.waitForRequest(request => request.url() === course + '/agent/runs' &&
      request.postDataJSON()?.question === '第一行\nsecond line');
    await question.press('Enter');
    await questionRun;
    await page.waitForFunction(() => document.querySelector('#question').value === '');
    await page.reload();
    await page.waitForSelector('#study-plan-open:not([disabled])');
    await page.click('#study-plan-open');
    await page.waitForFunction(() => document.querySelector('#study-plan-bar').value === 50);
    const plans = await (await page.request.get(course + '/study-plan')).json();
    await upload('new.txt', 'Additional gradient descent context.');
    await page.reload();
    await page.setViewportSize({width: 390, height: 800});
    await page.click('.mobile-panes [data-pane="chat"]');
    await toggle.click();
    await assertPanelPlacement();
    await page.keyboard.press('Escape');
    await page.click('#study-plan-open');
    await page.waitForFunction(() => document.querySelector('#study-plan-status').textContent.includes('建议更新'));
    await page.click('#study-plan-generate');
    await page.waitForSelector('#study-plan-publish:not([hidden]):not([disabled])');
    await page.waitForFunction(() => document.querySelector('#study-plan-draft').textContent.includes('可保留 1 项'));
    await page.click('#study-plan-publish');
    await page.waitForSelector('#study-plan-publish[hidden]', {state: 'attached'});
    const fresh = await (await page.request.get(course + '/study-plan')).json();
    assert.notEqual(fresh.active.id, plans.active.id);
    assert.deepEqual(fresh.progress.completed_ids, plans.progress.completed_ids);
    assert.equal(fresh.progress.percent, 50);
    assert.deepEqual(errors, []);
    console.log('PASS: study plan, composer tabs, Enter/Shift+Enter/IME, synced checkboxes and mobile layout');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

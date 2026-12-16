// Run against tests/browser_server.py only (isolated storage, fake chat provider).
const {chromium} = require('../.cache/ui-test/node_modules/playwright');
const assert = require('node:assert/strict');
const base = 'http://127.0.0.1:8002';
(async () => {
  const browser = await chromium.launch({channel:'msedge', headless:true});
  const page = await browser.newPage({viewport:{width:1360,height:850}});
  page.setDefaultTimeout(15000);
  const errors = [], requests = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('request', r => {if (r.url().endsWith('/agent/runs')) requests.push(r.postDataJSON());});
  const id = 'check-' + Date.now();
  const uploaded = id + '-import';
  const click = text => page.getByRole('button',{name:text,exact:true}).click();
  try {
    const course = (await (await page.request.get(base + '/api/courses')).json())[0];
    await page.goto(base + '/#/courses/' + course.id);
    await page.waitForSelector('#question:enabled');
    await page.click('#settings-button');
    if (await page.isVisible('#settings-toggle')) await page.click('#settings-toggle');
    await page.click('#ext-skills');
    await click('＋ 新建');
    await page.getByLabel('英文标识符').fill(id);
    assert.equal(await page.locator('.extension-link strong').filter({hasText:'course-concepts'}).count(), 1);
    await page.getByLabel('功能描述').fill('测试用');
    await page.getByLabel('Skill 指令').fill('请按课程内容进行教学。');
    await click('保存');
    await page.locator('.extension-link').filter({hasText:id}).waitFor();
    await click('导入 Skill');
    await page.locator('input[accept=".md,.zip"]').setInputFiles({name:'SKILL.md',mimeType:'text/markdown',
      buffer:Buffer.from('---\nname: '+uploaded+'\ndescription: 测试\n---\n请出题。')});
    await click('读取预览');
    await page.locator('.extension-body pre').waitFor();
    await click('确认导入');
    await page.locator('.extension-link').filter({hasText:uploaded}).waitFor();
    await page.click('#ext-mcp');
    const testButton = page.getByRole('button', {name:'测试连接', exact:true});
    await testButton.waitFor();
    const initiallyOff = await testButton.isDisabled();
    if (initiallyOff) await click('启用');
    await click('测试连接');
    await page.getByText('连接正常',{exact:true}).waitFor();
    if (initiallyOff) {
      await click('停用');
      await page.getByRole('button', {name:'启用', exact:true}).waitFor();
    }
    await page.click('#settings-exit');
    const input = page.locator('#question');
    await page.waitForSelector('#question:enabled');
    await input.fill('C:\\course'); assert.ok(await page.isHidden('#skill-options'));
    await input.fill('\\frac{a}{b}'); assert.ok(await page.isHidden('#skill-options'));
    await input.fill('\\课'); await input.press('Escape'); assert.equal(await input.inputValue(),'\\课');
    await input.fill('\\COU');
    assert.equal(await page.locator('#skill-options strong').first().innerText(),'course-concepts');
    await input.press('Tab'); assert.equal(await input.inputValue(),'');
    assert.match(await page.locator('#composer-skills').innerText(), /course-concepts/);
    await input.fill('\\course-concepts'); await input.press('Space');
    assert.equal(await page.locator('#composer-skills button').count(),1);
    await page.click('#composer-menu-toggle'); await page.click('#composer-tools-tab');
    assert.equal(await page.locator('#composer-tools-panel strong').filter({hasText:'course-concepts'}).count(),1);
    await page.locator('#composer-tools-panel .skill-choice').filter({hasText:id}).first().click();
    await input.click();
    assert.equal(await page.locator('#composer-skills button').count(),2);
    await input.fill('什么是梯度下降？'); await input.press('Enter');
    await page.waitForFunction(()=>document.querySelector('#question').value==='');
    assert.deepEqual(requests.at(-1).skill_ids,['course-concepts',id]);
    await page.reload();
    await page.waitForSelector('.message.user .skill-tag');
    const last = page.locator('.message.user').last();
    assert.equal(await last.locator('.skill-tag').count(),2);
    assert.equal(await last.locator('.message-body').innerText(),'什么是梯度下降？');
    await last.locator('.skill-tag').first().click();
    assert.equal(await page.locator('.skill-info strong').innerText(),'course-concepts');
    await page.locator('.skill-info button').click();
    await input.fill('\\formula-derivation'); await input.press('Tab');
    await input.fill('skill-test'); await input.press('Enter');
    await page.waitForFunction(()=>document.querySelector('#question').value==='');
    assert.deepEqual(requests.at(-1).skill_ids, ['formula-derivation']);
    await page.reload();
    await page.waitForSelector('#question:enabled');
    await page.locator('.message.user').last().getByText(/formula-derivation/).waitFor();
    await page.locator('.message.assistant').last().getByText(/已加载：course-concepts/).waitFor();
    await page.setViewportSize({width:430,height:700});
    if (await page.isVisible('#drawer-backdrop')) await page.click('#menu-close');
    await page.click('[data-pane="chat"]');
    await input.fill('\\' + id); await input.press('Enter');
    assert.equal(await page.locator('#composer-skills button').count(),1);
    await input.press('Backspace');
    assert.equal(await page.locator('#composer-skills button').count(),0);
    await page.click('#settings-button');
    if (await page.isVisible('#settings-toggle')) await page.click('#settings-toggle');
    await page.click('#ext-skills');
    const list = page.locator('#settings-page');
    await page.locator('.extension-link').first().waitFor();
    assert.ok(await list.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    page.on('dialog', dialog=>dialog.accept());
    for (const key of [uploaded,id]) {
      const row = page.locator('.extension-link').filter({hasText:key}).first();
      await row.click(); await click('删除 Skill');
      await page.locator('.extension-link').filter({hasText:key}).waitFor({state:'detached'});
    }
    assert.deepEqual(errors, []);
    console.log('PASS: management, import, MCP, completion, multi-select, manual/auto history, mobile');
  } catch (e) {
    console.error(await page.locator('#toast,.extension-error').allTextContents(),errors);
    await page.screenshot({path:'.cache/skills-failure.png'});
    throw e;
  } finally { await browser.close(); }
})().catch(e=>{console.error(e);process.exitCode=1;});

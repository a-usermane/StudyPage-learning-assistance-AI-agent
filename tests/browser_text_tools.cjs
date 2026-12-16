// Generic text operations and overview dialog, against the isolated fake-model server.
const {chromium} = require('../.cache/ui-test/node_modules/playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
(async () => {
  const browser = await chromium.launch({executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true});
  try {
    const context=await browser.newContext({viewport:{width:1450,height:950}});
    const page=await context.newPage(), errors=[], runs=[], overviewRuns=[], noteRequests=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('request',req=>{
      if(/\/notes(?:[/?]|$)/.test(req.url()))noteRequests.push(req.url());
      if(req.method()==='POST'&&/\/agent\/runs$/.test(req.url()))runs.push(req.postDataJSON());
      if(req.method()==='POST'&&/\/overview\/runs$/.test(req.url()))overviewRuns.push(req.postDataJSON());
    });
    const base='http://127.0.0.1:8002';
    await page.goto(base);
    await page.waitForFunction(()=>document.querySelector('#agent-mode-label').textContent.includes('AI 模式'));
    const menu=page.locator('#menu-button'), menuPanel=page.locator('#course-menu');
    assert.equal(await page.locator('.icon-sidebar button').first().getAttribute('id'),'menu-button');
    assert.equal(await page.locator('#course-overview-open').isDisabled(), true);
    if(await menu.getAttribute('aria-expanded')==='true')await menu.click();
    await menuPanel.waitFor({state:'hidden'});
    const homeBefore = await page.locator('.main-content').boundingBox();
    await page.mouse.move(1350,900);await menu.hover();
    await page.waitForSelector('.menu-preview #course-menu');
    await page.locator('#menu-new').hover();await page.waitForTimeout(240);
    assert.equal(await menuPanel.isVisible(),true);
    assert.deepEqual(await page.locator('.main-content').boundingBox(),homeBefore);
    await page.mouse.move(1350,900);
    await page.waitForSelector('.preview-closing #course-menu');
    assert.deepEqual(await page.locator('.main-content').boundingBox(),homeBefore);
    await menuPanel.waitFor({state:'hidden'});
    assert.deepEqual(await page.locator('.main-content').boundingBox(),homeBefore);
    await menu.hover();await page.waitForSelector('.menu-preview #course-menu');
    await page.mouse.move(1350,900);await menu.hover();await page.waitForTimeout(240);
    assert.equal(await menuPanel.isVisible(),true);
    await page.keyboard.press('Escape');await menuPanel.waitFor({state:'hidden'});
    await page.mouse.move(1350,900);await menu.hover();await page.waitForSelector('.menu-preview #course-menu');
    await page.mouse.click(1350,900);await menuPanel.waitFor({state:'hidden'});
    await menu.hover();await page.waitForSelector('.menu-preview #course-menu');
    await menu.click();
    await page.waitForFunction(()=>!document.querySelector('#content-frame').classList.contains('menu-collapsed'));
    await page.mouse.move(1350,900);await page.waitForTimeout(240);
    assert.equal(await menuPanel.isVisible(),true);
    await menu.click();await menuPanel.waitFor({state:'hidden'});
    await page.mouse.move(1350,900);await menu.hover();
    await page.waitForSelector('.menu-preview #course-menu');
    await page.keyboard.press('Escape');
    await menuPanel.waitFor({state:'hidden'});
    // Exercise the retained legacy upload flow without opening a native folder picker.
    await page.evaluate(async () => {
      const {UploadDialog} = await import('/static/components/uploads.js');
      const dialog = new UploadDialog(async course => { location.hash = '#/courses/' + course.id; }, async () => {});
      dialog.open();
    });
    await page.fill('#course-name','Probability UI '+Date.now());
    await page.setInputFiles('#course-files',[
      {name:'probability.txt',mimeType:'text/plain',buffer:Buffer.from('🙂 Gradient descent. The PDF integrates to one. Continuous probability distributions.')},
      {name:'robotics.txt',mimeType:'text/plain',buffer:Buffer.from('Reinforcement learning policy selects actions.')},
      {name:'unsupported.bin',mimeType:'application/octet-stream',buffer:Buffer.from('not supported')}
    ]);
    await page.click('#upload-submit');
    await page.waitForSelector('#question:not([disabled])');
    await page.waitForFunction(()=>document.querySelector('#course-overview-open').title==='课程概况');
    const courseUrl=page.url();
    const secondName='独立概况课程 '+Date.now();
    const second=(await (await page.request.post(base+'/api/courses',{data:{name:secondName}})).json()).id;
    const secondUpload=await page.request.post(base+'/api/courses/'+second+'/documents',{
      multipart:{file:{name:'course.txt',mimeType:'text/plain',buffer:Buffer.from('Second course content.')}}});
    assert.equal(secondUpload.status(),201);
    await page.reload();
    await page.waitForSelector('#question:not([disabled])');
    await menu.hover();await page.waitForSelector('.menu-preview #course-menu');
    await menuPanel.getByRole('button',{name:new RegExp(secondName)}).click();
    await page.waitForURL('**/#/courses/'+second);await menuPanel.waitFor({state:'hidden'});
    await page.click('#course-overview-open');
    await page.waitForFunction(()=>document.querySelector('#overview-name').value.startsWith('独立概况课程'));
    assert.equal(await page.inputValue('#overview-content'),'');
    assert.equal(await page.locator('.conversation-title #course-overview-open').count(),0);
    await page.goto(courseUrl);
    await page.waitForSelector('#question:not([disabled])');
    assert.equal(overviewRuns.length,1);assert.equal(overviewRuns[0].initial,true);
    await page.click('#course-overview-open');
    await page.waitForFunction(()=>document.querySelector('#overview-content').value.includes('学习梯度下降'));
    await page.fill('#overview-fields','数学、概率论');
    await page.fill('#overview-content','学习连续随机变量和概率密度函数。');
    await page.fill('#overview-supplement','可选的补充说明');
    await page.click('#overview-save');
    await page.waitForFunction(()=>document.querySelector('#overview-status').textContent.includes('当前为人工编辑版本'));
    console.log('overview manual save complete');
    await page.click('#overview-close');await page.reload();
    await page.waitForSelector('#question:not([disabled])');await page.click('#course-overview-open');
    await page.waitForFunction(()=>document.querySelector('#overview-content').value.includes('连续随机变量'));
    assert.equal(await page.inputValue('#overview-supplement'),'可选的补充说明');
    await page.click('#overview-generate');
    await page.waitForFunction(()=>document.querySelector('#overview-content').value.includes('学习梯度下降'));
    await page.screenshot({path:path.resolve('.cache/course-overview-ui.png')});
    await page.click('#overview-close');
    await page.fill('#question','什么是 gradient descent？');await page.click('#send');
    await page.waitForSelector('.message.assistant [data-text-source="message"]');
    await page.check('#translation-toggle');
    async function select(selector,text,keyboard=false){
      await page.evaluate(({selector,text,keyboard})=>{
        const el=document.querySelector(selector);
        const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
        let node, start=-1;
        while ((node=walker.nextNode())) if ((start=node.textContent.indexOf(text)) >= 0) break;
        if(start<0)throw new Error('selection missing: '+text);
        const range=document.createRange();range.setStart(node,start);range.setEnd(node,start+text.length);
        getSelection().removeAllRanges();getSelection().addRange(range);
        el.dispatchEvent(keyboard?new KeyboardEvent('keyup',{bubbles:true,key:'ArrowRight',shiftKey:true}):new PointerEvent('pointerup',{bubbles:true}));
      },{selector,text,keyboard});
    }
    async function ready(){await page.waitForFunction(()=>!document.querySelector('#selection-popup').hidden&&!document.querySelector('#popup-submit').disabled&&document.querySelector('#popup-answer').textContent.includes('测试模型回答'));}
    await select('.message.assistant .message-body','梯度下降',true);await ready();
    assert.equal(runs.at(-1).source.kind,'message');const messageId=runs.at(-1).source.id;
    const options=await page.locator('#document-select option').evaluateAll(els=>els.map(el=>el.value));
    const current=await page.inputValue('#document-select');
    await page.selectOption('#document-select',options.find(id=>id!==current));
    assert.equal(await page.locator('#selection-popup').isVisible(),true);
    await page.click('#popup-tab-explain');await ready();
    assert.equal(runs.at(-1).source.kind,'message');assert.equal(runs.at(-1).source.id,messageId);
    assert.equal(runs.at(-1).document_id,undefined);
    await page.click('#popup-detail');await ready();assert.equal(runs.at(-1).action,'explain_detail');
    assert.equal(await page.locator('#tab-notes, #popup-tab-note, #popup-save, #notes-panel').count(),0);
    await page.click('#popup-tab-ask');await page.click('#popup-input-entry');
    await page.fill('#popup-question','为什么？');await page.click('#popup-submit');await ready();
    await page.click('#popup-tab-translate');await ready();
    await page.click('#popup-transfer');
    await page.waitForSelector('#selection-popup[hidden]',{state:'attached'});
    await page.waitForFunction(()=>document.querySelectorAll('.message').length===4);
    await page.locator('.message.assistant').last().locator('.source-button').click();
    await page.waitForSelector('[data-message-id="'+messageId+'"].source-highlight');
    // Unrelated sources cannot be combined into a selection.
    await page.evaluate(()=>{
      const bodies=[...document.querySelectorAll('.message .message-body')];
      const range=document.createRange();range.setStart(bodies[0].firstChild,0);range.setEnd(bodies[1].firstChild,1);
      getSelection().removeAllRanges();getSelection().addRange(range);
      bodies[0].dispatchEvent(new PointerEvent('pointerup',{bubbles:true}));
    });
    await page.waitForTimeout(100);assert.equal(await page.locator('#selection-popup').isVisible(),false);
    // Additional imports mark context stale and do not auto-call the model again.
    await page.locator('.topbar summary').filter({hasText:'文件'}).click();
    await page.locator('[data-command="add"]').click();
    await page.setInputFiles('#course-files',{name:'new.txt',mimeType:'text/plain',buffer:Buffer.from('New material')});
    await page.click('#upload-submit');
    await page.waitForFunction(()=>document.querySelector('#course-overview-open').title.includes('建议更新'));
    assert.equal(overviewRuns.length,2); // initial + explicit manual generation
    // Narrow layout: dialog stays inside the viewport and scrolls.
    await page.setViewportSize({width:620,height:700});
    if(await page.locator('#drawer-backdrop').isVisible())await page.click('#drawer-backdrop');
    await page.mouse.move(590,650);await menu.hover();await page.waitForTimeout(240);
    assert.equal(await menuPanel.isVisible(),false);
    await menu.click();await menuPanel.waitFor({state:'visible'});
    assert.equal(await page.locator('#drawer-backdrop').isVisible(),true);
    await page.click('#menu-close');await menuPanel.waitFor({state:'hidden'});
    await page.locator('[data-pane="chat"]').click();await page.click('#course-overview-open');
    const dimensions=await page.locator('#overview-dialog').evaluate(el=>({width:el.getBoundingClientRect().width,height:el.getBoundingClientRect().height}));
    assert.ok(dimensions.width<=620&&dimensions.height<=700);
    await page.screenshot({path:path.resolve('.cache/course-overview-mobile.png')});
    assert.deepEqual(errors,[]);assert.deepEqual(noteRequests,[]);
    console.log('PASS: initial batch/partial failure, overview edit/reload/generate/stale, keyboard message selection, frozen source after file switch, message selection/transfer/navigation, cross-source rejection and narrow layout.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});

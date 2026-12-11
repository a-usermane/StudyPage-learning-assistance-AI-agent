// Start tests/browser_server.py first; this uses its isolated deterministic model.
const {chromium} = require('../.cache/ui-test/node_modules/playwright');
const assert = require('node:assert/strict');

(async () => {
  const browser = await chromium.launch({executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1360,height:850}});
    const externalRequests = [];
    await page.route('https://example.com/**', route => {
      externalRequests.push(route.request().url());
      return route.abort();
    });
    const base = 'http://127.0.0.1:8002';
    const created = await page.request.post(base+'/api/courses',{data:{name:'Markdown UI '+Date.now()}});
    assert.equal(created.status(),201);
    const course = await created.json();
    const uploaded = await page.request.post(base+'/api/courses/'+course.id+'/documents',{
      multipart:{file:{name:'lesson.txt',mimeType:'text/plain',buffer:Buffer.from('Gradient descent reduces loss.')}}});
    assert.equal(uploaded.status(),201);
    await page.goto(base+'/#/courses/'+course.id);
    await page.waitForSelector('#question:not([disabled])');
    const question = 'markdown-ui-test **keep user text plain**';
    await page.fill('#question',question);
    await page.click('#send');
    await page.waitForSelector('.message.assistant:not([data-message-id]) .markdown-body h3');
    const assistant = page.locator('.message.assistant[data-message-id]');
    await assistant.waitFor();
    assert.equal(await page.locator('.message.user .message-body').textContent(),question);
    assert.equal(await page.locator('.message.user strong').count(),0);

    await page.reload();
    await assistant.waitFor();
    assert.equal(await assistant.locator('h3').textContent(),'Markdown summary');
    assert.equal(await assistant.locator('strong').allTextContents().then(list=>list[1]),'Gradient descent');
    assert.equal(await assistant.locator('ul ol li').count(),2);
    assert.equal(await assistant.locator('table tbody td').first().textContent(),'rate');
    assert.equal(await assistant.locator('pre code').textContent(),'rate = 0.1');
    assert.equal(await assistant.locator('a').count(),1);
    assert.equal(await assistant.locator('a').getAttribute('href'),'https://example.com/');
    assert.equal(await assistant.locator('img, [onerror]').count(),0);
    assert.equal(await page.evaluate(()=>Boolean(window.__markdownExecuted)),false);
    assert.deepEqual(externalRequests,[]);
    await assistant.locator('.source-button').first().click();
    await page.waitForFunction(()=>document.querySelector('#viewer').textContent.includes('Gradient descent'));

    await page.check('#translation-toggle');
    const term = assistant.locator('strong').filter({hasText:'Gradient descent'});
    await term.evaluate(el=>{
      const range = document.createRange();
      range.selectNodeContents(el);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      el.dispatchEvent(new KeyboardEvent('keyup',{bubbles:true,key:'ArrowRight',shiftKey:true}));
    });
    await page.waitForFunction(()=>document.querySelector('#popup-answer').textContent.includes('测试模型回答'));
    console.log('PASS: Markdown during streaming and after refresh, safe DOM, citations and selecting rich text.');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});

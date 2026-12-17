import assert from 'node:assert/strict';
import {test} from 'node:test';
import {SelectionSession} from '../frontend/components/selection-state.js';
import {Shell} from '../frontend/components/shell.js';
import {AutoGrowInput} from '../frontend/components/input.js';
import {SelectionTools} from '../frontend/components/selection.js';
import {AgentRunController} from '../frontend/services/agent-run.js';

const source = {document_id: 'doc', page_start: 1, page_end: 2, selected_text: 'Gradient descent', rect: {left: 10}};
test('three tabs retain separate drafts, expansion and cached replies', () => {
  const session = new SelectionSession(source, 'course');
  const reply = {content: '演示翻译', citation: source};
  session.complete('translate', reply);
  session.current.draft = '翻译问题'; session.current.expanded = true;
  session.switch('ask'); session.current.draft = '尚未提交的问题';
  session.switch('explain'); session.current.draft = '解释草稿';
  session.switch('translate');
  assert.equal(session.current.result, reply);
  assert.equal(session.current.draft, '翻译问题'); assert.equal(session.current.expanded, true);
  session.switch('ask'); assert.equal(session.current.draft, '尚未提交的问题');
  session.switch('explain'); assert.equal(session.current.draft, '解释草稿');
});
test('new selection starts fresh and invalid states cannot be selected', () => {
  const second = new SelectionSession({...source, selected_text: 'new'}, 'course');
  assert.equal(second.tabs.ask.draft, '');
  assert.throws(() => second.switch('note'));
  assert.throws(() => second.switch('invalid'));
});
test('autosize caps long text and resets after clearing', () => {
  const element = {offsetParent: {}, style: {}, scrollHeight: 500, addEventListener() {}};
  const input = new AutoGrowInput(element, {min: 44, max: 180});
  assert.equal(element.style.height, '180px'); assert.equal(element.style.overflowY, 'auto');
  element.scrollHeight = 20; input.setValue('');
  assert.equal(element.style.height, '44px'); assert.equal(element.style.overflowY, 'hidden');
});
test('detailed explanation preserves drafts, regenerates and resets on new selection', () => {
  const tools = Object.create(SelectionTools.prototype);
  tools.popup = new SelectionSession(source, 'course');
  tools.popup.switch('explain');
  tools.popup.complete('explain', {content: '简短定义',mode:'live'}, '解释变量');
  tools.popup.current.draft = '尚未发送的草稿';
  let requests = [];
  tools.request = question => requests.push(question);
  tools.explainDetail();
  assert.equal(tools.popup.current.detailed,true);
  assert.deepEqual(requests,['解释变量']);
  assert.equal(tools.popup.current.draft,'尚未发送的草稿');
  tools.popup.current.status='loading';tools.explainDetail();
  assert.equal(requests.length,1);
  tools.popup.current.status='ready';
  tools.popup.complete('explain',{content:'详细定义及小例子',mode:'live'});
  tools.popup.switch('translate');tools.explainDetail();
  assert.equal(requests.length,1);
  tools.popup.switch('explain');
  assert.equal(tools.popup.current.detailed,true);
  assert.equal(tools.popup.current.result.content,'详细定义及小例子');
  assert.equal(new SelectionSession(source,'course').tabs.explain.detailed,false);
});
test('rapid drawer reversals finish in the latest state and restore focus', async () => {
  const elements = new Map(); const events = [];
  for (const id of ['content-frame','course-menu-slot','course-menu','drawer-backdrop','menu-button']) {
    elements.set(id, {style: {}, attributes: {}, classes: new Set(), focus() { globalThis.document.activeElement = this; },
      setAttribute(key,value) { this.attributes[key]=value; }, contains(element) { return element?.inMenu; },
      classList: {toggle(name,value) { elements.get(id).classes[value?'add':'delete'](name); }}});
  }
  globalThis.document = {getElementById: id => elements.get(id), activeElement: {inMenu:true}, dispatchEvent: event => events.push(event.type)};
  globalThis.matchMedia = () => ({matches:false});
  globalThis.CustomEvent = class extends Event {};
  const shell = Object.create(Shell.prototype);
  shell.toggleMenu(false);
  assert.equal(elements.get('course-menu').inert,true);
  assert.equal(document.activeElement,elements.get('menu-button'));
  shell.toggleMenu(true);
  await new Promise(resolve => setTimeout(resolve,270));
  assert.equal(elements.get('course-menu').hidden,false); assert.equal(elements.get('course-menu').inert,false);
  assert.equal(elements.get('menu-button').attributes['aria-expanded'],'true');
  assert.equal(elements.get('content-frame').classes.has('menu-collapsed'),false);
  Shell.prototype.toggleMenu.call(shell,false,false);
  assert.equal(elements.get('course-menu').hidden,true); assert.equal(elements.get('drawer-backdrop').hidden,true);
  assert.ok(events.includes('layoutend'));
});
function selectionFixture(t) {
  const originalDocument = globalThis.document;
  t.after(() => { globalThis.document = originalDocument; });
  const pending = [];
  const toolbar = {};
  globalThis.document = {getElementById: () => toolbar};
  const tools = Object.create(SelectionTools.prototype);
  tools.view = {hide() {}}; tools.render = () => {};
  tools.popup = new SelectionSession(source, 'course');
  const transport = (_, payload, options) => new Promise(resolve => pending.push({...options, payload, resolve}));
  tools.runs = Object.fromEntries(Object.keys(tools.popup.tabs).map(key => [key, new AgentRunController(transport)]));
  return {tools, pending};
}

test('switching tabs keeps live streams and caches background completions independently', async t => {
  const {tools, pending} = selectionFixture(t);
  tools.open('translate');
  tools.open('explain');
  tools.open('ask');
  await Promise.resolve();
  const [translation, explanation] = pending;
  translation.onEvent({type:'delta', data:{text:'梯度'}});
  explanation.onEvent({type:'delta', data:{text:'一种'}});
  assert.equal(tools.popup.current.status, 'idle');
  tools.open('translate');
  assert.equal(tools.popup.current.progress, '梯度');
  explanation.resolve({content:'一种优化算法'});
  await new Promise(setImmediate);
  assert.equal(tools.popup.current.status, 'loading');
  tools.open('explain');
  assert.equal(tools.popup.current.result.content, '一种优化算法');
  translation.resolve({content:'梯度下降'});
  await new Promise(setImmediate);
  tools.open('translate');
  assert.equal(tools.popup.current.result.content, '梯度下降');
  assert.deepEqual(pending.map(run => run.payload.action), ['translate','explain']);
});

test('stop is tab-local and reopening an identical selection starts fresh', async t => {
  const {tools, pending} = selectionFixture(t);
  tools.open('translate');
  tools.open('explain');
  await Promise.resolve();
  tools.stop();
  assert.equal(pending[0].signal.aborted, false);
  assert.equal(pending[1].signal.aborted, true);
  tools.open('translate');
  tools.open('explain');
  assert.equal(tools.popup.current.status, 'error');
  tools.request();
  await Promise.resolve();
  tools.clear();
  assert.ok(pending.every(run => run.signal.aborted));
  tools.selection = {...source, course_id:'course'};
  tools.open('translate');
  await Promise.resolve();
  assert.deepEqual(pending.map(run => run.payload.action), ['translate','explain','explain','translate']);
  assert.notEqual(pending[0].payload.session_id, pending[3].payload.session_id);
  pending[3].resolve({content:'新译文'});
  for (const old of pending.slice(0,3)) old.resolve({content:'旧结果'});
  await new Promise(setImmediate);
  assert.equal(tools.popup.current.result.content, '新译文');
});

test('generic operation payload strips the currently open document and display metadata', async () => {
  const {operationPayload, sourceKey} = await import('../frontend/services/text-sources.js');
  const ref = {kind:'message',id:'message',course_id:'c',start:2,end:5,text_field:'content',selected_text:'PDF',rect:{left:4},document_id:'unrelated'};
  const payload=operationPayload(ref);
  assert.deepEqual(payload,{source:{kind:'message',id:'message',start:2,end:5,text_field:'content'},selected_text:'PDF'});
  assert.notEqual(sourceKey(ref),sourceKey({...ref,start:3}));
  const tools=Object.create(SelectionTools.prototype);let cleared=0;tools.clear=()=>cleared++;
  tools.selection=ref;tools.clearDocument();assert.equal(cleared,0);
  tools.selection={kind:'document'};tools.clearDocument();assert.equal(cleared,1);
});

test('an overview response cannot overwrite edits made while its request was in flight', async () => {
  const {CourseOverview} = await import('../frontend/components/course-overview.js');
  const originalFetch=globalThis.fetch;let finish;
  globalThis.fetch=()=>new Promise(resolve=>{finish=resolve;});
  try {
    const editor=Object.create(CourseOverview.prototype);
    Object.assign(editor,{courseId:'c',ticket:0,editTicket:0,editVersion:'old',dirty:false,fill(){this.filled=true;},render(){}});
    const pending=editor.refresh(true);
    editor.dirty=true;editor.editTicket++;
    finish({ok:true,json:async()=>({version:'new',run:null})});await pending;
    assert.equal(editor.filled,undefined);assert.equal(editor.dirty,true);
    assert.equal(editor.editVersion,'old');
  } finally {globalThis.fetch=originalFetch;}
});

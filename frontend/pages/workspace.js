import {$, node, notify, categories, locationLabel} from '../shared/dom.js';
import {api, post, coursePath} from '../services/client.js';
import {state, preference, remember} from '../state/store.js';
import {createReader} from '../readers/index.js';
import {Conversation} from '../components/conversation.js';
import {SelectionTools} from '../components/selection.js';
import {AutoGrowInput} from '../components/input.js';
import {CourseOverview} from '../components/course-overview.js';
import {StudyPlan} from '../components/study-plan.js';
import {AgentRunController} from '../services/agent-run.js';

export class Workspace {
  constructor(onCoursesChanged) {
    this.onCoursesChanged = onCoursesChanged;
    this.version = this.documentVersion = 0;
    this.overview = new CourseOverview();
    this.studyPlan = new StudyPlan({startTask: task => this.startStudyTask(task), navigate: source => this.goSource(source)});
    this.conversation = new Conversation(source => this.goSource(source));
    this.selection = new SelectionTools(this.conversation);
    this.chatRun = new AgentRunController();
    this.composerInput = new AutoGrowInput($('question'), {min: 26});
    this.stopButton = node('button', 'quiet', '停止'); this.stopButton.type = 'button'; this.stopButton.hidden = true;
    this.stopButton.onclick = () => this.chatRun.stop();
    document.querySelector('.composer-footer').append(this.stopButton);
    document.addEventListener('composerchange', () => this.composerInput.resize());
    $('document-select').onchange = () => this.loadDocument($('document-select').value).catch(error => notify(error.message, true));
    $('translation-toggle').checked = state.translation;
    $('translation-toggle').onchange = () => { state.translation = $('translation-toggle').checked; remember('translation', state.translation); this.selection.clear(); };
    $('zoom-in').onclick = () => this.zoom((state.reader?.zoom || 1) + .25);
    $('zoom-out').onclick = () => this.zoom((state.reader?.zoom || 1) - .25);
    $('fit-width').onclick = () => this.zoom(1);
    $('summary').onclick = () => this.send('summary');
    $('chat-form').onsubmit = event => { event.preventDefault(); this.send('ask', $('question').value.trim()); };
    $('question').onkeydown = event => {
      if (event.key !== 'Enter' || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey ||
          event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      if (!event.repeat && !$('send').disabled && $('question').value.trim()) $('chat-form').requestSubmit();
    };
    $('delete-document').onclick = () => this.deleteDocument();
  }
  async load(courseId, preferredDocument) {
    this.chatRun.reset();
    const ticket = ++this.version;
    this.documentVersion++;
    this.selection.clear(); this.overview.clear(); this.studyPlan.clear();
    await this.releaseReader();
    if (ticket !== this.version) return;
    this.conversation.clear();
    state.document = null; state.course = null; state.documents = [];
    this.controls();
    const [course, documents] = await Promise.all([api(coursePath(courseId)), api(coursePath(courseId, 'documents'))]);
    if (ticket !== this.version) return;
    state.course = course; state.documents = documents;
    $('course-heading').textContent = course.name;
    this.fileOptions(); this.failures();
    this.overview.load(courseId); this.studyPlan.load(courseId);
    const remembered = preferredDocument || preference('file-' + courseId, null);
    const chosen = documents.find(doc => doc.id === remembered) || documents[0];
    await Promise.all([this.conversation.load(courseId), chosen ? this.loadDocument(chosen.id) : this.emptyReader()]);
  }
  fileOptions() {
    const select = $('document-select'); select.replaceChildren();
    for (const [key, name] of Object.entries(categories)) {
      const docs = state.documents.filter(doc => doc.category === key);
      if (!docs.length) continue;
      const group = node('optgroup'); group.label = name;
      for (const doc of docs) { const option = node('option', '', doc.name); option.value = doc.id; group.append(option); }
      select.append(group);
    }
    if (!state.documents.length) { const option = node('option', '', '尚无资料'); option.value = ''; select.append(option); }
  }
  failures() {
    const failures = state.failedUploads.get(state.course?.id) || [];
    $('failed-uploads').hidden = !failures.length;
    $('failed-count').textContent = `${failures.length} 份资料导入失败，成功资料已保留。`;
    $('failed-detail').textContent = failures.map(item => `${item.file.name}：${item.error}`).join('\n');
  }
  async releaseReader() {
    const reader = state.reader;
    state.reader = null;
    if (reader) {
      if (reader.ready) remember('position-' + reader.document?.id, reader.getVisibleLocation());
      await reader.destroy();
    }
  }
  async loadDocument(id, source) {
    const ticket = ++this.documentVersion;
    const document = state.documents.find(doc => doc.id === id);
    if (!document) return;
    this.selection.clearDocument();
    await this.releaseReader();
    if (ticket !== this.documentVersion) return;
    state.document = document;
    remember('file-' + document.course_id, id);
    $('document-select').value = id;
    $('document-name').textContent = document.name;
    $('document-warning').textContent = document.warning;
    $('document-warning').hidden = !document.warning;
    $('viewer').className = 'textViewer';
    $('viewer').replaceChildren(node('div', 'empty-state', '正在打开资料…'));
    this.controls();
    const reader = createReader(document, $('reader-surface'), $('viewer'), location => {
      if (state.reader === reader) {
        remember('position-' + id, location);
        $('location-status').textContent = `${locationLabel(location)} / ${document.pages} 页`;
        $('context-label').textContent = `${state.course.name} / ${document.name} / ${locationLabel(location)}`;
      }
    });
    state.reader = reader;
    try {
      await reader.load(document, source || preference('position-' + id, {page_start: 1}));
      if (ticket !== this.documentVersion || state.reader !== reader) return;
      reader.ready = true;
      this.controls(); this.zoomLabel();
    } catch (error) {
      if (ticket !== this.documentVersion || reader.destroyed) return;
      $('viewer').replaceChildren(node('p', 'empty-state', '打开失败：' + error.message));
      notify(error.message, true);
    }
  }
  emptyReader() {
    $('document-name').textContent = '尚无资料';
    $('document-warning').hidden = true;
    $('location-status').textContent = '';
    $('viewer').className = 'textViewer';
    $('viewer').replaceChildren(node('p', 'empty-state', '这门课程还没有资料。通过“文件 → 在此项目中添加资料”继续。'));
    this.controls();
  }
  controls() {
    const ready = Boolean(state.document && state.reader?.ready && !state.reader.destroyed);
    for (const id of ['zoom-in', 'zoom-out', 'fit-width', 'summary', 'delete-document']) $(id).disabled = !ready;
    $('translation-toggle').disabled = !state.course;
    const canChat = Boolean(state.course && (!state.document || ready));
    $('question').disabled = !canChat;
    $('send').disabled = !canChat || this.chatRun.busy;
    this.stopButton.hidden = !this.chatRun.busy;
    $('send').textContent = this.chatRun.busy ? '处理中…' : '发送';
    if (!ready) $('context-label').textContent = state.course ? '当前课程全部资料' : '先选择课程';
    document.dispatchEvent(new Event('workspacechange'));
  }
  zoom(value) {
    this.selection.clearDocument();
    state.reader?.setZoom(value);
    this.zoomLabel();
  }
  zoomLabel() { $('zoom-label').textContent = state.reader?.zoom === 1 ? '适合宽度' : Math.round((state.reader?.zoom || 1) * 100) + '%'; }
  async goSource(source) {
    if (source.kind === 'note') return;
    if (source.kind === 'message') {
      this.selection.clear();
      $('workspace').dataset.mobilePane = 'chat';
      return this.conversation.navigateSource(source);
    }
    if (!source.document_id) return;
    if (!state.documents.some(doc => doc.id === source.document_id)) return notify('原资料已删除，来源文字快照仍保留在记录中。', true);
    this.selection.clear();
    $('workspace').dataset.mobilePane = 'reader';
    if (state.document?.id === source.document_id) state.reader?.scrollToSource(source);
    else await this.loadDocument(source.document_id, source);
  }
  startStudyTask(task) {
    if (this.chatRun.busy) { notify('请先停止或等待当前回复。', true); return false; }
    if (!state.course) return false;
    $('workspace').dataset.mobilePane = 'chat';
    this.send('ask', '学习任务：' + task.title, null, task.id);
    return true;
  }
  async send(action, question = '', selection = undefined, studyTaskId = null) {
    if (!state.course || (!studyTaskId && state.document && !state.reader?.ready) || this.chatRun.busy) return;
    if (action === 'ask' && !question.trim()) return notify('请输入问题。', true);
    const courseId = state.course.id;
    const location = selection !== undefined ? selection : (state.document ? {...state.reader.getVisibleLocation(), document_id: state.document.id, selected_text: ''} : null);
    const input = $('question').value;
    const article = node('article', 'message assistant');
    const progress = node('div', 'muted', '正在生成…'), body = node('div', 'message-body', '');
    article.append(node('div', 'role', question || (action === 'summary' ? '总结当前页' : '课程问题')), progress, body);
    $('messages').append(article);
    const run = this.chatRun.start(courseId, location, {action, question, persist: true, mode: state.agentMode,
      ...(studyTaskId ? {study_task_id: studyTaskId} : {})}, event => {
      if (event.type === 'delta') body.textContent += event.data.text;
      if (event.type === 'tool') progress.textContent = '正在调用：' + event.data.name;
      if (event.type === 'start' && studyTaskId) this.studyPlan.refresh();
      if (event.type === 'start') progress.textContent = event.data.mode === 'demo' ? '演示模式，未连接 AI' : '正在生成…';
      $('messages').scrollTop = $('messages').scrollHeight;
    });
    this.controls();
    try {
      await run.result;
      if (run.accepts()) {
        await this.conversation.refreshHistory();
        if (!studyTaskId && run.accepts() && $('question').value === input) this.composerInput.setValue('');
      }
    } catch (error) {
      if (!run.owns()) return;
      if (error.name === 'AbortError') { progress.textContent = '生成已停止，未保存未完成回复。'; }
      else {
        progress.textContent = error.message; notify(error.message, true);
        const retry = node('button', 'quiet', '重试');
        retry.onclick = () => { article.remove(); this.send(action, question, location, studyTaskId); };
        article.append(retry);
      }
    }
    finally { if (this.chatRun.finish(run)) this.controls(); }
  }
  async deleteDocument() {
    const doc = state.document;
    if (!doc || !confirm(`删除“${doc.name}”？聊天会保留，来源将标记为“原资料已删除”。`)) return;
    const ticket = this.version;
    try {
      this.selection.clear();
      await this.releaseReader();
      await api(`/api/documents/${doc.id}`, {method: 'DELETE'});
      if (ticket === this.version && state.course?.id === doc.course_id) await this.load(doc.course_id);
      await this.onCoursesChanged();
      notify('资料已删除，聊天已保留。');
    } catch (error) { notify(error.message, true); if (ticket === this.version && state.course?.id === doc.course_id) await this.loadDocument(doc.id); }
  }
  async leave() {
    this.chatRun.reset();
    const ticket = ++this.version; this.documentVersion++;
    this.selection.clear(); this.conversation.clear(); this.overview.clear(); this.studyPlan.clear();
    await this.releaseReader();
    if (ticket !== this.version) return;
    state.course = state.document = null; state.documents = [];
  }
}

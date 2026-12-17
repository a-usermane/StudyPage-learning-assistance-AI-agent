import {ModelChoice} from '../components/model-choice.js';
import {progressLabel} from '../components/run-summary.js';
import {$, node, notify, categories, locationLabel} from '../shared/dom.js';
import {api, post, coursePath} from '../services/client.js';
import {state, preference, remember} from '../state/store.js';
import {createReader} from '../readers/index.js';
import {Conversation} from '../components/conversation.js';
import {SelectionTools} from '../components/selection.js';
import {AutoGrowInput} from '../components/input.js';
import {CourseOverview} from '../components/course-overview.js';
import {SkillComposer} from '../components/skill-composer.js';
import {tags} from '../components/skill-tags.js';
import {ComposerPlanMenu} from '../components/composer-plan-menu.js';
import {StudyPlan} from '../components/study-plan.js';
import {folderRequest, folderStatus} from '../components/folder-course.js';
import {AgentRunController} from '../services/agent-run.js';
import {renderMarkdown} from '../shared/markdown.js';

export class Workspace {
  constructor(onCoursesChanged) {
    this.onCoursesChanged = onCoursesChanged;
    this.version = this.documentVersion = 0;
    this.overview = new CourseOverview();
    this.menu = new ComposerPlanMenu(() => this.studyPlan.refresh());
    this.skills = new SkillComposer(this.menu, $('question'));
    this.studyPlan = new StudyPlan({closeMenu: () => this.menu.close(), startTask: task => this.startStudyTask(task), navigate: source => this.goSource(source)});
    this.conversation = new Conversation(source => this.goSource(source));
    this.selection = new SelectionTools(this.conversation);
    this.chatRun = new AgentRunController();
    this.models = new ModelChoice(this);
    this.composerInput = new AutoGrowInput($('question'), {min: 26});
    $('send').onclick = event => {
      if (!this.chatRun.busy) return;
      event.preventDefault();
      this.chatRun.stop();
      this.updateSendButton();
    };
    $('question').addEventListener('input', () => this.updateSendButton());
    document.addEventListener('composerchange', () => { this.composerInput.resize(); this.updateSendButton(); });
    $('document-select').onchange = () => this.loadDocument($('document-select').value).catch(error => notify(error.message, true));
    $('translation-toggle').checked = state.translation;
    $('translation-toggle').onchange = () => { state.translation = $('translation-toggle').checked; remember('translation', state.translation); this.selection.clear(); };
    $('zoom-in').onclick = () => this.zoom((state.reader?.zoom || 1) + .25);
    $('zoom-out').onclick = () => this.zoom((state.reader?.zoom || 1) - .25);
    $('fit-width').onclick = () => this.zoom(1);
    $('summary').onclick = () => this.send('summary');
    $('chat-form').onsubmit = event => { event.preventDefault(); this.send('ask', $('question').value.trim()); };
    $('question').onkeydown = event => {
      if (this.skills.key(event)) return;
      if (event.key !== 'Enter' || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey ||
          event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      if (!event.repeat && !this.chatRun.busy && !$('send').disabled && $('question').value.trim()) $('chat-form').requestSubmit();
    };
    $('delete-document').onclick = () => this.deleteDocument();
  }
  async load(courseId, preferredDocument, offline = false) {
    this.chatRun.reset('detach');
    this.menu.reset();
    if (this.draftCourse && this.draftCourse !== courseId) this.composerInput.setValue('');
    this.draftCourse = courseId;
    this.skills.reset();
    const ticket = ++this.version;
    this.documentVersion++;
    this.selection.clear(); this.overview.clear(); this.studyPlan.clear();
    await this.releaseReader();
    if (ticket !== this.version) return;
    this.conversation.clear();
    state.document = null; state.course = null; state.documents = [];
    state.folder = null; state.offlineSnapshot = false;
    this.renderFolderStatus();
    this.controls();
    const [course, documents] = await Promise.all([api(coursePath(courseId)), api(coursePath(courseId, 'documents'))]);
    const folder = await folderStatus(course);
    if (ticket !== this.version) return;
    state.course = course; state.documents = documents;
    state.folder = folder; state.offlineSnapshot = Boolean(folder && !folder.online && offline);
    this.renderFolderStatus();
    $('course-heading').textContent = course.name;
    this.fileOptions(); this.failures();
    this.models.load(courseId);
    const active = api('/api/agent/runs/active').catch(()=>[]);
    this.overview.load(courseId); this.studyPlan.load(courseId);
    const remembered = preferredDocument || preference('file-' + courseId, null);
    const chosen = documents.find(doc => doc.id === remembered) || documents[0];
    await Promise.all([this.conversation.load(courseId), chosen && (!folder || folder.online || state.offlineSnapshot) ? this.loadDocument(chosen.id) : this.emptyReader()]);
    const run = (await active).find(r=>r.course_id===courseId && r.request?.persist);
    if (ticket===this.version && run && !this.chatRun.busy) {
      const r=run.request, skills=run.skills.filter(s=>s.source==='manual');
      if (r.action==='ask' && !r.study_task_id) {
        this.composerInput.setValue(r.question);
        this.skills.selected=skills; this.skills.render();
      }
      this.send(r.action,r.question,r.source,r.study_task_id,skills,run.run_id);
    }
  }
  renderFolderStatus() {
    const folder = state.folder;
    $('folder-status-bar').hidden = !folder;
    if (!folder) return;
    const date = new Date(folder.synced_at).toLocaleString();
    $('folder-course-status').textContent = folder.label + ' · ' + (folder.online ? '只读文件夹' : state.offlineSnapshot ? '上次同步的快照 · ' + date : '文件夹离线');
    $('folder-sync').disabled = !folder.online;
    $('folder-offline').hidden = folder.online;
    $('folder-refresh').hidden = false;
    $('folder-offline').textContent = state.offlineSnapshot ? '退出快照' : '使用上次同步的快照';
    $('document-select').disabled = !folder.online && !state.offlineSnapshot;
  }
  fileOptions() {
    $('document-select').disabled = Boolean(state.folder && !state.folder.online && !state.offlineSnapshot);
    const select = $('document-select'); select.replaceChildren();
    for (const [key, name] of Object.entries(categories)) {
      const docs = state.documents.filter(doc => doc.category === key);
      if (!docs.length) continue;
      const group = node('optgroup'); group.label = name;
      for (const doc of docs) { const option = node('option', '', doc.relative || doc.name); option.value = doc.id; group.append(option); }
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
      if (reader.ready) remember('position-' + reader.document?.id + (reader.document?.revision || ''), reader.getVisibleLocation());
      await reader.destroy();
    }
  }
  async loadDocument(id, source) {
    const ticket = ++this.documentVersion;
    const current = state.documents.find(doc => doc.id === id);
    if (!current || (state.folder && !state.folder.online && !state.offlineSnapshot)) return;
    const document = {...current, offline: state.offlineSnapshot};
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
        remember('position-' + id + (document.revision || ''), location);
        $('location-status').textContent = `${locationLabel(location)} / ${document.pages} 页`;
        $('context-label').textContent = `${state.course.name} / ${document.name} / ${locationLabel(location)}`;
      }
    });
    state.reader = reader;
    try {
      await reader.load(document, source || preference('position-' + id + (document.revision || ''), {page_start: 1}));
      if (ticket !== this.documentVersion || state.reader !== reader) return;
      reader.ready = true;
      this.controls(); this.zoomLabel(); this.models.schedule();
    } catch (error) {
      if (ticket !== this.documentVersion || reader.destroyed) return;
      $('viewer').replaceChildren(node('p', 'empty-state', '打开失败：' + error.message));
      this.controls();
      notify(error.message, true);
    }
  }
  emptyReader() {
    $('document-name').textContent = '尚无资料';
    $('document-warning').hidden = true;
    $('location-status').textContent = '';
    $('viewer').className = 'textViewer';
    $('viewer').replaceChildren(node('p', 'empty-state', state.folder ? (state.folder.online ? '暂无可用资料，请同步文件夹。' : '课程文件夹离线。恢复连接，或使用上次同步的快照。') : '这门课程还没有资料。通过“文件 → 在此项目中添加资料”继续。'));
    this.controls();
  }
  controls() {
    const ready = Boolean(state.document && state.reader?.ready && !state.reader.destroyed);
    for (const id of ['zoom-in', 'zoom-out', 'fit-width', 'summary', 'delete-document']) $(id).disabled = !ready;
    $('translation-toggle').disabled = !state.course;
    $('delete-document').textContent = state.folder ? '从课程隐藏' : '删除';
    $('delete-document').disabled = !state.document || (!state.folder && !ready);
    this.menu.setAvailable(Boolean(state.course));
    const canChat = Boolean(state.course && (!state.folder || state.folder.online || state.offlineSnapshot) && (!state.document || ready || state.folder));
    $('question').disabled = !canChat;
    this.updateSendButton();
    if (!ready) $('context-label').textContent = state.course ? '当前课程全部资料' : '先选择课程';
    document.dispatchEvent(new Event('workspacechange'));
  }
  updateSendButton() {
    const button = $('send'), busy = this.chatRun.busy;
    const stopping = busy && !this.chatRun.current.accepts();
    const label = stopping ? '正在停止' : busy ? '停止生成' : '发送';
    button.type = busy ? 'button' : 'submit';
    button.title = label;
    button.setAttribute('aria-label', label);
    button.classList.toggle('is-running', busy);
    button.disabled = busy ? stopping : $('question').disabled || !$('question').value.trim();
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
    const doc = state.documents.find(doc => doc.id === source.document_id);
    if (source.source_state || !doc) return notify('原资料不可用，历史来源仍保留。', true);
    if (doc.revision && source.revision !== doc.revision) return notify('引用来自旧版资料，无法跳到当前页码。', true);
    if (state.folder && !state.folder.online && !state.offlineSnapshot) return notify('先恢复连接或开启上次同步的快照。', true);
    this.selection.clear();
    $('workspace').dataset.mobilePane = 'reader';
    if (state.document?.id === source.document_id && state.reader?.ready && !doc.revision) state.reader.scrollToSource(source);
    else await this.loadDocument(source.document_id, source);
  }
  startStudyTask(task) {
    if (this.chatRun.busy) { notify('请先停止或等待当前回复。', true); return false; }
    if (!state.course || (state.folder && !state.folder.online && !state.offlineSnapshot)) { notify('请先恢复课程资料连接或开启快照。', true); return false; }
    $('workspace').dataset.mobilePane = 'chat';
    this.send('ask', '学习任务：' + task.title, null, task.id);
    return true;
  }
  async send(action, question = '', selection = undefined, studyTaskId = null, selected = null, resume = null) {
    if (!state.course || (!resume && state.folder && !state.folder.online && !state.offlineSnapshot) || this.chatRun.busy) return;
    if (!resume && !studyTaskId && state.document && !state.reader?.ready && (!state.folder || action !== 'ask')) return;
    if (!resume && action === 'ask' && !question.trim()) return notify('请输入问题。', true);
    const courseId = state.course.id;
    const location = selection !== undefined ? selection : (state.document && state.reader?.ready ? {...state.reader.getVisibleLocation(), document_id: state.document.id, revision: state.document.revision, selected_text: ''} : null);
    const input = $('question').value;
    const manual = action === 'ask' && !studyTaskId;
    const chosen = selected ?? (manual ? this.skills.selected : []);
    const prompt = node('article', 'message user');
    if (chosen.length) prompt.append(tags(chosen));
    prompt.append(node('div', 'message-body', question || (action === 'summary' ? '总结当前页' : '课程问题')));
    const article = node('article', 'message assistant');
    const progress = node('div', 'muted', '正在准备上下文…'), body = node('div', 'message-body', '');
    progress.setAttribute('role', 'status');
    article.append(progress, body);
    const messages = $('messages');
    messages.append(prompt, article);
    messages.scrollTop = messages.scrollHeight;
    let replyText = '', renderTimer;
    const paintReply = () => {
      clearTimeout(renderTimer);
      renderTimer = undefined;
      if (!body.isConnected) return;
      renderMarkdown(body, replyText);
      messages.scrollTop = messages.scrollHeight;
    };
    const run = this.chatRun.start(courseId, location, {action, question, persist: true, resume_run_id: resume || undefined, mode: state.agentMode, offline_snapshot: state.offlineSnapshot,
      ...(chosen.length ? {skill_ids: chosen.map(s => s.id)} : {}),
      ...(studyTaskId ? {study_task_id: studyTaskId} : {})}, event => {
      if (event.type==='budget') this.models.paint(event.data);
      if (event.type==='snapshot') {
        replyText=event.data.text;
        progress.textContent=progressLabel({type:'stage',data:{name:event.data.stage}}) || '正在生成…';
        for (const s of event.data.skills.filter(s=>s.source==='auto')) article.append(tags([s]));
        paintReply();
      }
      if (event.type === 'delta') {
        replyText += event.data.text;
        renderTimer ??= setTimeout(paintReply, 80);
      }
      if (event.type === 'skill' && event.data.source === 'auto') article.append(tags([event.data]));
      const label = progressLabel(event);
      if (label) progress.textContent = label;
      if (event.type === 'start' && studyTaskId) this.studyPlan.refresh();
      if (event.type === 'start') progress.textContent = event.data.material_notice || (event.data.mode === 'demo' ? '演示模式，未连接 AI' : '正在生成…');
      messages.scrollTop = messages.scrollHeight;
    });
    this.controls();
    try {
      await run.result;
      if (run.accepts()) {
        await this.conversation.refreshHistory();
        if (manual && run.accepts() && $('question').value === input && chosen === this.skills.selected) {
          this.composerInput.setValue(''); this.skills.reset();
        }
      }
    } catch (error) {
      if (!run.owns()) return;
      paintReply();
      if (error.name === 'AbortError') { progress.textContent = '生成已停止，未保存未完成回复。'; }
      else {
        progress.textContent = error.message; notify(error.message, true);
        const retry = node('button', 'quiet', '重试');
        retry.onclick = () => {
          if (this.chatRun.busy || state.course?.id !== courseId) return;
          prompt.remove(); article.remove();
          this.send(action, question, location, studyTaskId, chosen);
        };
        article.append(retry);
      }
    }
    finally {
      clearTimeout(renderTimer);
      if (this.chatRun.finish(run)) { this.controls(); this.models.schedule(); }
    }
  }
  async deleteDocument() {
    const doc = state.document;
    if (!doc) return;
    const linked = Boolean(doc.revision);
    if (!confirm(linked ? `从课程隐藏“${doc.name}”？磁盘原件会保留。` : `删除“${doc.name}”？聊天会保留，来源将标记为“原资料已删除”。`)) return;
    const ticket = this.version;
    try {
      this.selection.clear();
      await this.releaseReader();
      if (linked) await folderRequest(coursePath(doc.course_id, 'folder/hidden/' + doc.id), 'POST', {});
      else await api(`/api/documents/${doc.id}`, {method: 'DELETE'});
      if (ticket === this.version && state.course?.id === doc.course_id) await this.load(doc.course_id, undefined, state.offlineSnapshot);
      await this.onCoursesChanged();
      notify(linked ? '资料已从课程隐藏。' : '资料已删除，聊天已保留。');
    } catch (error) { notify(error.message, true); if (ticket === this.version && state.course?.id === doc.course_id) await this.loadDocument(doc.id); }
  }
  async leave() {
    this.menu.reset(); this.menu.setAvailable(false); this.skills.reset();
    this.chatRun.reset('detach');
    const ticket = ++this.version; this.documentVersion++;
    this.selection.clear(); this.conversation.clear(); this.overview.clear(); this.studyPlan.clear();
    await this.releaseReader();
    if (ticket !== this.version) return;
    state.course = state.document = null; state.documents = [];
    state.folder = null; state.offlineSnapshot = false;
    this.renderFolderStatus();
  }
}

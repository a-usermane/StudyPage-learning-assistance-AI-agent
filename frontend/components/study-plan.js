import {$, node, notify, locationLabel} from '../shared/dom.js';
import {api, post, coursePath} from '../services/client.js';
import {state} from '../state/store.js';
import {ComposerPlanMenu} from './composer-plan-menu.js';

const generating = run => ['queued', 'running'].includes(run?.status);
const priority = {high: '高', medium: '中', low: '低'};
const list = (tag, rows) => { const element = node(tag); element.append(...rows); return element; };
function button(label, action, className = 'quiet') {
  const el = node('button', className, label);
  el.type = 'button'; el.onclick = action;
  return el;
}

export class StudyPlan {
  constructor({startTask, navigate}) {
    this.startTask = startTask; this.navigate = navigate;
    this.entry = $('study-plan-open'); this.dialog = $('study-plan-dialog');
    this.supplement = $('study-plan-supplement');
    this.menu = new ComposerPlanMenu(() => this.refresh());
    this.entry.onclick = () => this.open();
    const refreshPreview = () => { if (!this.timer && !this.busy && this.courseId) this.refresh(); };
    this.entry.addEventListener('pointerenter', refreshPreview);
    this.entry.addEventListener('focus', refreshPreview);
    $('study-plan-close').onclick = () => this.dialog.close();
    $('study-plan-generate').onclick = () => this.generate();
    $('study-plan-save-supplement').onclick = () => this.mutate(() => this.save());
    $('study-plan-cancel').onclick = () => this.mutate(() => post(this.path('runs/' + this.value.run.run_id + '/cancel'), {}));
    $('study-plan-publish').onclick = () => {
      const draft = this.value?.draft;
      if (!draft || draft.stale) return;
      this.mutate(() => post(this.path('publish'), {draft_id: draft.id}));
    };
    this.supplement.oninput = () => this.renderControls();
    this.dialog.addEventListener('close', () => this.entry.focus({preventScroll: true}));
    document.addEventListener('overviewchange', event => {
      if (this.courseId === event.detail && this.dialog.open) this.refreshOverview();
    });
    this.clear();
  }
  clear() {
    clearTimeout(this.timer); this.timer = null;
    this.epoch = (this.epoch || 0) + 1;
    this.sequence = 0; this.planStamp = this.draftStamp = null;
    this.controller?.abort();
    this.controller = new AbortController();
    this.courseId = this.value = this.overview = null;
    this.busy = false; this.loadedSupplement = this.supplement.value = '';
    this.supplementVersion = 0; this.error = '';
    this.menu.reset();
    if (this.dialog.open) this.dialog.close();
    this.render();
  }
  load(id) {
    this.clear(); this.courseId = id; this.render(); this.refresh();
  }
  path(path = '') {
    return coursePath(this.courseId, 'study-plan' + (path ? '/' + path : ''));
  }
  async refresh() {
    if (!this.courseId) return;
    clearTimeout(this.timer); this.timer = null;
    const ticket = this.epoch, sequence = ++this.sequence;
    try {
      const value = await api(this.path(), {signal: this.controller.signal});
      if (ticket !== this.epoch || sequence !== this.sequence) return;
      if (this.supplement.value === this.loadedSupplement) {
        this.loadedSupplement = this.supplement.value = value.supplement;
        this.supplementVersion = value.supplement_version;
      }
      this.value = value;
      this.error = '';
      this.render();
      if (generating(value.run)) this.timer = setTimeout(() => this.refresh(), 900);
    } catch (error) {
      if (ticket !== this.epoch || sequence !== this.sequence || error.name === 'AbortError') return;
      this.error = error.message; this.render();
      if (generating(this.value?.run)) this.timer = setTimeout(() => this.refresh(), 1800);
    }
  }
  async refreshOverview() {
    const ticket = this.epoch;
    const overview = await api(coursePath(this.courseId, 'overview'), {signal: this.controller.signal}).catch(() => null);
    if (ticket === this.epoch) { this.overview = overview; this.renderOverview(); }
  }
  open() {
    if (!this.courseId) return;
    this.menu.close();
    if (!this.dialog.open) this.dialog.showModal();
    this.refresh(); this.refreshOverview();
  }
  async mutate(write) {
    if (!this.value || this.busy) return;
    const ticket = this.epoch;
    this.busy = true; this.renderControls();
    try { await write(); if (ticket === this.epoch) await this.refresh(); }
    catch (error) { if (ticket === this.epoch) { await this.refresh(); notify(error.message, true); } }
    finally { if (ticket === this.epoch) { this.busy = false; this.renderControls(); } }
  }
  async save() {
    const text = this.supplement.value.trim(), ticket = this.epoch;
    if (text === this.loadedSupplement) return;
    const value = await api(this.path('supplement'), {
      method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({text, expected_version: this.supplementVersion})
    });
    if (ticket === this.epoch) {
      this.supplement.value = this.loadedSupplement = value.supplement;
      this.supplementVersion = value.supplement_version;
    }
  }
  generate() {
    const ticket = this.epoch;
    this.mutate(async () => {
      await this.save();
      if (ticket === this.epoch) await post(this.path('runs'), {mode: state.agentMode});
    });
  }
  begin(task) {
    if (!task) return;
    if (!this.startTask(task)) return;
    this.menu.close();
    if (this.dialog.open) this.dialog.close();
  }
  renderControls() {
    const value = this.value;
    const blocked = !value || this.busy;
    const running = generating(value?.run);
    const dirty = this.supplement.value.trim() !== this.loadedSupplement;
    this.supplement.disabled = blocked;
    $('study-plan-generate').disabled = blocked || running;
    $('study-plan-save-supplement').disabled = blocked || !dirty;
    $('study-plan-cancel').hidden = !running;
    $('study-plan-cancel').disabled = blocked;
    $('study-plan-publish').hidden = !value?.draft;
    $('study-plan-publish').disabled = blocked || running || dirty || Boolean(value?.draft?.stale);
  }
  render() {
    const value = this.value, progress = value?.progress, active = value?.active;
    this.entry.disabled = !this.courseId;
    this.menu.setAvailable(Boolean(this.courseId));
    const fallback = this.error || (this.courseId && !value ? '正在读取学习计划…' : '尚未生成计划');
    const totals = active ? ('已完成 ' + progress.completed + ' / ' + progress.total + ' 项（' + progress.percent + '%）') : fallback;
    $('study-plan-mini-text').textContent = totals;
    $('study-plan-mini-current').textContent = '正在学习：' + (progress?.current?.title || '—');
    $('study-plan-mini-next').textContent = '下一项：' + (progress?.next?.title || '—');
    for (const id of ['study-plan-mini-bar', 'study-plan-bar']) {
      const bar = $(id);
      bar.hidden = !active; bar.value = progress?.percent || 0;
    }
    $('study-plan-progress-text').textContent = totals;
    const run = value?.run;
    const coverage = run?.coverage?.total_pages !== undefined ? run.coverage : active?.coverage;
    const coverageText = coverage ? (coverage.user_only ? '依据仅为用户补充。' :
      '可读取正文：' + coverage.read_pages + ' / ' + coverage.total_pages + ' 页或文本段。' +
      (coverage.unread_pages?.length ? ' 无正文位置：' + coverage.unread_pages.slice(0, 6).map(p => p.name + ' · ' + p.page).join('、') +
        (coverage.unread_pages.length > 6 ? ' 等 ' + coverage.unread_pages.length + ' 处。' : '。') : '')) : '';
    $('study-plan-status').textContent = [this.error, value?.stale && '资料或考纲补充已变化，建议更新计划。',
      run?.detail, coverageText].filter(Boolean).join(' ');
    const planStamp = JSON.stringify([active?.id, progress, active ? '' : fallback]);
    const draftStamp = JSON.stringify([value?.draft?.id, value?.draft?.stale, value?.draft?.kept_progress, value?.draft?.lost_progress]);
    if (planStamp !== this.planStamp) { this.renderPlan(active, fallback); this.planStamp = planStamp; }
    if (draftStamp !== this.draftStamp) { this.renderDraft(value?.draft); this.draftStamp = draftStamp; }
    this.renderOverview();
    this.renderControls();
  }
  renderOverview() {
    const overview = this.overview;
    $('study-plan-overview').textContent = overview?.main_content
      ? [overview.fields.join('、'), overview.main_content, overview.stale && '（课程概况待更新）'].filter(Boolean).join(' · ')
      : '暂无课程概况。可通过侧栏的「课程概况」查看或更新。';
  }
  sourceButtons(sources) {
    const container = node('div', 'plan-sources');
    for (const source of sources) {
      const document = state.documents.find(doc => doc.id === source.document_id);
      const position = document?.extension === '.pptx' ? '幻灯片 ' + source.page_start : locationLabel(source);
      const label = source.name + ' · ' + position;
      if (document?.revision && document.revision !== source.revision) container.append(node('span', 'muted', label + '（引用来自旧版）'));
      else if (document) container.append(button(label, () => { this.dialog.close(); this.navigate(source); }));
      else container.append(node('span', 'muted', label + '（原资料已删除）'));
    }
    return container;
  }
  renderItems(plan) {
    const exam = plan?.exam || [], topics = plan?.topics || [];
    const examList = exam.length ? list('ul', exam.map(row => {
      const item = node('li');
      item.append(node('strong', '', row.scope + (row.weight ? ' · ' + row.weight : '')),
        node('p', '', '“' + row.quote + '”'), row.origin === 'user'
          ? node('small', 'muted', '来源：用户补充') : this.sourceButtons(row.sources));
      return item;
    })) : node('p', 'muted', plan ? '未找到明确考纲。' : '生成计划后显示考纲依据。');
    const topicList = topics.length ? list('ul', topics.map(topic => {
      const row = node('li'), details = node('details'), summary = node('summary', '', topic.title + ' · ' + priority[topic.priority] + '优先级');
      details.append(summary, node('p', '', topic.description), node('p', 'muted', '依据：' + topic.reason),
        topic.sources.length ? this.sourceButtons(topic.sources) : node('small', 'muted', '来源：用户补充'));
      row.append(details); return row;
    })) : node('p', 'muted', '生成计划后显示知识点和资料位置。');
    return {examList, topicList};
  }
  async toggleTask(task, input) {
    const {checked} = input;
    const epoch = this.epoch;
    await this.mutate(() => api(this.path('tasks/' + task.id + '/progress'), {
      method: 'PATCH', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({status: checked ? 'completed' : 'pending'})
    }));
    if (epoch === this.epoch && input.isConnected) {
      input.checked = this.value?.progress.completed_ids.includes(task.id) ?? false;
    }
  }
  renderTasks(container, plan, emptyMessage, compact = false) {
    const completed = new Set(this.value?.progress.completed_ids);
    const focused = container.contains(document.activeElement) ? document.activeElement : null;
    let restoreFocus;
    const tasks = (plan?.tasks || []).map(task => {
      const li = node('li', 'plan-task');
      const active = this.value?.progress.current?.id === task.id;
      const label = node('label'), input = node('input', 'plan-task-checkbox');
      input.type = 'checkbox'; input.checked = completed.has(task.id);
      input.setAttribute('aria-label', '标记完成：' + task.title);
      input.dataset.taskId = task.id; input.dataset.taskAction = 'complete';
      input.onchange = () => this.toggleTask(task, input);
      label.append(input, node('strong', '', task.title));
      if (compact && active) label.append(node('small', 'plan-task-current', '正在学习'));
      const body = node('div', 'plan-task-body');
      body.append(label);
      if (!compact) body.append(node('small', 'muted', (active ? '◉ 正在学习 · ' : '') + task.goal));
      const start = button(active ? '继续讲解' : '开始讲解', () => this.begin(task));
      start.dataset.taskId = task.id; start.dataset.taskAction = 'start';
      if (focused?.dataset.taskId === task.id) restoreFocus = focused.dataset.taskAction === 'start' ? start : input;
      li.append(body, start);
      return li;
    });
    container.replaceChildren(tasks.length ? list('ol', tasks) : node('p', 'muted', emptyMessage));
    restoreFocus?.focus({preventScroll: true});
  }
  renderPlan(plan, fallback) {
    this.renderTasks($('study-plan-tasks'), plan, '生成并发布草稿后，即可开始记录进度。');
    const empty = this.value ? '暂无待办。请在侧栏「学习进度」生成并发布计划。' : fallback;
    this.renderTasks($('composer-plan-tasks'), plan, empty, true);
    const {examList, topicList} = this.renderItems(plan);
    $('study-plan-exam').replaceChildren(examList);
    $('study-plan-topics').replaceChildren(topicList);
  }
  renderDraft(draft) {
    const area = $('study-plan-draft');
    area.hidden = !draft; area.replaceChildren();
    if (!draft) return;
    const names = {added: '新增', changed: '修改', removed: '移除', retained: '目标匹配'};
    for (const [key, title] of Object.entries(names)) {
      const rows = draft.changes[key];
      if (rows.length) area.append(node('p', '', title + '（' + rows.length + '）：' + rows.join('、')));
    }
    if (draft.outline_changed?.exam || draft.outline_changed?.topics) area.append(node('p', 'muted',
      [draft.outline_changed.exam && '考纲有变化', draft.outline_changed.topics && '知识点大纲有变化'].filter(Boolean).join('；')));
    area.append(node('p', 'muted', '已完成项：可保留 ' + draft.kept_progress + ' 项；不会带入 ' + draft.lost_progress + ' 项。'));
    if (draft.stale) area.append(node('p', 'muted', '草稿依赖的信息已变化，请重新生成。'));
    const {examList, topicList} = this.renderItems(draft);
    area.append(node('h4', '', '待办预览'), list('ol', draft.tasks.map(task => node('li', '', task.title + '：' + task.goal))),
      node('h4', '', '考纲预览'), examList, node('h4', '', '知识点预览'), topicList);
  }
}

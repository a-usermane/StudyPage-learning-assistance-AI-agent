import {runDetails} from './run-summary.js';
import {$, node, notify, locationLabel} from '../shared/dom.js';
import {api, coursePath} from '../services/client.js';
import {registerTextBody} from '../services/text-sources.js';
import {tags} from './skill-tags.js';
import {renderMarkdown} from '../shared/markdown.js';

export class Conversation {
  constructor(onSource) {
    this.onSource = onSource;
    this.courseId = null;
    this.historyVersion = 0;
  }
  sourceButton(source) {
    source = source.source || source;
    if (source.kind === 'note') {
      const snapshot = node('span', 'source-button', '笔记来源 · 暂不可打开');
      if (source.selected_text) snapshot.title = source.selected_text;
      return snapshot;
    }
    const generic = source.kind === 'message';
    const button = node('button', 'source-button', generic ? '↗ ' + (source.name || '对话消息')
      : source.document_id ? `↗ ${source.name} · ${locationLabel(source)}` : `${source.name || '来源快照'} · 原资料已删除`);
    if (source.document_id && source.line_start) button.textContent = '↗ ' + source.name + ' · 第 ' + source.line_start + '–' + source.line_end + ' 行';
    if (source.source_state) button.textContent = source.name + ' · ' + ({old: '引用来自旧版', hidden: '已从课程隐藏', missing: '原文件缺失', failed: '原文件不可用'}[source.source_state] || '原文件不可用');
    button.disabled = !generic && (!source.document_id || Boolean(source.source_state));
    button.onclick = () => this.onSource(source).catch(error => notify(error.message, true));
    return button;
  }
  async load(courseId) {
    this.courseId = courseId;
    $('messages').replaceChildren(node('p', 'empty-state', '正在读取课程记录…'));
    await this.refreshHistory();
  }
  async refreshHistory() {
    const id = this.courseId, version = ++this.historyVersion;
    if (!id) return;
    const messages = await api(coursePath(id, 'messages'));
    if (this.courseId !== id || version !== this.historyVersion) return;
    const container = $('messages'); container.replaceChildren();
    if (!messages.length) {
      container.append(node('div', 'chat-intro', '从一个问题开始'),
        node('p', 'empty-state', '阅读资料后选中文字提问，或在下方输入问题。切换文件时，这门课程的对话会保留。'));
    }
    for (const message of messages) {
      const article = node('article', 'message ' + message.role);
      article.dataset.messageId = message.id;
      if (message.role === 'assistant' && message.mode === 'demo') article.append(node('span', 'demo-badge', '演示模式，未连接 AI'));
      const body = node('div', 'message-body');
      let projectRange = null;
      if (message.role === 'assistant') projectRange = renderMarkdown(body, message.content);
      else body.textContent = message.content;
      if (message.role === 'user' && message.skills?.length) article.append(tags(message.skills));
      article.append(registerTextBody(body, 'message', message.id, id, 'content', projectRange));
      if (message.role === 'assistant' && message.skills?.length) article.append(tags(message.skills));
      const actions = node('div', 'message-actions');
      const citations = message.citations?.length ? message.citations : (message.source || message.document_id || message.name !== '课程问答' ? [message] : []);
      if (message.source?.kind === 'note' && !citations.some(citation => (citation.source || citation).kind === 'note')) {
        actions.append(this.sourceButton(message.source));
      }
      for (const citation of citations) actions.append(this.sourceButton(citation));
      article.append(actions);
      if (message.role === 'assistant' && message.run_summary) article.append(runDetails(message.run_summary));
      container.append(article);
    }
    container.scrollTop = container.scrollHeight;
  }
  async navigateSource(source) {
    if (source.kind !== 'message') return;
    await this.refreshHistory();
    const target = [...$('messages').querySelectorAll('[data-message-id]')].find(el => el.dataset.messageId === source.id);
    if (!target) return notify('原消息已不存在，选区文字快照仍保留在记录中。', true);
    target.scrollIntoView({block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
    target.classList.add('source-highlight');
    setTimeout(() => target.classList.remove('source-highlight'), 1800);
  }
  clear() {
    this.courseId = null;
    this.historyVersion++;
  }
}

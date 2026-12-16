import {$, positionFloating} from '../shared/dom.js';
import {state} from '../state/store.js';
import {FoldedInput} from './input.js';
import {selectionActions} from './selection-state.js';
const titles = {translate: '翻译', explain: '解释', ask: '提问'};
const prompts = {translate: '对这段翻译提问…', explain: '继续询问这段内容…', ask: '输入你的问题…'};
export class SelectionPopup {
  constructor(handlers) {
    this.handlers = handlers;
    this.input = new FoldedInput({entry: $('popup-input-entry'), editor: $('popup-editor'),
      question: $('popup-question'), collapse: $('popup-collapse'),
      onExpand: () => handlers.expand(), onCollapse: () => handlers.collapse()});
    const tabs = [...document.querySelectorAll('[data-popup-action]')];
    for (const [index, button] of tabs.entries()) {
      button.onclick = () => handlers.switch(button.dataset.popupAction);
      button.onkeydown = event => {
        const delta = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
        if (!delta && !['Home', 'End'].includes(event.key)) return;
        event.preventDefault();
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (index + delta + tabs.length) % tabs.length;
        tabs[next].focus(); handlers.switch(tabs[next].dataset.popupAction);
      };
    }
    $('popup-question').oninput = event => handlers.draft(event.target.value);
    $('popup-form').onsubmit = event => { event.preventDefault(); handlers.submit(); };
    $('popup-question').onkeydown = event => {
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); handlers.submit(); }
    };
    $('popup-stop').onclick = () => handlers.stop();
    $('popup-retry').onclick = () => handlers.retry();
    $('popup-detail').onclick = () => handlers.detail();
    $('popup-close').onclick = () => handlers.close();
    $('popup-copy').onclick = () => handlers.copy();
    $('popup-transfer').onclick = () => handlers.transfer();
    $('popup-original').ontoggle = () => {
      $('popup-quote-summary').textContent = $('popup-original').open ? '收起原文与来源' : '展开原文与来源';
      this.reposition();
    };
    this.resize = new ResizeObserver(() => this.reposition());
    this.resize.observe($('selection-popup'));
  }
  hide() { this.switchAnimation?.cancel(); $('selection-popup').hidden = true; this.session = null; this.previousAction = null; $('popup-original').open = false; }
  reposition() {
    if (this.session && !$('selection-popup').hidden) positionFloating($('selection-popup'), this.session.source.rect);
  }
  render(session) {
    const changedAction = this.session === session && this.previousAction && this.previousAction !== session.action;
    if (this.session !== session) $('popup-original').open = false;
    this.session = session;
    const {action, current, source} = session;
    const result = current.result;
    const busy = current.status === 'loading';
    document.querySelector('.popup-tabs').style.setProperty('--active-tab', String(selectionActions.indexOf(action)));
    for (const button of document.querySelectorAll('[data-popup-action]')) {
      const active = button.dataset.popupAction === action;
      button.setAttribute('aria-selected', String(active)); button.tabIndex = active ? 0 : -1;
      button.classList.toggle('active', active);
    }
    $('popup-title').textContent = titles[action];
    $('popup-panel').setAttribute('aria-labelledby', 'popup-tab-' + action);
    $('popup-quote').textContent = source.selected_text;
    $('popup-quote-summary').textContent = $('popup-original').open ? '收起原文与来源' : '展开原文与来源';
    const displayContent = content => content?.replace(/^演示模式，未连接 AI\s*/, '') || '';
    $('popup-answer').textContent = current.status === 'loading' ? (current.progress || current.stage || '正在生成回复…')
      : current.error || displayContent(result?.content) || '点击下方输入框，提出关于这段内容的问题。';
    $('popup-answer').classList.toggle('is-hint', !result && !current.error);
    $('popup-answer').setAttribute('aria-busy', String(current.status === 'loading'));
    $('popup-material-notice').textContent = result?.material_notice || (source.revision && state.offlineSnapshot ? '使用上次同步的资料快照' : '');
    $('popup-material-notice').hidden = !$('popup-material-notice').textContent;
    $('popup-demo').hidden = (current.status === 'loading' ? current.mode : result?.mode) !== 'demo';
    $('popup-retry').hidden = current.status !== 'error';
    $('popup-stop').hidden = current.status !== 'loading';
    $('popup-detail').hidden = action !== 'explain';
    $('popup-detail').disabled = busy;
    $('popup-detail').textContent = current.detailed ? '重新详细解释' : '详细解释';
    $('popup-title').textContent = action === 'explain' && current.detailed ? '详细解释' : titles[action];
    const citations = result?.citations?.length ? result.citations : [result?.citation || source];
    $('popup-source').replaceChildren(...citations.map(item => this.handlers.sourceButton(item)));
    $('popup-question-snapshot').hidden = action !== 'ask' || !current.result;
    $('popup-question-snapshot').textContent = '问题：' + current.question;
    this.input.render({expanded: current.expanded, value: current.draft, placeholder: prompts[action], busy});
    $('popup-submit').disabled = busy;
    $('popup-transfer').disabled = !result || busy;
    $('popup-copy').disabled = !result?.content || busy;
    positionFloating($('selection-popup'), source.rect);
    if (current.expanded) this.input.growQuestion.resize();
    if (changedAction) {
      this.switchAnimation?.cancel();
      if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
        this.switchAnimation = $('popup-result-content').animate([
          {opacity: .4, transform: 'translateY(4px)'}, {opacity: 1, transform: 'translateY(0)'}
        ], {duration: 160, easing: 'ease-out'});
      }
    }
    this.previousAction = action;
  }
}

import {$, node} from '../shared/dom.js';
import {hasPromptDraft} from '../services/prompt-settings.js';

export function installDesktop(workspace) {
  let pageReady = false;
  function connect() {
    const control = window.pywebview?.api?.control;
    if (!control || document.body.classList.contains('desktop')) return;
    document.body.classList.add('desktop');
    const bar = document.querySelector('.topbar');
    const title = bar.querySelector('.top-title');
    title.textContent = 'StudyPage';
    const group = node('div', 'window-controls');
    for (const [command, label, icon] of [['minimize', '最小化', '−'], ['maximize', '最大化', '□'], ['close', '关闭', '×']]) {
      const button = node('button', 'window-' + command, icon);
      button.title = label;
      button.setAttribute('aria-label', label);
      button.onclick = () => control(command);
      group.append(button);
    }
    const sync = () => {
      const max = document.body.classList.contains('maximized');
      const button = group.querySelector('.window-maximize');
      button.title = max ? '还原' : '最大化';
      button.setAttribute('aria-label', button.title);
      button.textContent = max ? '❐' : '□';
    };
    new MutationObserver(sync).observe(document.body, {attributes:true, attributeFilter:['class']});
    sync();
    bar.append(group);
    bar.addEventListener('mousedown', event => {
      if (event.button !== 0 || ![bar,title].includes(event.target)) return;
      event.preventDefault();
      control(event.detail === 2 ? 'maximize' : 'move');
    });
    for (const side of ['n','s','e','w','ne','nw','se','sw']) {
      const grip = node('div', 'window-grip ' + side);
      grip.style.cursor = side + '-resize';
      grip.onmousedown = e => { if (!e.button) { e.preventDefault(); control(side); } };
      document.body.append(grip);
    }
    window.studyDirty = () => Boolean(
      $('question').value.trim() || workspace.overview.dirty ||
      hasPromptDraft() || workspace.studyPlan.supplement.value.trim() !== workspace.studyPlan.loadedSupplement ||
      [...document.querySelectorAll('dialog[open]')].some(dialog => dialog.hasPendingChanges?.())
    );
    if (pageReady) control('ready');
  }
  window.addEventListener('pywebviewready', connect, {once:true});
  connect();
  return () => {
    pageReady = true;
    if (document.body.classList.contains('desktop')) window.pywebview.api.control('ready');
  };
}

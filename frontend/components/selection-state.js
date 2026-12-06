// One selected source owns all operation tabs. No DOM or transport dependency.
export const selectionActions = ['translate', 'explain', 'ask'];
export class SelectionSession {
  constructor(source, courseId) {
    this.source = source; this.courseId = courseId; this.action = 'translate';
    this.sessionId = globalThis.crypto?.randomUUID?.() || ('selection-' + Date.now() + '-' + Math.random().toString(16).slice(2));
    this.tabs = Object.fromEntries(selectionActions.map(action => [action, {
      result: null, status: 'idle', error: '', draft: '', expanded: false, question: '', detailed: false
    }]));
  }
  get current() { return this.tabs[this.action]; }
  switch(action) {
    if (!selectionActions.includes(action)) throw new Error('无效的弹窗状态');
    this.action = action;
  }
  complete(action, result, question = '') {
    Object.assign(this.tabs[action], {result, question, status: 'ready', error: ''});
  }
}

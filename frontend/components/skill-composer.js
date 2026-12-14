import {$, node, notify} from '../shared/dom.js';
import {extensions, matches, commandAt} from '../services/extensions.js';
import {state} from '../state/store.js';
import {tags} from './skill-tags.js';

function choice(item, hint) {
  const button = node('button', 'skill-choice');
  button.type = 'button';
  const main = node('span');
  main.append(node('strong', '', item.id), node('small', '', item.description));
  button.append(node('span', '', '◇'), main, node('span', '', hint));
  return button;
}

export class SkillComposer {
  constructor(menu, input) {
    this.menu = menu;
    this.input = input;
    this.selected = [];
    this.popup = $('skill-options');
    this.panel = $('composer-tools-panel');
    extensions.addEventListener('change', () => this.render());
    input.addEventListener('input', event => {
      if (!event.isComposing && !this.composing) this.suggest();
    });
    input.addEventListener('compositionstart', () => { this.composing = true; this.hide(); });
    input.addEventListener('compositionend', () => { this.composing = false; this.suggest(); });
    input.addEventListener('blur', () => this.hide());
    input.addEventListener('click', () => this.hide());
    document.addEventListener('composerchange', () => { if (!input.value) this.reset(); });
    this.render();
  }
  get live() { return (state.agentMode || state.agentStatus?.mode) === 'live'; }
  get usable() { return extensions.skills.filter(s => s.mode !== 'off' && s.available); }
  reset() { this.hide(); this.selected = []; this.render(); }
  hide() {
    this.popup.hidden = true;
    this.command = null;
    this.input.setAttribute('aria-expanded', 'false');
    this.input.removeAttribute('aria-activedescendant');
  }
  toggle(item) {
    if (!this.live) return notify('主动调用 Skill 需要启用真实 AI。');
    const present = this.selected.some(s => s.id === item.id);
    this.selected = present ? this.selected.filter(s => s.id !== item.id) : [...this.selected, item];
    this.render();
  }
  render() {
    $('composer-skills').replaceChildren(tags(this.selected, item => {
      this.toggle(item); this.input.focus();
    }));
    const heading = (text, page) => {
      const p = node('p'), link = node('a', '', '管理 ↗');
      link.href = '#/extensions/' + page;
      p.append(node('strong', '', text), link);
      return p;
    };
    const panel = this.panel;
    const scroll = panel.scrollTop;
    panel.replaceChildren(heading('Skills', 'skills'));
    if (!this.live) panel.append(node('p', 'muted', '请在设置中启用真实 AI 后调用 Skill。'));
    if (!this.usable.length) panel.append(node('p', 'muted', '暂无可用 Skill'));
    for (const item of this.usable) {
      const selected = this.selected.some(s => s.id === item.id);
      const button = choice(item, selected ? '✓' : '＋');
      button.disabled = !this.live;
      button.setAttribute('aria-pressed', String(selected));
      button.onclick = () => {
        const index = Array.from(panel.querySelectorAll('button')).indexOf(button);
        this.toggle(item);
        panel.querySelectorAll('button')[index]?.focus({preventScroll: true});
      };
      panel.append(button);
    }
    panel.append(heading('MCP', 'mcp'));
    for (const server of extensions.servers) {
      const p = node('p'), info = server.connection.tools || server.approved || server.tools;
      p.append(node('span', '', (server.local_name||server.id) + (info.length?' · ' + info.join('、'):'')),
        node('small', '', !server.authorized?'待授权':!server.enabled ? '已停用' : server.connection.state === 'error' ? '连接失败' : '已启用'));
      panel.append(p);
    }
    if (!extensions.servers.length) panel.append(node('p', 'muted', '未配置服务'));
    panel.append(heading('插件', 'plugins'));
    panel.scrollTop = scroll;
  }
  suggest() {
    this.hide();
    const {value, selectionStart, selectionEnd} = this.input;
    const command = commandAt(value, selectionStart, selectionEnd);
    if (!command) return;
    if (!this.live) {
      if (!command.query) notify('主动调用 Skill 需要启用真实 AI。');
      return;
    }
    this.items = matches(this.usable, command.query);
    if (!this.items.length) return;
    this.menu.close();
    this.command = command;
    this.popup.replaceChildren();
    this.items.forEach((item, index) => {
      const button = choice(item, 'Tab');
      button.tabIndex = -1;
      button.id = 'skill-option-' + index;
      button.setAttribute('role', 'option');
      button.onpointerdown = event => event.preventDefault();
      button.onclick = () => this.pick(index);
      this.popup.append(button);
    });
    this.popup.hidden = false;
    this.input.setAttribute('aria-expanded', 'true');
    this.highlight(0);
  }
  highlight(index) {
    this.index = (index + this.items.length) % this.items.length;
    [...this.popup.children].forEach((el, i) => el.setAttribute('aria-selected', String(i === this.index)));
    const active = this.popup.children[this.index];
    this.input.setAttribute('aria-activedescendant', active.id);
    active.scrollIntoView({block: 'nearest'});
  }
  pick(index) {
    if (!this.command) return;
    const item = this.items[index];
    if (!this.selected.some(s => s.id === item.id)) this.toggle(item);
    this.input.setRangeText('', this.command.start, this.command.end, 'end');
    this.hide();
    this.input.dispatchEvent(new Event('input'));
    this.input.focus();
  }
  key(event) {
    if (event.isComposing || this.composing || event.keyCode === 229 || event.ctrlKey ||
        event.metaKey || event.altKey || event.shiftKey) return false;
    const key = event.key;
    if (key === 'Backspace' && !this.input.value && this.selected.length) {
      this.toggle(this.selected.at(-1));
    } else if (this.popup.hidden) return false;
    else if (key === 'Escape') this.hide();
    else if (key === 'ArrowDown' || key === 'ArrowUp') this.highlight(this.index + (key === 'ArrowUp' ? -1 : 1));
    else if (key === 'Tab' || key === 'Enter') this.pick(this.index);
    else if (key === ' ' && this.command.query && [this.items[0].id, this.items[0].display_name || ''].some(s => s.toLowerCase() === this.command.query.toLowerCase())) this.pick(0);
    else {
      if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(key)) this.hide();
      return false;
    }
    event.preventDefault(); event.stopPropagation();
    return true;
  }
}

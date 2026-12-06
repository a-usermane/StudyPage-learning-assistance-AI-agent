import {$} from '../shared/dom.js';

export class ComposerPlanMenu {
  constructor(onOpen) {
    this.toggle = $('composer-menu-toggle');
    this.panel = $('study-plan-composer-menu');
    this.tabs = Array.from(this.panel.querySelectorAll('[role="tab"]'));
    this.onOpen = onOpen;

    this.toggle.addEventListener('click', () => this.panel.hidden ? this.open() : this.close());
    this.tabs.forEach((tab, index) => tab.addEventListener('click', () => this.select(index)));
    this.panel.addEventListener('keydown', event => this.onTabKey(event));
    const closeOutside = event => {
      if (!this.panel.hidden && !this.panel.contains(event.target) && !this.toggle.contains(event.target)) {
        this.close();
      }
    };
    document.addEventListener('pointerdown', closeOutside);
    document.addEventListener('focusin', closeOutside);
    $('chat-form').addEventListener('keydown', event => {
      if (event.key !== 'Escape' || event.isComposing || this.panel.hidden) return;
      event.preventDefault();
      event.stopPropagation();
      this.close();
      this.toggle.focus({preventScroll: true});
    });
    $('chat-form').addEventListener('submit', () => this.close());
  }

  setAvailable(available) {
    if (!available) this.close();
    this.toggle.hidden = !available;
  }

  open() {
    if (this.toggle.hidden) return;
    this.panel.hidden = false;
    this.toggle.setAttribute('aria-expanded', 'true');
    this.tabs.find(tab => tab.tabIndex === 0)?.focus({preventScroll: true});
    this.onOpen();
  }

  close() {
    this.panel.hidden = true;
    this.toggle.setAttribute('aria-expanded', 'false');
  }

  reset() {
    this.close();
    this.select(0);
  }

  select(index) {
    this.tabs.forEach((tab, i) => {
      const active = i === index;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
      $(tab.getAttribute('aria-controls')).hidden = !active;
    });
  }

  onTabKey(event) {
    const index = this.tabs.indexOf(event.target);
    if (index < 0) return;
    const last = this.tabs.length - 1;
    let next;
    switch (event.key) {
      case 'ArrowLeft': next = index ? index - 1 : last; break;
      case 'ArrowRight': next = index === last ? 0 : index + 1; break;
      case 'Home': next = 0; break;
      case 'End': next = last; break;
      default: return;
    }
    event.preventDefault();
    this.select(next);
    this.tabs[next].focus();
  }
}

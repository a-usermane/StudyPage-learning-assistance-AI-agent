import {$, setTabSelection} from '../shared/dom.js';

const sections = ['general', 'prompts'];

export function installSettingsNavigation() {
  for (const name of sections) {
    $('settings-tab-' + name).onkeydown = event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const target = event.key === 'Home' ? 'general' : event.key === 'End' ? 'prompts'
        : sections[(sections.indexOf(name) + 1) % sections.length];
      const tab = $('settings-tab-' + target);
      tab.focus(); location.hash = tab.hash;
    };
  }
}

export function showSettings(name = 'general') {
  const page = $('settings-page');
  const previous = page.dataset.section;
  if (previous === name) return;
  page.scrollTop = 0;
  page.dataset.section = name;
  const previousIndex = sections.indexOf(previous);
  const direction = previousIndex < 0 ? '' : sections.indexOf(name) > previousIndex ? 'forward' : 'back';
  for (const section of sections) {
    setTabSelection($('settings-tab-' + section), $('settings-' + section), section === name, direction);
  }
}

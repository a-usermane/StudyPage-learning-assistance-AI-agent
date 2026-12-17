import {$, setTabSelection} from '../shared/dom.js';
import {showModels} from './models.js';
import {showExtensions} from './extensions.js';

const compact = matchMedia('(max-width: 800px)');
const tabs = () => [...document.querySelectorAll('.settings-nav a')];

function drawer(open) {
  open = compact.matches && open;
  $('settings-toggle').setAttribute('aria-expanded', String(open));
  $('settings-sidebar').hidden = compact.matches && !open;
  $('settings-backdrop').hidden = !open;
  $('content-frame').inert = open;
}

export function installSettingsNavigation(exit) {
  $('settings-back').onclick = $('settings-exit').onclick = exit;
  $('settings-toggle').onclick = () => {
    drawer($('settings-sidebar').hidden);
    if (!$('settings-sidebar').hidden) document.querySelector('.settings-nav [aria-selected=true]').focus();
  };
  $('settings-backdrop').onclick = () => { drawer(false); $('settings-toggle').focus(); };
  compact.addEventListener('change', () => { if (!$('settings-page').hidden) drawer(false); });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !$('settings-backdrop').hidden) $('settings-backdrop').click();
  });
  const items = tabs();
  items.forEach((tab, i) => {
    tab.onclick = () => { if (compact.matches) $('settings-backdrop').click(); };
    tab.onkeydown = event => {
      const offset = {ArrowUp: -1, ArrowDown: 1, ArrowLeft: -1, ArrowRight: 1, Home: -i, End: items.length - i - 1}[event.key];
      if (offset === undefined) return;
      event.preventDefault();
      const next = items[(i + offset + items.length) % items.length];
      next.focus(); location.hash = next.hash;
    };
  });
}

export function closeSettings() {
  drawer(false);
  $('settings-sidebar').hidden = true;
}

export async function showSettings(name = 'general', id) {
  const page = $('settings-page'), items = tabs();
  const selected = items.findIndex(tab => tab.hash === (name === 'general' ? '#/settings' : '#/settings/' + name));
  const previous = items.findIndex(tab => tab.getAttribute('aria-selected') === 'true');
  const direction = previous < 0 || previous === selected ? '' : selected > previous ? 'forward' : 'back';
  page.scrollTop = 0;
  page.dataset.section = name;
  $('settings-title').textContent = items[selected].textContent;
  items.forEach((tab, i) => setTabSelection(tab, $(tab.getAttribute('aria-controls')), i === selected, direction));
  drawer(false);
  if (name === 'models') return showModels();
  if (name !== 'general' && name !== 'prompts') await showExtensions(id);
}

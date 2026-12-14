import {$, node, notify, setTabSelection} from '../shared/dom.js';
import {extensions, change, refreshExtensions} from '../services/extensions.js';
import {refreshAgentStatus} from '../services/agent-settings.js';
import {refreshPromptSettings} from '../services/prompt-settings.js';
import {editSkill, importSkill, modeSelect, button} from '../components/extension-editor.js';

const tabs = ['skills', 'mcp'];
let query = '', previous = '', back = '#/';

export function installExtensions() {
  $('extensions-back').onclick = () => { location.hash = back; };
  tabs.forEach((name, index) => {
    $('ext-' + name).onkeydown = event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const target = event.key === 'Home' ? 0 : event.key === 'End' ? 1 : 1 - index;
      const tab = $('ext-' + tabs[target]);
      tab.focus(); location.hash = tab.hash;
    };
  });
}

async function refresh() {
  await Promise.all([refreshExtensions(), refreshAgentStatus(), refreshPromptSettings()]);
  renderSkills(); renderMcp();
}

function renderSkills() {
  const panel = $('extension-skills');
  const actions = node('div', 'extension-toolbar'), filter = node('input'), rows = node('div');
  filter.type = 'search'; filter.placeholder = '搜索 Skill…'; filter.value = query;
  filter.setAttribute('aria-label', '搜索 Skill');
  actions.append(filter, button('导入 Skill', () => importSkill(refresh)), button('＋ 新建', () => editSkill(null, refresh), 'primary'));
  panel.replaceChildren(actions, rows);
  filter.oninput = () => {
    query = filter.value;
    rows.replaceChildren();
    for (const s of extensions.skills) {
      if (![s.id, s.display_name, s.description].join(' ').toLowerCase().includes(query.trim().toLowerCase())) continue;
      const row = node('article', 'extension-row');
      const details = button('', () => editSkill(s.id, refresh), 'extension-link');
      details.append(node('strong', '', s.id), node('small', '',
        (s.builtin ? s.overridden ? '内置 · 已修改' : '内置' : s.origin.startsWith('github:') ? 'GitHub' : '自定义') +
        (s.owners.length ? ' · ' + s.owners.join('、') : '')), node('span', '', s.description));
      const select = modeSelect(s.mode);
      select.disabled = !s.available;
      select.onchange = async () => {
        select.disabled = true;
        try { await change('skills/' + s.id, {mode: select.value}, 'PUT'); await refresh(); }
        catch (e) { notify(e.message, true); select.value = s.mode; select.disabled = false; }
      };
      row.append(details, s.available ? select : node('span', 'muted', '插件未启用')); rows.append(row);
    }
    if (!rows.children.length) rows.append(node('p', '', '没有匹配的 Skill。'));
  };
  filter.oninput();
}

function renderMcp() {
  const panel = $('extension-mcp');
  panel.replaceChildren(node('p', '', '管理已配置的 MCP 服务。连接测试只发现工具，不执行工具或调用模型。'));
  const states = {available:'连接正常', error:'连接失败', disabled:'已停用', untested:'未测试'};
  for (const server of extensions.servers) {
    const row = node('article', 'extension-row'), details = node('div'), controls = node('div', 'extension-controls');
    const status = node('small', '', states[server.connection.state]);
    const path = 'mcp/' + encodeURIComponent(server.id);
    details.append(node('strong', '', server.id), node('small', '', [server.transport, ...server.owners].join(' · ')),
      node('span', '', '工具白名单：' + server.tools.join('、')), status);
    if (server.connection.tools) details.append(node('span', '', '发现且允许：' + (server.connection.tools.join('、') || '无')));
    if (server.connection.detail) details.append(node('span', 'extension-error', server.connection.detail));
    const toggle = button(server.enabled ? '停用' : '启用', async () => {
      await change(path, {enabled: !server.enabled}, 'PUT'); await refresh();
    });
    toggle.disabled = !server.available;
    const test = button('测试连接', async () => {
      status.textContent = '正在检测…';
      try { await change(path + '/test', {}); await refreshExtensions(); renderMcp(); }
      catch (e) { status.textContent = '测试失败'; throw e; }
    });
    test.disabled = !server.enabled;
    controls.append(toggle, test);
    row.append(details, controls); panel.append(row);
  }
  if (!extensions.servers.length) panel.append(node('p', '', '未配置 MCP 服务。'));
}

export async function showExtensions(name, courseId) {
  if (courseId) back = '#/courses/' + courseId;
  const motion = previous && name !== previous ? name === 'mcp' ? 'forward' : 'back' : '';
  previous = name;
  $('extensions-page').scrollTop = 0;
  for (const tab of tabs) setTabSelection($('ext-' + tab), $('extension-' + tab), tab === name, motion);
  try { await refreshExtensions(); renderSkills(); renderMcp(); }
  catch (e) { notify(e.message, true); }
}

import {$, node, notify, setTabSelection} from '../shared/dom.js';
import {extensions, change, refreshExtensions} from '../services/extensions.js';
import {refreshAgentStatus} from '../services/agent-settings.js';
import {refreshPromptSettings} from '../services/prompt-settings.js';
import {editSkill, importSkill, modeSelect, button} from '../components/extension-editor.js';

import {renderPlugins, ownerLinks} from './plugins.js';
import {reviewService} from '../components/plugin-permissions.js';

const tabs = ['skills', 'mcp', 'plugins'];
let pluginId;
let query = '', previous = '', back = '#/';

export function installExtensions() {
  $('extensions-back').onclick = () => { location.hash = back; };
  tabs.forEach((name, index) => {
    $('ext-' + name).onkeydown = event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const target = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length-1 :
        (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
      const tab = $('ext-' + tabs[target]);
      tab.focus(); location.hash = tab.hash;
    };
  });
}

async function refresh() {
  await Promise.all([refreshExtensions(), refreshAgentStatus(), refreshPromptSettings()]);
  renderSkills(); renderMcp(); await renderPlugins(pluginId, refresh);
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
      const details = node('div', 'extension-link');
      const open = () => s.origin.startsWith('plugin:') ? location.hash = '#/extensions/plugins/' + s.owners[0] : editSkill(s.id, refresh);
      details.onclick = e => { if (!e.target.closest('button,a')) Promise.resolve(open()).catch(e=>notify(e.message,true)); };
      const title = node('span', 'skill-title');
      const origin = node('small', '', s.builtin ? s.overridden ? '内置 · 已修改' : '内置' :
        s.origin.startsWith('github:') ? 'GitHub' : s.origin.startsWith('plugin:') ? '插件' : '自定义');
      ownerLinks(origin, s.owners);
      const name = button('', open, 'resource-link');
      name.append(node('strong', '', s.id));
      title.append(name, origin);
      details.append(title, button(s.description, open, 'skill-description resource-link'));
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

function renderTools(list, server, connection) {
  const {tools, authorized, approved} = server;
  const labels = {available:'连接正常', error:'连接失败', disabled:'已停用', untested:'未测试',
    testing:'检测中…', missing:'未发现', denied:'未授权', token:'待填密钥'};
  list.replaceChildren();
  for (const tool of tools.length ? tools : ['']) {
    const item = node('li', 'mcp-tool');
    const name = node('span', 'mcp-tool-name', tool || '未配置工具');
    const state = !authorized || !approved.includes(tool) ? 'denied' : server.needs_token ? 'token' : connection.state === 'available' && !connection.tools?.includes(tool)
      ? 'missing' : connection.state;
    const status = node('small', 'mcp-status', labels[state]);
    status.dataset.state = state;
    item.append(name, status);
    list.append(item);
  }
}

function renderMcp() {
  const panel = $('extension-mcp');
  panel.replaceChildren();
  for (const server of extensions.servers) {
    const row = node('article', 'extension-row mcp-service'), details = node('div'), controls = node('div', 'extension-controls');
    const title = node('div', 'mcp-title');
    const origin = node('small','',server.transport);
    ownerLinks(origin, server.owners);
    title.append(node('strong', '', server.local_name || server.id), origin);
    const tools = node('ul', 'mcp-tools');
    tools.setAttribute('aria-label', '工具白名单');
    tools.setAttribute('aria-live', 'polite');
    renderTools(tools, server, server.connection);
    details.append(title, tools);
    const path = 'mcp/' + encodeURIComponent(server.id);
    if (server.connection.detail) details.append(node('span', 'extension-error', server.connection.detail));
    const toggle = button(server.enabled ? '停用' : '启用', async () => {
      await change(path, {enabled: !server.enabled}, 'PUT'); await refresh();
    });
    toggle.disabled = !server.available || !server.authorized || server.needs_token;
    const test = button('测试连接', async () => {
      renderTools(tools, server, {state:'testing'});
      details.querySelector('.extension-error')?.remove();
      try { await change(path + '/test', {}); await refreshExtensions(); renderMcp(); }
      catch (e) { renderTools(tools, server, server.connection); throw e; }
    });
    test.disabled = !server.enabled;
    if (server.plugin) controls.append(button(server.authorized ? '权限' : '审核授权', () => reviewService(server, refresh)));
    controls.append(toggle, test);
    row.append(details, controls); panel.append(row);
  }
  if (!extensions.servers.length) panel.append(node('p', '', '未配置 MCP 服务。'));
  else panel.append(node('p', 'mcp-hint', '仅列出白名单中的工具。测试连接只检查工具是否可用，不调用工具或模型。'));
}

export async function showExtensions(name, courseId, id) {
  pluginId = id;
  if (courseId) back = '#/courses/' + courseId;
  const motion = previous && name !== previous ? tabs.indexOf(name) > tabs.indexOf(previous) ? 'forward' : 'back' : '';
  previous = name;
  $('extensions-page').scrollTop = 0;
  for (const tab of tabs) setTabSelection($('ext-' + tab), $('extension-' + tab), tab === name, motion);
  try { await refreshExtensions(); renderSkills(); renderMcp(); await renderPlugins(pluginId, refresh); }
  catch (e) { notify(e.message, true); }
}

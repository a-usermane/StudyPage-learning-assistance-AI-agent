import {node, notify} from '../shared/dom.js';
import {api} from '../services/client.js';
import {extensions, change} from '../services/extensions.js';

export function button(title, action, style = 'quiet') {
  const b = node('button', style, title);
  b.type = 'button';
  b.onclick = async () => {
    b.disabled = true;
    try { await action(); }
    catch (error) { notify(error.message, true); }
    finally { b.disabled = false; }
  };
  return b;
}

export function modeSelect(value) {
  const select = node('select', 'skill-mode');
  select.setAttribute('aria-label', '调用模式');
  for (const [id, text] of [['auto', '自动＋手动'], ['manual', '仅手动'], ['off', '停用']]) {
    const option = node('option', '', text); option.value = id; select.append(option);
  }
  select.value = value;
  return select;
}

export function field(container, title, value, max, rows = 0) {
  const wrap = node('label', 'field', title);
  const el = node(rows ? 'textarea' : 'input');
  if (rows) el.rows = rows;
  el.value = value || '';
  el.maxLength = max;
  el.spellcheck = false;
  wrap.append(el); container.append(wrap);
  return el;
}

export function modal(title) {
  const routeHash = location.hash;
  const dialog = node('dialog', 'extension-dialog');
  const head = node('div', 'extension-heading');
  const body = node('div', 'extension-body'), footer = node('div', 'extension-footer');
  const error = node('p', 'extension-error');
  error.setAttribute('role', 'alert');
  let dirty = false, busy = false;
  dialog.hasPendingChanges = () => dirty || busy;
  const canClose = () => !busy && (!dirty || confirm('放弃未保存的修改？'));
  const cancel = () => { if (canClose()) dialog.close(); };
  const beforeUnload = event => { if (dirty) { event.preventDefault(); event.returnValue = true; } };
  const route = event => {
    if (canClose()) return dialog.close();
    event.stopImmediatePropagation();
    history.replaceState(null, '', routeHash);
  };
  const mark = () => { dirty = true; };
  window.addEventListener('beforeunload', beforeUnload);
  window.addEventListener('hashchange', route, true);
  dialog.oncancel = event => { event.preventDefault(); cancel(); };
  dialog.addEventListener('close', () => {
    window.removeEventListener('beforeunload', beforeUnload);
    window.removeEventListener('hashchange', route, true);
    dialog.remove();
  });
  head.append(node('h2', '', title), button('×', cancel));
  dialog.append(head, body, error, footer);
  document.body.append(dialog);
  dialog.showModal();
  const action = (text, run, style = 'primary') => button(text, async () => {
    if (busy) return;
    busy = true; body.inert = true; error.textContent = '';
    try { await run(); }
    catch (e) { error.textContent = e.message; }
    finally { busy = false; body.inert = false; }
  }, style);
  return {dialog, body, footer, mark, action, cancel: button('取消', cancel)};
}

export async function editSkill(id, refresh) {
  const {skill, version} = id ? await api('/api/agent/skills/' + id) :
    {skill: {mode: 'manual', references: {}}, version: extensions.version};
  if (location.hash !== '#/settings/skills') return;
  const {body, footer, action, cancel, dialog, mark} = modal(id ? '编辑 Skill' : '新建 Skill');
  body.oninput = mark;
  const name = field(body, '英文标识符', id, 64);
  name.placeholder = '例如 formula-derivation'; name.disabled = Boolean(id);
  const desc = field(body, '功能描述', skill.description, 1024, 2);
  const mode = modeSelect(skill.mode);
  const group = node('label', 'field', '调用模式');
  group.append(mode); body.append(group);
  const instruction = field(body, 'Skill 指令', skill.instructions, 20000, 8);
  const refs = node('div');
  const entries = new Map();
  function add(path, text) {
    const section = node('section', 'reference-editor');
    const p = field(section, '参考文件路径', path, 220);
    const value = field(section, 'Markdown 内容', text, 1048576, 5);
    section.append(button('移除文档', () => { mark(); entries.delete(section); section.remove(); }, 'quiet danger'));
    entries.set(section, {p, value}); refs.append(section);
  }
  for (const [path, value] of Object.entries(skill.references)) add(path, value);
  body.append(node('strong', '', '参考资料'), refs, button('＋ 添加参考文档', () => {
    mark(); add('references/document-' + (entries.size + 1) + '.md', ''); body.scrollTop = body.scrollHeight;
  }));
  if (skill.origin?.startsWith('github:')) body.append(node('p', 'muted', skill.origin));
  const finish = async () => { dialog.close(); await refresh(); };
  if (id && (!skill.builtin || skill.overridden)) {
    const restore = skill.builtin;
    footer.append(action(restore ? '还原默认内容' : '删除 Skill', async () => {
      if (!confirm((restore ? '还原' : '删除') + '「' + skill.id + '」？历史对话中的标签将保留。')) return;
      await change('skills/' + id + (restore ? '/restore' : ''), {}, restore ? 'POST' : 'DELETE', version);
      await finish();
    }, 'quiet danger'));
  }
  footer.append(cancel, action('保存', async () => {
    const references = Object.create(null);
    for (const {p, value} of entries.values()) {
      const key = p.value.trim();
      if (key in references) throw new Error('参考文档路径重复。');
      references[key] = value.value;
    }
    const content = {display_name: skill.display_name || '', description: desc.value, instructions: instruction.value, references};
    await change(id ? 'skills/' + id : 'skills', {content, mode: mode.value, ...(!id && {id: name.value.trim()})},
      id ? 'PUT' : 'POST', version);
    await finish();
  }));
  (id ? desc : name).focus();
}

export function importSkill(refresh) {
  const {dialog, body, footer, action, cancel} = modal('导入 Skill');
  const progress = node('p', 'muted');
  let token = '';
  dialog.addEventListener('close', () => {
    if (token) api('/api/agent/skill-imports/' + token, {method: 'DELETE'}).catch(() => {});
  });
  const preview = async data => {
    progress.textContent = '正在读取并校验文件…';
    body.prepend(progress);
    const result = await api('/api/agent/skill-imports/preview', {method: 'POST', body: data})
      .finally(() => progress.remove());
    token = result.token;
    body.replaceChildren(); footer.replaceChildren(cancel);
    if (result.choices) {
      body.append(node('p', '', '选择要导入的 Skill · ' + result.sha.slice(0, 12)));
      for (const root of result.choices) body.append(action(root + 'SKILL.md', async () => {
        const form = new FormData(); form.append('token', token); form.append('root', root);
        await preview(form);
      }, 'extension-source'));
      return;
    }
    const item = result.skill;
    const name = field(body, '英文标识符', item.id, 64);
    if (result.conflict) body.append(node('p','extension-error','名称已存在，请更换标识符。'));
    body.append(node('p', '', '请核对完整指令和参考文档。导入后默认仅手动调用。'));
    if (item.origin !== 'local') body.append(node('small', '', item.origin));
    if (result.ignored.length) body.append(node('p', 'extension-error',
      '已忽略以下文件，依赖脚本的功能将不可用：' + result.ignored.join('、')));
    for (const [path, text] of Object.entries(item.files)) {
      const details = node('details');
      details.open = path === 'SKILL.md';
      details.append(node('summary', '', path), node('pre', '', text)); body.append(details);
    }
    footer.append(action('确认导入', async () => {
      await change('skill-imports/confirm', {token, id: name.value.trim()}, 'POST', result.version);
      token = ''; dialog.close(); await refresh();
    }));
    body.scrollTop = 0;
  };
  body.append(node('p', '', '仅导入 SKILL.md 和 Markdown 参考文档，不执行脚本。'));
  const file = node('input'), folder = node('input');
  file.type = folder.type = 'file'; file.accept = '.md,.zip'; folder.webkitdirectory = true;
  for (const [input, title] of [[file, '本地 SKILL.md 或 ZIP'], [folder, '本地文件夹']]) {
    const label = node('label', 'field', title);
    label.append(input); body.append(label);
  }
  const url = field(body, '公开 GitHub 链接', '', 2048);
  url.placeholder = 'https://github.com/owner/repository';
  footer.append(cancel, action('读取预览', async () => {
    const form = new FormData();
    const files = [...file.files, ...folder.files];
    if ([file.files.length, folder.files.length, url.value.trim()].filter(Boolean).length !== 1)
      throw new Error('请选择一种导入来源。');
    if (files.length > 512) throw new Error('文件数量超过 512。');
    for (const entry of files) {
      form.append('paths', entry.webkitRelativePath || entry.name);
      const keep = /\.md$/i.test(entry.name) || (entry === file.files[0] && /\.zip$/i.test(entry.name));
      form.append('files', keep ? entry : new Blob(), 'upload');
    }
    if (url.value.trim()) form.append('url', url.value.trim());
    await preview(form);
  }));
}

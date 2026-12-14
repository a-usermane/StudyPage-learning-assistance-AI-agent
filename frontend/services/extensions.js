import {api} from './client.js';

export const extensions = new EventTarget();
extensions.skills = [];
extensions.servers = [];
let ticket = 0;

export async function refreshExtensions() {
  const id = ++ticket;
  const [catalog, services] = await Promise.all([api('/api/agent/skills'), api('/api/agent/mcp')]);
  if (id !== ticket) return;
  if (catalog.version !== services.version) throw new Error('扩展配置已更新，请刷新重试。');
  Object.assign(extensions, catalog, services);
  extensions.dispatchEvent(new Event('change'));
}

export function change(path, value, method = 'POST', version = extensions.version) {
  return api('/api/agent/' + path, {
    method, headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({...value, expected_version: version})
  });
}

export function matches(skills, query) {
  const q = query.toLowerCase();
  const rank = text => {
    const value = text.toLowerCase();
    return value === q ? 0 : value.startsWith(q) ? 1 : value.includes(q) ? 2 : 3;
  };
  return skills.map(skill => ({skill, rank: Math.min(rank(skill.id), rank(skill.display_name || skill.id))}))
    .filter(row => row.rank < 3).sort((a, b) => a.rank - b.rank).map(row => row.skill);
}

export function commandAt(value, start, end) {
  if (start !== end || (value[end] && !/\s/.test(value[end]))) return null;
  const match = value.slice(0, start).match(/(?:^|\s)\\([\p{L}\d-]*)$/u);
  return match && {start: start - match[1].length - 1, end, query: match[1]};
}

import {$, node, notify} from '../shared/dom.js';
import {api, post} from './client.js';
import {state, remember} from '../state/store.js';
import {refreshExtensions} from './extensions.js';
import {installPromptSettings, refreshPromptSettings} from './prompt-settings.js';

export async function refreshAgentStatus() {
  state.agentStatus = await api('/api/agent/status');
  const effectiveMode = state.agentMode || state.agentStatus.mode;
  $('agent-mode-label').textContent = effectiveMode === 'demo' ? '演示模式，未连接 AI' : 'AI 模式 · 内容按需发送至 API';
  $('agent-mode-select').value = state.agentMode || '';
  $('agent-status').textContent = '配置版本：' + state.agentStatus.version + '\n' +
    Object.entries(state.agentStatus.models).map(([id, m]) => id + ' / ' + m.model + ' / ' + (m.configured ? '已配置密钥' : '未配置密钥')).join('\n') + '\n' +
    state.agentStatus.plugins.map(p => p.id + '：' + (p.enabled ? '已启用' : p.error || '已停用')).join('\n');
  return state.agentStatus;
}

export function installAgentSettings() {
  const section = $('settings-general');
  const label = node('label', '', '运行模式 '), select = node('select'); select.id = 'agent-mode-select';
  for (const [value, text] of [['', '跟随本地配置'], ['demo', '演示模式'], ['live', '真实 AI']]) {
    const option = node('option', '', text); option.value = value; select.append(option);
  }
  select.onchange = () => { state.agentMode = select.value || null; remember('agent-mode', state.agentMode); refreshAgentStatus().catch(error => notify(error.message, true)); };
  label.append(select);
  const reload = node('button', 'quiet', '重载本地配置');
  reload.onclick = async () => {
    reload.disabled = true;
    try { await post('/api/agent/config/reload', {}); await refreshAgentStatus(); await refreshPromptSettings(); await refreshExtensions(); notify('配置已重载，新请求将使用新配置。'); }
    catch (error) { notify(error.message, true); }
    finally { reload.disabled = false; }
  };
  const diagnose = node('button', 'quiet', '测试模型连接（调用 API）');
  diagnose.onclick = async () => {
    if (!confirm('将调用配置的模型 API 测试普通回答、工具调用和流式输出，可能产生少量费用。继续？')) return;
    diagnose.disabled = true;
    try { const result = await post('/api/agent/diagnose', {}); $('agent-status').textContent = JSON.stringify(result, null, 2); }
    catch (error) { notify(error.message, true); }
    finally { diagnose.disabled = false; }
  };
  const status = node('pre', 'agent-status'); status.id = 'agent-status';
  section.append(label, reload, diagnose, status);
  installPromptSettings($('settings-prompts'));
}

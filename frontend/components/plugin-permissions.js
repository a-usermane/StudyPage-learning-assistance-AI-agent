import {node} from '../shared/dom.js';
import {api} from '../services/client.js';
import {change, extensions} from '../services/extensions.js';
import {modal, field} from './extension-editor.js';

export function checkbox(container, caption, checked = false) {
  const label = node('label', 'plugin-check'), input = node('input');
  input.type = 'checkbox'; input.checked = checked;
  label.append(input, node('span','',caption)); container.append(label);
  return input;
}

export async function reviewService(server, refresh) {
  const version = extensions.version, path = 'mcp/' + server.id;
  const {dialog, body, footer, cancel, action} = modal('审核授权 · ' + server.local_name);
  const finish = async () => { dialog.close(); await refresh(); };
  if (server.authorized) footer.append(action('撤销授权', async () => {
    if (!confirm('撤销授权并清除该服务保存在本机的凭据？')) return;
    await change(path + '/authorize', {}, 'DELETE', version); await finish();
  }, 'quiet danger'));
  footer.append(cancel);
  let info;
  try { info = await api('/api/agent/' + path + '/review'); }
  catch (e) { body.append(node('p','extension-error', e.message)); return; }
  const review = info.review, local = review.transport === 'stdio';
  body.append(node('p','muted',review.plugin + ' · ' + review.transport));
  if (local) {
    body.append(node('strong','','启动程序与完整参数'), node('pre','', JSON.stringify({
      command:review.command, args:review.args, resolved:review.resolved, resolved_args:review.resolved_args
    }, null, 2)), node('p','plugin-warning','测试连接和问答都可能启动此程序。程序以当前用户权限运行，可读写本机文件和访问网络。勾选工具不能限制程序本身的权限。'));
    const hashes = node('details','plugin-box');
    hashes.append(node('summary','','查看程序与入口文件指纹'),node('pre','',JSON.stringify([review.program_hash,review.entry_hashes],null,2)));
    body.append(hashes);
  } else {
    body.append(node('pre','',review.url),node('p','plugin-warning','调用时，工具参数可能包含课程资料或问题，将发送至此地址。'));
  }
  if (review.auth === 'bearer') {
    const input = field(body, 'Bearer Token · 仅在本机加密保存', '', 4096);
    input.type = 'password'; input.autocomplete = 'off';
    input.placeholder = info.configured ? '已配置，留空保留' : '请输入 Token';
    body.append(action('保存密钥', async () => {
      if (!input.value.trim()) throw new Error('请输入 Token。');
      await change(path + '/credential', {token:input.value.trim()}, 'PUT', version);
      input.value = ''; await finish(); await reviewService(extensions.servers.find(s=>s.id===server.id),refresh);
    }, 'quiet'));
    if (info.configured) body.append(action('清除密钥', async () => {
      await change(path+'/credential',{token:''},'PUT',version); await finish();
    }, 'quiet'));
    else return;
  }
  body.append(node('strong','plugin-label','允许 Agent 使用的工具'));
  const choices = review.tools.map(t=>[t,checkbox(body,t,info.approved.includes(t))]);
  footer.append(action('确认授权', async () => {
    const tools = choices.filter(([,input])=>input.checked).map(([name])=>name);
    if (!tools.length) throw new Error('请至少勾选一个工具。');
    await change(path+'/authorize',{tools,fingerprint:info.fingerprint},'POST',version);
    await finish();
  }));
}

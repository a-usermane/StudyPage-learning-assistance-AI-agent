import {$, node,notify} from '../shared/dom.js';
import {extensions, change} from '../services/extensions.js';
import {api} from '../services/client.js';
import {button} from '../components/extension-editor.js';
import {editPlugin} from '../components/plugin-editor.js';
import {importPlugin} from '../components/plugin-import.js';
import {reviewService} from '../components/plugin-permissions.js';
import {pluginPrompts, refreshPromptSettings} from '../services/prompt-settings.js';
import {refreshAgentStatus} from '../services/agent-settings.js';

const route='#/extensions/plugins';
let search='', section='概览', current;
function link(label,href) {
  const a=node('a','plugin-link',label);a.href=href;return a;
}
export function ownerLinks(container, owners) {
  for(const id of owners) container.append(' · ',link(id,route+'/'+id));
}

function source(p) {
  return p.builtin ? p.overridden?'内置 · 已修改':'内置' : p.origin?.startsWith('github:')?'GitHub':'本地';
}
function counts(p) {
  const count=p.skills.length+(p.skill_refs?.length||0);
  return count+(count===1?' Skill':' Skills')+'  ·  '+(p.mcp.length+(p.mcp_refs?.length||0))+
    ' MCP  ·  '+p.prompts.length+' 提示词';
}
function warning(p) {
  if(p.error)return p.error;
  const issues=(p.inactive||[]).map(id=>{
    const s=extensions.servers.find(item=>item.id===id);
    if(!s)return id+' 已停用';
    return (s.local_name||s.id)+(!s.authorized?' 待授权':s.needs_token?' 待配置密钥':' 已停用');
  });
  return issues.length?'部分可用 · '+issues.join('、'):'';
}
function toggle(p,refresh) {
  const b=button(p.enabled?'已启用':'已停用',async()=>{
    await change('plugins/'+p.id+'/enabled',{enabled:!p.enabled},'PUT');await refresh();
  },'plugin-toggle');
  b.setAttribute('role','switch');b.setAttribute('aria-checked',String(p.enabled));
  b.setAttribute('aria-label',p.id+' 启用插件');
  return b;
}

function list(panel,refresh) {
  const top=node('div','extension-toolbar'),filter=node('input'), rows=node('div','plugin-list');
  filter.type='search';filter.placeholder='搜索插件…';filter.value=search;filter.setAttribute('aria-label','搜索插件');
  top.append(filter,button('导入插件',()=>importPlugin(refresh)),button('＋ 新建',()=>editPlugin(null,refresh),'primary'));
  panel.replaceChildren(top,rows);
  filter.oninput=()=>{
    search=filter.value; rows.replaceChildren();
    for(const p of extensions.plugins) {
      if(![p.id,p.name,p.description,p.author].join(' ').toLowerCase().includes(search.trim().toLowerCase()))continue;
      const row=node('article','extension-row');
      const info=button('',()=>{location.hash=route+'/'+p.id;},'extension-link');
      const title=node('span','skill-title');
      title.append(node('strong','',p.id),node('small','',(p.version?'v'+p.version+' · ':'')+source(p)));
      info.append(title,node('span','skill-description',p.description||p.name||p.id),node('small','',counts(p)));
      if(warning(p)) info.append(node('small','plugin-warning',warning(p)));
      row.append(info,toggle(p,refresh));rows.append(row);
    }
    if(!rows.childElementCount) rows.append(node('p','muted','没有匹配的插件。'));
  };
  filter.oninput();
}

function detail(panel,data,refresh) {
  const {plugin:p,content:doc,version}=data;
  const path='plugins/'+p.id;
  const back=link('←  插件列表',route);
  const header=node('div','plugin-head'), title=node('div','mcp-title');
  title.append(node('strong','',p.id),node('small','','v'+p.version+' · '+source(p)));
  header.append(title,toggle(p,refresh));
  const tabs=node('nav','plugin-tabs'),body=node('section','plugin-detail');
  panel.replaceChildren(back,header,node('p','muted',p.description),tabs,body);
  const edit=()=>editPlugin(data,refresh,section);
  const mutate=async(action,question)=>{
    if(!confirm(question))return;
    await change(path+action,{},action?'POST':'DELETE',version);
    section='概览';
    if(!action) {
      location.hash=route;
      await Promise.all([refreshAgentStatus(),refreshPromptSettings()]);
    }
    else await refresh();
  };
  const uninstall=()=>button('卸载插件',()=>mutate('','卸载 '+p.id+'？将移除插件自带资源和授权：\n'+
    [...p.skills,...p.mcp,...p.prompts].join('、')+'\n共享资源和历史消息将保留。'),'quiet danger');
  if(!doc) {
    body.append(node('p','plugin-warning',p.error));
    if(!p.builtin)body.append(uninstall());
    else body.append(button('还原默认内容',()=>mutate('/restore','还原内置插件？')));
    return;
  }
  const show=()=>{
    for(const item of tabs.children)item.setAttribute('aria-pressed',String(item.textContent===section));
    body.replaceChildren();
    const line=(title,text)=>{
      const row=node('div','plugin-line');row.append(node('small','muted',title),node('span','',text));body.append(row);
    };
    if(warning(p))body.append(node('p','plugin-warning',warning(p)));
    if(section==='概览') {
      line('名称',doc.name);line('作者',doc.author||'未填写');
      line('来源',p.source||source(p));
      if(p.installed) line('安装时间',new Date(p.installed).toLocaleString());
      line('包含能力',counts(p));line('生效范围','全部课程');
      line('权限',Object.keys(doc.servers).length?'按服务授权，详见 MCP':'无新增 MCP 权限');
      if(p.prompts.length)line('补充规则',p.prompts.join('、'));
    }
    if(section==='Skills') {
      for(const [key,skill] of Object.entries(doc.skills)) {
        const box=node('details','plugin-box');
        box.append(node('summary','',key+' · 自带'),node('p','',skill.description),node('pre','',skill.instructions));
        for(const [file,text] of Object.entries(skill.references||{}))box.append(node('strong','',file),node('pre','',text));
        body.append(box);
      }
      for(const key of doc.skill_refs) line(p.skills.includes(key)?'内置':'引用',key);
      if(!Object.keys(doc.skills).length&&!doc.skill_refs.length)body.append(node('p','muted','暂无 Skill'));
      body.append(link('管理 Skill 调用模式 ↗','#/extensions/skills'));
    }
    if(section==='MCP') {
      for(const key of doc.mcp_refs)line(p.mcp.includes(key)?'内置':'引用',key);
      for(const s of extensions.servers.filter(s=>s.plugin===p.id)) {
        line(s.local_name,s.transport+' · '+s.tools.join('、'));
        const controls=node('div','extension-controls');
        controls.append(button(s.authorized?'管理授权':'审核授权',()=>reviewService(s,refresh)));
        const test=button('测试连接',async()=>{
          await change('mcp/'+s.id+'/test',{}); await refresh();
        });
        test.disabled=!s.enabled;
        controls.append(test,node('small','muted',s.connection.detail||({available:'连接正常',error:'连接失败',disabled:'未启用',untested:'未测试'})[s.connection.state]));
        body.append(controls);
      }
      body.append(link('查看所有服务 ↗','#/extensions/mcp'));
    }
    if(section==='提示词') {
      for(const [id,label] of pluginPrompts)if(doc.prompts[id])body.append(node('strong','plugin-label',label),node('pre','',doc.prompts[id]));
      if(!p.prompts.length)body.append(node('p','muted','尚未添加补充提示词。'));
    }
    const actions=node('div','plugin-actions');
    if(section==='设置') {
      const order=extensions.plugins.map(r=>r.id), pos=order.indexOf(p.id);
      line('优先级','第 '+(pos+1)+' 位 · 靠前的补充规则优先');
      for(const [label,delta] of [['上移',-1],['下移',1]]) {
        const to=pos+delta;
        const move=button(label,async()=>{
          const next=order.slice();next.splice(to,0,...next.splice(pos,1));
          await change('plugin-order',{order:next},'PUT',version);await refresh();
        });
        move.disabled=!order[to];actions.append(move);
      }
      if(p.rollback)actions.append(button('回退版本',()=>mutate('/rollback','回退到上一个版本？变更过的 MCP 需要重新授权。')));
      if(p.builtin)actions.append(button('还原默认内容',()=>mutate('/restore','还原默认内容并恢复默认启停设置？')));
      else actions.append(uninstall());
    }
    if(section==='设置'||section==='概览') {
      if(!p.builtin) {
        if(p.source)actions.append(button('检查更新',()=>importPlugin(refresh,p,true)));
        actions.append(button('从文件更新',()=>importPlugin(refresh,p)));
      }
      const download=link('导出插件','/api/agent/'+path+'/export');download.download=p.id+'.zip';actions.append(download);
    }
    actions.append(button('编辑插件',edit,'primary'));body.append(actions);
  };
  for(const label of ['概览','Skills','MCP','提示词','设置'])tabs.append(button(label,()=>{section=label;show();}));
  show();
}

export async function renderPlugins(id,refresh) {
  const panel=$('extension-plugins');
  if(!extensions.supportsPlugins) {
    panel.replaceChildren(node('p','muted','当前服务还是旧版本。请在启动窗口按 Ctrl+C 停止服务，重新运行 start.cmd 后刷新页面。'));
    return;
  }
  if(current!==id) section='概览';
  current=id;
  if(!id)return list(panel,refresh);
  panel.replaceChildren();
  try {
    const result=await api('/api/agent/plugins/'+id);
    if(current===id)detail(panel,result,refresh);
  } catch(e) {
    if(current===id){panel.append(link('← 插件列表',route));notify(e.message,true);}
  }
}

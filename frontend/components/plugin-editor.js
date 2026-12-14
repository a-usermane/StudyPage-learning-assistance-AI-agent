import {node} from '../shared/dom.js';
import {api} from '../services/client.js';
import {extensions, change} from '../services/extensions.js';
import {definitions} from '../services/prompt-settings.js';
import {field, modal, button} from './extension-editor.js';
import {checkbox} from './plugin-permissions.js';

function select(parent, label, values, current) {
  const wrap = node('label','field',label), el = node('select','skill-mode');
  for (const [id,title] of values) {
    const opt = node('option','',title); opt.value = id; el.append(opt);
  }
  el.value=current; wrap.append(el); parent.append(wrap); return el;
}

function group(parent, title, mark, initial) {
  const box = node('details','plugin-box');
  box.open = !initial;
  const header = node('summary','',initial || title);
  const key = field(box,'英文标识符',initial,64);
  key.oninput = () => {header.textContent=key.value || title;};
  box.prepend(header);
  box.append(button('移除',()=>{box.remove(); mark();},'quiet danger'));
  parent.append(box);
  return {box,key};
}

function skillForm(parent,name,skill,mark) {
  const {box,key}=group(parent,'新 Skill',mark,name);
  const desc=field(box,'功能描述',skill.description,1024,2);
  const instructions=field(box,'Skill 指令',skill.instructions,20000,6);
  const refs=[];
  function add(path='',content='') {
    const row=node('div','reference-editor');
    const file=field(row,'参考文件路径',path,220);
    const value=field(row,'Markdown',content,1048576,3);
    row.append(button('移除文档',()=>{row.remove();mark();}));
    refs.push({row,file,value});box.append(row);
  }
  for(const [path,text] of Object.entries(skill.references||{})) add(path,text);
  box.append(button('＋ 添加参考文档',()=>{add();mark();}));
  return {box,key,read:()=>{
    const references=Object.create(null);
    for (const {row,file,value} of refs) if(row.isConnected) {
      const path=file.value.trim();
      if (path in references) throw new Error('参考文件重名。');
      references[path]=value.value;
    }
    return {description:desc.value,instructions:instructions.value,references,display_name:skill.display_name||''};
  }};
}

function serviceForm(parent,name,server,mark) {
  const {box,key}=group(parent,'新 MCP 服务',mark,name);
  const type=select(box,'连接方式',[['stdio','本地 · stdio'],['http','远程 · HTTPS']],server.transport||'stdio');
  const local=node('div'), remote=node('div');
  box.append(local,remote);
  const program=field(local,'启动程序',server.command,512);
  const args=field(local,'启动参数 · 每行一个，不加引号',server.args?.join('\n'),131136,3);
  const url=field(remote,'服务地址',server.url,2048);
  const auth=select(remote,'认证方式',[['none','免密'],['bearer','Bearer Token · 保存后在授权页配置']],server.auth||'none');
  const tools=field(box,'工具白名单 · 每行一个',server.tools?.join('\n'),5000,3);
  type.onchange=()=>{local.hidden=type.value!=='stdio';remote.hidden=!local.hidden;};
  type.onchange();
  return {box,key,read:()=>({
    transport:type.value, tools:tools.value.split(/[\s,，]+/).filter(Boolean),
    ...(local.hidden?{url:url.value.trim(),auth:auth.value}:{command:program.value.trim(),args:args.value?args.value.split('\n'):[]})
  })};
}

function resources(panel,kind,doc,mark) {
  const isSkill=kind==='skills', forms=[];
  const create=(name='',data={})=>forms.push((isSkill?skillForm:serviceForm)(panel,name,data,mark));
  const refKey=isSkill?'skill_refs':'mcp_refs', refs=doc[refKey]||[];
  const options=(isSkill?extensions.skills:extensions.servers).filter(s=>!s.owners.includes(doc.id)||refs.includes(s.id));
  panel.append(node('strong','plugin-label','引用已有资源'));
  const choices=[...new Set([...refs,...options.map(s=>s.id)])].map(id=>[id,checkbox(panel,id,refs.includes(id))]);
  if (!choices.length) panel.append(node('p','muted','暂无可引用资源'));
  const actions=node('div','extension-controls');
  actions.append(button(isSkill?'＋ 新建 Skill':'＋ 新建 MCP',()=>{create();mark();}));
  if (isSkill && options.length) {
    const source=select(actions,'复制已有 Skill',options.map(s=>[s.id,s.id]),options[0].id);
    actions.append(button('复制为自有',async()=>{
      const {skill}=await api('/api/agent/skills/'+source.value);
      create('',skill); mark();
    }));
  }
  panel.append(node('strong','plugin-label','插件自带'),actions);
  for (const [name,data] of Object.entries(doc[kind]||{})) create(name,data);
  return ()=>{
    const values=Object.create(null);
    for (const form of forms) if(form.box.isConnected) {
      const key=form.key.value.trim();
      if(!key || key in values) throw new Error('请检查资源标识符是否为空或重复。');
      values[key]=form.read();
    }
    return {[kind]:values,[refKey]:choices.filter(([,check])=>check.checked).map(([id])=>id)};
  };
}

export function editPlugin(detail,refresh,initial='概览') {
  const doc=detail?.content || {version:'1.0.0',prompts:{}};
  const version=detail?.version||extensions.version;
  const {dialog,body,footer,mark,action,cancel}=modal(detail?'编辑插件':'新建插件');
  body.oninput=mark; body.onchange=mark;
  const bar=node('nav','plugin-tabs'), panels=[];
  body.append(bar);
  for(const name of ['概览','Skills','MCP','提示词']) {
    const panel=node('section','plugin-form'), tab=button(name,()=>activate(name));
    panels.push({name,tab,panel}); bar.append(tab); body.append(panel);
  }
  function activate(chosen) {
    for(const {name,tab,panel} of panels) {
      panel.hidden=chosen!==name;tab.setAttribute('aria-pressed',String(!panel.hidden));
    }
    body.scrollTop=0;
  }
  const [info, skills, mcp, prompts]=panels.map(p=>p.panel);
  const id=field(info,'英文标识符',doc.id,64);
  id.disabled=!!detail; id.placeholder='例如 math-assistant';
  const name=field(info,'插件名称',doc.name,100);
  name.placeholder='默认使用英文标识符';
  const semver=field(info,'版本',doc.version,32), author=field(info,'作者',doc.author,100);
  const desc=field(info,'简介',doc.description,1024,3);
  const readSkills=resources(skills,'skills',doc,mark);
  const readServers=resources(mcp,'servers',doc,mark);
  prompts.append(node('p','muted','仅向对应功能追加规则。留空表示不追加。基础规则与输出格式优先。'));
  const fields=definitions.slice(1).map(([key,label])=>[key,field(prompts,label,doc.prompts[key],4000,3)]);
  activate(initial==='设置'?'概览':initial);
  footer.append(cancel,action('保存插件',async()=>{
    const content={id:id.value.trim(),name:name.value.trim()||id.value.trim(),version:semver.value.trim(),
      author:author.value.trim(),description:desc.value.trim(),...readSkills(),...readServers(),
      prompts:Object.fromEntries(fields.map(([k,v])=>[k,v.value.trim()]).filter(([,v])=>v))};
    await change(detail?'plugins/'+doc.id:'plugins',{content},detail?'PUT':'POST',version);
    dialog.close(); await refresh();
    location.hash='#/extensions/plugins/'+content.id;
  }));
}

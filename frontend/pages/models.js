import {$,node,notify} from '../shared/dom.js';
import {api,post} from '../services/client.js';
import {refreshAgentStatus} from '../services/agent-settings.js';
import {effortNames,put} from '../components/model-choice.js';

function button(text,fn,style='quiet') {
  const b=node('button',style,text); b.type='button';
  b.onclick=async()=>{
    b.disabled=true;
    try { await fn(); } catch(e) { notify(e.message,true); } finally { b.disabled=false; }
  };
  return b;
}
function field(root,label,value,type='text',options={}) {
  const wrap=node('label','model-field',label);
  const el=node(type==='select'?'select':'input');
  if (type==='select') for (const [key,text] of Object.entries(options)) el.add(new Option(text,key));
  else {
    el.type=type; el.autocomplete='off';
    if (type==='number') { el.min=0; el.step='any'; }
  }
  el.value=value??''; wrap.append(el); root.append(wrap); return el;
}
function grid(parent) { const g=node('div','model-grid'); parent.append(g); return g; }
const labels={main:'默认主对话',translate:'划词翻译',explain:'划词解释与详细解释',selection_ask:'划词提问'};
const checks={reply:'回答',tools:'工具调用',stream:'流式输出',usage:'Token 用量'};

export async function showModels() {
  const root=$('settings-models'), data=await api('/api/agent/connections');
  const title=node('div','model-row');
  title.append(node('h2','','API 连接'),button('＋ 添加连接',()=>editor(data),'primary'));
  root.replaceChildren(title);
  for (const conn of data.connections) {
    const row=node('div','model-row connection-row'), info=node('div');
    info.append(node('strong','',conn.name),node('small','muted',conn.models.map(m=>m.model).join(' · ')));
    row.append(info,node('small','muted',conn.configured?'已配置':'未配置密钥'),button('编辑',()=>editor(data,conn)));
    root.append(row);
  }
  root.append(node('h2','','功能模型'));
  const group=grid(root), controls={};
  for (const [key,label] of Object.entries(labels)) {
    const options={'':key==='main'?'使用本地默认模型':'跟随当前课程主对话'};
    for (const c of data.connections) for (const m of c.models) {
      if (key==='translate'||m.tools!==false) options[m.id]=c.name+' / '+m.model;
    }
    controls[key]=field(group,label,data.routes[key],'select',options);
  }
  const limit=field(group,'全局并发请求数',data.routes.limit,'number');
  limit.min=1; limit.max=32; limit.step=1;
  root.append(node('p','muted','单独选择的划词模型在所有课程生效。课程内切换的主模型优先于全局默认设置。'),
    button('保存设置',async()=>{
      const values=Object.fromEntries(Object.entries(controls).map(([k,v])=>[k,v.value]));
      await put('/api/agent/model-routes',{...values,limit:Number(limit.value)});
      notify('功能模型与并发设置已保存。');
    },'primary'));
}

function editor(data,c={}) {
  const d=node('dialog','model-editor'),form=node('form'),title=node('div','model-row');
  let dirty=false;
  d.hasPendingChanges=()=>dirty;
  const close=()=>{ if (!dirty||confirm('放弃未保存的更改？')) d.close(); };
  title.append(node('h2','',c.id?'编辑连接':'添加连接'),button('关闭',close));
  d.oncancel=e=>{ e.preventDefault(); close(); };
  d.onclose=()=>d.remove();
  form.oninput=()=>dirty=true;
  form.append(title);
  const group=grid(form);
  const name=field(group,'连接名称',c.name||'火山方舟');
  const provider=field(group,'厂商',c.provider||'ark','select',Object.fromEntries(Object.entries(data.providers).map(([k,v])=>[k,v[0]])));
  const base=field(group,'接口地址',c.base_url||data.providers.ark[1],'url');
  const key=field(group,'API Key','','password');
  key.id='agent-api-key';
  key.placeholder=c.configured?'已配置，留空保留原密钥':'保存在本机 .env.local';
  const limit=field(group,'此连接的最大并发数',c.limit||3,'number');
  name.required=base.required=limit.required=true;
  limit.min=1;limit.max=32;limit.step=1;
  const heading=node('div','model-row'), rows=node('div'), message=node('p','muted');
  message.role='status';
  const choices=node('datalist'); choices.id='detected-models';
  heading.append(node('h3','','模型'),button('＋ 添加模型',()=>{ add({}); dirty=true; }));
  if (c.id) heading.append(button('获取模型列表',async()=>{
    try {
      const values=await api('/api/agent/connections/'+c.id+'/models');
      choices.replaceChildren(...values.map(v=>new Option(v,v)));
      message.textContent='已获取 '+values.length+' 个模型。点击模型 ID 输入框选择。';
    } catch(e) { message.textContent=e.message; }
  }));
  form.append(heading,choices,message,rows);
  function add(m) {
    const box=node('section','model-entry'), bar=node('div','model-row');
    const id=field(bar,'模型 ID',m.model);
    id.required=true; id.setAttribute('list',choices.id);
    const result=node('p','muted');
    if (m.id) bar.append(button('测试连接',async()=>{
      if (!confirm('使用已保存的配置发送模型测试请求，可能产生费用。继续？')) return;
      result.textContent='正在测试…';
      try {
        const status=await post('/api/agent/connections/'+c.id+'/test',{model_id:m.id});
        result.textContent=Object.entries(status).map(([k,v])=>checks[k]+(v.ok?'正常':'未通过')).join(' · ');
      } catch(e) { result.textContent=e.message; }
    }));
    if (!c.builtin||m.id!==c.id) bar.append(button('移除',()=>{box.remove();dirty=true;}));
    box.append(bar,result);
    const g=grid(box);
    const effort=field(g,'默认推理强度','default','select',{default:'默认'});
    const protocol=field(g,'协议',m.responses?'responses':'chat','select',{chat:'Chat Completions',responses:'Responses'});
    const refresh=async()=>{
      protocol.parentNode.hidden=provider.value!=='openai';
      const search=new URLSearchParams({provider:provider.value,model:id.value});
      const {levels}=await api('/api/agent/model-capabilities?'+search);
      if (id.value!==search.get('model')||provider.value!==search.get('provider')) return;
      effort.replaceChildren(...['default',...levels].map(x=>new Option(effortNames[x],x)));
      effort.value=levels.includes(m.effort)?m.effort:'default'; effort.disabled=!levels.length;
    };
    box.refresh=()=>refresh().catch(e=>result.textContent=e.message);
    if (m.capabilities) {
      for (const level of m.capabilities.levels) effort.add(new Option(effortNames[level],level));
      effort.value=m.effort;
    }
    id.onchange=box.refresh; box.refresh();
    const more=node('details');
    more.append(node('summary','','上下文、能力和计价'));
    box.append(more);
    const advanced=grid(more), attrs={}, prices={}, caps={};
    for (const [k,label] of Object.entries({context_window:'模型窗口',context_budget:'应用预算',output_tokens:'输出预留'})) {
      attrs[k]=field(advanced,label,m[k]??(k==='output_tokens'?2048:16384),'number');
    }
    for (const [k,label] of Object.entries({tools:'工具调用',stream:'流式输出',usage:'流式用量',structured:'JSON Schema'})) {
      caps[k]=field(advanced,label,m[k]==null?'':String(m[k]),'select',{'':'自动 / 未知',true:'支持',false:'不支持'});
    }
    more.append(node('p','muted','每百万 Token 单价。留空表示未知，修改只影响新请求。'));
    const rates=grid(more),currency=field(rates,'币种',m.currency||'CNY');
    currency.pattern='[A-Z]{3}';
    for (const [k,label] of Object.entries({input:'输入',output:'输出',cache_read:'缓存读取',cache_write:'缓存写入'})) {
      prices[k]=field(rates,label,m.prices?.[k],'number');
    }
    box.value=()=>{
      const obj={model:id.value.trim(),id:m.id||'',effort:effort.value,currency:currency.value,prices:{},
        responses:provider.value==='openai'&&protocol.value==='responses'};
      for (const [k,v] of Object.entries(attrs)) obj[k]=Number(v.value);
      for (const [k,v] of Object.entries(caps)) obj[k]=v.value===''?null:v.value==='true';
      for (const [k,v] of Object.entries(prices)) if (v.value!=='') obj.prices[k]=Number(v.value);
      return obj;
    };
    rows.append(box);
  }
  for (const m of c.models||[{}]) add(m);
  provider.onchange=()=>{
    [name.value,base.value]=data.providers[provider.value];
    for (const row of rows.children) row.refresh();
  };
  const footer=node('div','model-row'),error=node('div','danger'),save=node('button','primary','保存连接');
  if (c.id&&!c.builtin) footer.append(button('删除连接',async()=>{
    if (!confirm('删除此连接？使用它的课程需要重新选择模型。')) return;
    try { await api('/api/agent/connections/'+c.id,{method:'DELETE'}); d.close(); await showModels(); }
    catch(e) {error.textContent=e.message;}
  },'quiet danger'));
  footer.append(error,save); form.append(footer);
  form.onsubmit=async e=>{
    e.preventDefault();
    save.disabled=true;
    try {
      const body={name:name.value.trim(),provider:provider.value,base_url:base.value.trim(),api_key:key.value.trim(),
        limit:Number(limit.value),models:[...rows.children].map(row=>row.value())};
      if (!body.models.length) throw Error('请至少配置一个模型。');
      if (c.id) await put('/api/agent/connections/'+c.id,body);
      else await post('/api/agent/connections',body);
      d.close(); await refreshAgentStatus(); await showModels(); notify('连接已保存。');
    } catch(e) { error.textContent=e.message; } finally { save.disabled=false; }
  };
  d.append(form);document.body.append(d);d.showModal();
}

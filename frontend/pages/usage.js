import {$,node,notify} from '../shared/dom.js';
import {api} from '../services/client.js';
import {state} from '../state/store.js';
import {effortNames} from '../components/model-choice.js';

const actions={ask:'主对话',translate:'翻译',explain:'解释',explain_detail:'详细解释',selection_ask:'划词提问',summary:'当前页总结',study_plan:'学习计划',course_overview:'课程概况',compression:'历史压缩',diagnose:'连接测试'};
const status={complete:'完成',running:'运行中',cancelled:'取消',failed:'失败',interrupted:'中断'};
const sources={estimated:'估算',reported:'接口返回',unknown:'不完整',historical:'历史汇总'};
const colors=['#47776f','#73a5a0','#d9ac77','#818dab','#b499ac','#8db38a'];
const fmt=n=>n==null?'—':n.toLocaleString('zh-CN',{maximumFractionDigits:8});
const money=obj=>Object.entries(obj).map(([k,v])=>k+' '+fmt(v)).join(' · ')||'—';
const day=d=>[d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
function select(label,values) {
  const s=node('select');s.setAttribute('aria-label',label);
  for (const [v,text] of Object.entries(values)) s.add(new Option(text,v));
  return s;
}
function card(title,value,hint) {
  const b=node('section','usage-card');
  b.append(node('small','muted',title),node('strong','',value),node('small','muted',hint));return b;
}
function distribution(title,values,total,isModel) {
  const b=node('section','usage-card'), list=node('div','usage-list');
  b.append(node('h2','',title));
  const fills=[];let offset=0;
  Object.entries(values).sort((a,b)=>b[1].tokens-a[1].tokens).forEach(([k,v],i)=>{
    const line=node('div','model-row'),part=total?v.tokens/total*100:0,color=colors[i%colors.length];
    const dot=node('i');dot.style.backgroundColor=color;
    fills.push(color+' '+offset+'% '+(offset+part)+'%'); offset+=part;
    line.append(dot,node('span','',isModel?k:actions[k]||k),node('small','',fmt(v.tokens)+' · '+part.toFixed(1)+'%'));list.append(line);
  });
  const body=node('div','usage-body');
  if (isModel) {
    const ring=node('div','usage-ring');
    if (total) ring.style.background='conic-gradient('+fills.join(',')+')';
    body.append(ring);
  }
  if (!list.children.length) list.append(node('p','muted','暂无调用记录'));
  body.append(list);b.append(body);return b;
}
function chart(data,filters) {
  const b=node('section','usage-card'),top=node('div','model-row'),graph=node('div','usage-plot');
  const metric=select('统计指标',{tokens:'Token',...Object.fromEntries(Object.keys(data.summary.costs).map(k=>[k,'花费 · '+k]))});
  top.append(node('h2','','用量变化'),metric);b.append(top,graph);
  const days=Object.keys(data.day).sort();
  metric.onchange=()=>{
    graph.replaceChildren();
    if (!days.length) {graph.append(node('p','muted','此时间范围内还没有模型用量。'));return;}
    const first=filters.get('start')||days[0], last=filters.get('end')||days.at(-1);
    const span=Math.max(1,(Date.parse(last)-Date.parse(first))/86400000+1);
    const values=days.map(k=>metric.value==='tokens'?data.day[k].tokens:data.day[k].costs[metric.value]||0);
    const max=Math.max(...values,0);
    const plot=node('div','usage-bars');
    for (const [i,k] of days.entries()) {
      const bar=node('button','quiet');
      bar.style.left=((Date.parse(k)-Date.parse(first))/86400000+.5)*100/span+'%';
      bar.style.width='min(32px, '+75/span+'%)';
      bar.style.height=(max?values[i]/max*100:0)+'%';
      bar.title=k+' · '+fmt(values[i])+' '+metric.value;bar.setAttribute('aria-label',bar.title);
      plot.append(bar);
    }
    const axis=node('div','model-row');axis.append(node('small','muted',first),node('small','muted',last));
    graph.append(node('small','muted',fmt(max)),plot,axis);
  };
  metric.onchange();return b;
}

export async function showUsage(origin) {
  const root=$('usage-page'),body=node('div','usage-inner'),head=node('div','model-row'),filters=node('div','usage-filters'),report=node('div');
  const back=node('a','','← 返回'); back.href=origin;
  head.append(node('h1','','用量统计'),back);
  body.append(head,filters,report);root.replaceChildren(body);
  const {connections}=await api('/api/agent/connections');
  const period=select('时间范围',{today:'今天',week:'最近 7 天',month:'最近 30 天',all:'全部时间',custom:'自定义'});
  period.value='month';
  const start=node('input'),end=node('input');
  for (const el of [start,end]) {el.type='date';el.hidden=true;}
  start.setAttribute('aria-label','开始日期');end.setAttribute('aria-label','结束日期');
  const picks={
    course_id:select('课程',{'':'全部课程',...Object.fromEntries(state.courses.map(c=>[c.id,c.name]))}),
    connection_id:select('连接',{'':'全部 API',...Object.fromEntries(connections.map(c=>[c.id,c.name]))}),
    model:select('模型',{'':'全部模型',...Object.fromEntries(connections.flatMap(c=>c.models.map(m=>[m.model,m.model])))}),
    action:select('功能',{'':'全部功能',...actions})
  };
  const refresh=node('button','quiet','刷新');
  filters.append(period,start,end,...Object.values(picks),refresh);
  let ticket=0;
  async function load(page=1) {
    const version=++ticket, q=new URLSearchParams();
    for (const [k,el] of Object.entries(picks)) if (el.value) q.set(k,el.value);
    start.hidden=end.hidden=period.value!=='custom';
    if (!start.hidden) {
      if (start.value) q.set('start',start.value);
      if (end.value) q.set('end',end.value);
      if (start.value && end.value && start.value>end.value) return notify('结束日期不能早于开始日期。',true);
    } else if (period.value!=='all') {
      const d=new Date();q.set('end',day(d));d.setDate(d.getDate()-({today:0,week:6,month:29}[period.value]));q.set('start',day(d));
    }
    try {
      const [data,rows]=await Promise.all([api('/api/usage/trends?'+q),api('/api/usage/records?'+q+'&page='+page)]);
      if (ticket!==version) return;
      const t=data.summary, cards=node('div','usage-cards'),charts=node('div','usage-distributions');
      cards.append(card('总 Token',fmt(t.tokens),'输入 '+fmt(t.input)+' · 输出 '+fmt(t.output)),
        card('已知花费',money(t.costs),'其中估算 '+money(t.estimated_costs)+' · '+t.unpriced+' 次未计价'),
        card('模型调用',fmt(t.calls)+' 次',t.estimated+' 次估算用量 · '+t.unknown+' 次用量不完整'));
      charts.append(distribution('模型组成',data.model,t.tokens,true),distribution('功能用量',data.action,t.tokens,false));
      const scroll=node('div','usage-table'),table=node('table'),titles=node('tr');
      for (const name of ['时间','课程','功能','模型 / 强度','输入 / 输出','花费','状态','耗时']) titles.append(node('th','',name));
      table.append(titles);
      for (const row of rows.items) {
        const tr=node('tr');
        for (const value of [new Date(row.created_at).toLocaleString(),row.course||'—',actions[row.action]||row.action,
          row.model+' · '+(effortNames[row.effort]||'—'),fmt(row.input)+' / '+fmt(row.output)+' · '+sources[row.source],
          row.cost==null?'未计价':(row.cost_source==='estimated'?'≈ ':'')+row.currency+' '+fmt(row.cost),status[row.status]||row.status,
          row.duration_ms==null?'—':(row.duration_ms/1000).toFixed(1)+'s']) tr.append(node('td','',value));
        tr.title='缓存读取 '+fmt(row.cache_read)+' · 缓存写入 '+fmt(row.cache_write)+' · 推理 '+fmt(row.reasoning);
        table.append(tr);
      }
      scroll.append(table);
      const controls=node('div','model-row'),prev=node('button','quiet','上一页'),next=node('button','quiet','下一页');
      prev.disabled=page===1;next.disabled=!rows.more;prev.onclick=()=>load(page-1);next.onclick=()=>load(page+1);
      controls.append(node('h2','','调用记录'),prev,node('small','',String(page)),next);
      report.replaceChildren(cards,chart(data,q),charts,controls,scroll);
    } catch(e) {notify(e.message,true);}
  }
  filters.onchange=refresh.onclick=()=>load();
  await load();
}

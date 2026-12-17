import {$, node, notify} from '../shared/dom.js';
import {api, coursePath, post} from '../services/client.js';
import {operationPayload} from '../services/text-sources.js';
import {state} from '../state/store.js';

export const effortNames = {default:'默认', minimal:'极低', low:'低', medium:'中', high:'高', xhigh:'极高',max:'最高',off:'关闭', none:'关闭', on:'开启'};
export const put = (path, value) => api(path,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});

export class ModelChoice {
  constructor(workspace) {
    this.workspace = workspace;
    this.popup = $('model-popup');
    this.trigger = $('model-trigger');
    this.trigger.onclick = () => this.popup.hidden ? this.open() : this.close();
    document.addEventListener('pointerdown',e=>{ if (!$('model-choice').contains(e.target)) this.close(); });
    document.addEventListener('keydown',e=>{
      if (!this.popup.hidden && e.key==='Escape') { this.close(); this.trigger.focus(); }
    });
    $('question').addEventListener('input',()=>this.schedule());
    $('reader-surface').addEventListener('scroll',()=>this.schedule(),true);
    new MutationObserver(()=>this.schedule()).observe($('composer-skills'),{childList:true});
    this.version = 0;
  }
  async load(id) {
    this.close();
    const version = ++this.version;
    this.course = id;
    this.items = null;
    this.model = null;
    $('model-label').textContent='选择模型';
    $('effort-label').textContent='';
    $('budget-tip').textContent='正在估算上下文…';
    $('context-ring').style.setProperty('--fill','0%');
    try {
      const [data,pref] = await Promise.all([api('/api/agent/connections'),api(coursePath(id,'model'))]);
      if (id!==state.course?.id || version!==this.version) return;
      this.items = data.connections;
      this.update(pref);
    } catch(error) { if (version===this.version) notify(error.message,true); }
  }
  update(pref) {
    this.pref = pref;
    this.conn = this.items.find(c=>c.models.some(m=>m.id===pref.model_id));
    this.model = this.conn?.models.find(m=>m.id===pref.model_id);
    const model = this.model;
    this.effort = pref.efforts[pref.model_id] || model?.effort || 'default';
    $('model-label').textContent = model?.model || '重新选择模型';
    $('effort-label').textContent = model?.capabilities.levels.length ? '· '+effortNames[this.effort] : '';
    this.trigger.title = [this.conn?.name,model?.model,effortNames[this.effort]].filter(Boolean).join(' · ');
    this.schedule();
  }
  close() {
    this.popup.hidden = true;
    this.trigger.setAttribute('aria-expanded','false');
  }
  open(list=false) {
    if (!this.items) return;
    this.workspace.menu.close();
    this.workspace.skills.hide();
    const p = this.popup;
    p.replaceChildren();
    const row = (text,click,end='')=>{
      const b = node('button','quiet');
      b.type='button'; b.onclick=click;
      b.append(node('span','',text),node('span','',end)); p.append(b);
    };
    if (list) {
      row('‹  选择模型',()=>this.open());
      row('跟随全局默认',()=>this.choose(''),this.pref.inherited?'✓':'');
      let count=0;
      for (const c of this.items) {
        if (!c.configured) continue;
        const models = c.models.filter(m=>m.tools!==false);
        if (!models.length) continue;
        p.append(node('small','',c.name));
        for (const m of models) {
          count++;
          row(m.model,()=>this.choose(m.id),this.model?.id===m.id?'✓':'');
        }
      }
      if (count<2) p.append(node('small','','暂无其他可切换模型'));
    } else {
      row(this.model?.model || '选择模型',()=>this.open(true),'›');
      const levels = this.model?.capabilities.levels || [];
      if (!this.conn || this.conn.models.length===1) p.append(node('small','','当前连接暂无其他可切换模型'));
      p.append(node('small','',levels.length?'推理强度':'当前模型不支持调节推理强度或能力未知'));
      if (levels.length) for (const level of ['default',...levels]) {
        row(effortNames[level],()=>this.choose(this.model.id,level),level===this.effort?'✓':'');
      }
    }
    const a = node('a','','管理模型与 API ↗');
    a.href='#/settings/models'; a.onclick=()=>this.close(); p.append(a);
    p.hidden=false;
    this.trigger.setAttribute('aria-expanded','true');
    p.querySelector('button').focus({preventScroll:true});
  }
  async choose(model_id,effort) {
    const id=this.course;
    this.close(); this.trigger.focus();
    try {
      const pref=await put(coursePath(id,'model'),{model_id,effort});
      if (this.course===id) this.update(pref);
    } catch(error) { notify(error.message,true); }
  }
  schedule() {
    clearTimeout(this.timer);
    const ticket = this.ticket = Symbol();
    this.timer=setTimeout(async()=>{
      if (state.course?.id!==this.course || !this.model || this.workspace.chatRun.busy) return;
      const location=state.reader?.ready && state.document ? {...state.reader.getVisibleLocation(),document_id:state.document.id,revision:state.document.revision} : null;
      try {
        const data=await post(coursePath(this.course,'context'),{...operationPayload(location),question:$('question').value,
          offline_snapshot:state.offlineSnapshot,skill_ids:this.workspace.skills.selected.map(s=>s.id)});
        if (ticket===this.ticket && !this.workspace.chatRun.busy) this.paint(data);
      } catch (error) {
        if (ticket===this.ticket) { $('budget-tip').textContent=error.message; $('context-ring').style.setProperty('--fill','0%'); }
      }
    },400);
  }
  paint(data) {
    const percent=Math.round(data.used*100/data.limit), ring=$('context-ring');
    ring.style.setProperty('--fill',Math.min(percent,100)+'%');
    ring.style.setProperty('--ring',percent>=90?'#c46541':percent>=70?'#d2a155':'#66887f');
    const text=['上下文已使用约 '+percent+'%', '预计输入  '+data.used.toLocaleString()+' / '+data.limit.toLocaleString()+' tokens',
      '输出预留  '+(data.output??this.model?.output_tokens),'应用预算  '+(data.budget??this.model?.context_budget),
      '配置窗口  '+(data.window??this.model?.context_window),data.compressed?'历史对话已压缩':''].filter(Boolean).join('\n');
    $('budget-tip').textContent=text;
    ring.setAttribute('aria-label',text);
  }
}

import {node, notify} from '../shared/dom.js';
import {api} from '../services/client.js';
import {change} from '../services/extensions.js';
import {modal, field} from './extension-editor.js';
import {checkbox} from './plugin-permissions.js';

export function importPlugin(refresh, target, check=false) {
  const {dialog,body,footer,cancel,action} = modal(target?'更新插件':'导入插件');
  let token = '';
  const discard = () => {
    if (token) api('/api/agent/plugin-imports/'+token,{method:'DELETE'}).catch(()=>{});
  };
  dialog.addEventListener('close',discard);
  const preview = async form => {
    if (target && form) form.append('target',target.id);
    const progress = node('p','muted','正在读取并校验资源…');body.prepend(progress);
    const result = await api('/api/agent/'+(form?'plugin-imports/preview':'plugins/'+target.id+'/check-update'),
      {method:'POST',body:form}).finally(()=>progress.remove());
    token=result.token;
    if(!dialog.open) return discard();
    body.replaceChildren();footer.replaceChildren(cancel);
    if(result.choices) {
      body.append(node('p','','选择要导入的插件'));
      for (const path of result.choices) body.append(action(path+'plugin.yaml',async()=>{
        const next=new FormData();next.append('token',token);next.append('root',path||'.');await preview(next);
      },'extension-source'));
      return;
    }
    const {doc,existing}=result;
    const key=field(body,'插件 ID',doc.id,64);key.disabled=!!target;
    body.append(node('p','',doc.description||doc.name),node('p','muted','v'+doc.version+' · '+result.origin));
    if(existing) {
      const changes=[];
      for(const k of ['skills','servers','prompts']) {
        for(const name of new Set([...Object.keys(existing[k]),...Object.keys(doc[k])])) {
          const before=existing[k][name],after=doc[k][name];
          if(JSON.stringify(before)!==JSON.stringify(after)) changes.push((!before?'新增':!after?'删除':'修改')+' · '+k+' / '+name);
        }
      }
      for(const k of ['version','description','author','name','skill_refs','mcp_refs']) {
        if(JSON.stringify(existing[k])!==JSON.stringify(doc[k])) changes.push(k+'：'+existing[k]+' → '+doc[k]);
      }
      body.append(node('pre','',changes.join('\n')||'已是当前版本。'));
      if (target.modified) body.append(node('p','plugin-warning','此插件有本地修改。确认更新会替换当前内容，可在设置中回退。'));
      body.append(node('p','muted','变更过的 MCP 服务需重新审核授权。'));
    }
    if(result.missing.length) body.append(node('p','plugin-warning','请先安装缺少的依赖：'+result.missing.join('、')));
    if(result.ignored.length) body.append(node('p','muted','已忽略（不会运行）：'+result.ignored.join('、')));
    if(doc.skill_refs.length||doc.mcp_refs.length) body.append(node('p','','引用：'+[...doc.skill_refs,...doc.mcp_refs].join('、')));
    const selected=[],renames=[];
    if(result.loose) body.append(node('strong','plugin-label','选择要打包的 Skill'));
    for(const [name,skill] of Object.entries(doc.skills)) {
      if(result.loose) selected.push([name,checkbox(body,name,true)]);
      if(result.conflicts.includes(name)) {
        const ref=checkbox(body,'改为引用现有 '+name);
        const input=field(body,'名称冲突 · 为 '+name+' 指定新名称','',64);
        ref.onchange=()=>{input.disabled=ref.checked;};
        renames.push([name,ref,input]);
      }
      const box=node('details','plugin-box');
      box.append(node('summary','',name+' · '+skill.description),node('pre','',skill.instructions));
      for(const [file,text] of Object.entries(skill.references||{})) box.append(node('strong','',file),node('pre','',text));
      body.append(box);
    }
    for(const [name,server] of Object.entries(doc.servers)) {
      body.append(node('strong','plugin-label','MCP · '+name),node('pre','',JSON.stringify(server,null,2)));
    }
    for(const [name,text] of Object.entries(doc.prompts)) body.append(node('strong','plugin-label','提示词 · '+name),node('pre','',text));
    body.append(node('p','muted',target?'请核对更新内容后再替换本地版本。':'安装后默认停用，MCP 需要单独审核。'));
    footer.append(action(target?'确认更新':'确认安装',async()=>{
      const rename=Object.fromEntries(renames.map(([name,ref,input])=>[name,ref.checked?name:input.value.trim()]));
      if(target && target.modified && !confirm('确认替换当前本地修改？')) return;
      await change('plugin-imports/confirm',{id:key.value.trim(),token,rename,
        selected:result.loose?selected.filter(([,c])=>c.checked).map(([name])=>name):null},'POST',result.version);
      token='';dialog.close();await refresh();location.hash='#/extensions/plugins/'+key.value.trim();
      notify(target?'插件已更新。':'插件已安装，请检查后启用。');
    }));
    body.scrollTop=0;
  };
  if(check) {
    footer.append(cancel);
    return preview(null).catch(e=>body.append(node('p','extension-error',e.message)));
  }
  body.append(node('p','muted','支持 StudyPage 插件包，或含一个或多个 SKILL.md 的目录。选择一种来源即可。'));
  const zip=field(body,'本地 ZIP','',1024);zip.type='file';zip.accept='.zip';
  const folder=field(body,'本地文件夹','',1024);folder.type='file';folder.webkitdirectory=true;
  const url=field(body,'公开 GitHub 链接','',2048);url.placeholder='https://github.com/owner/repo';
  footer.append(cancel,action('读取预览',async()=>{
    if ([zip.files.length,folder.files.length,url.value.trim()].filter(Boolean).length!==1) throw new Error('请选择一种来源。');
    const form=new FormData();
    for(const file of [...zip.files,...folder.files]) {
      const path=file.webkitRelativePath||file.name;
      if(file.webkitRelativePath && path.split('/').some(x=>x.startsWith('.'))) continue;
      form.append('paths',path);
      const keep=file===zip.files[0]||/\.md$|(^|\/)plugin\.yaml$|\/mcp\/servers\.json$/i.test(path);
      form.append('files',keep?file:new Blob(),'upload');
    }
    if(url.value.trim()) form.append('url',url.value.trim());
    await preview(form);
  }));
}

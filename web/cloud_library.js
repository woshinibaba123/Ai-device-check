/* Cloud library settings. Tokens stay in the local backend and are never echoed. */
(() => {
  const panel=document.createElement('details');panel.className='card';panel.id='cloudLibraryPanel';
  const title=document.createElement('summary');title.textContent='云端脚本与用例库';panel.append(title);
  const intro=document.createElement('p');intro.textContent='用例和脚本手动发布；知识库、执行经验和可复用计划缓存自动上传与获取（上传需发布权限）。账号密码和本机设备配置保存在本机；同步不自动运行测试。';panel.append(intro);
  const local=document.createElement('details'),summary=document.createElement('summary');
  summary.textContent='本机运行参数（所有用例和脚本共用）';
  local.append(summary,'单条用例可在测试数据填写“测试门店=门店名称”，优先使用该值。');
  const fields={},modified=new Set();
  for(const [key,label,type,placeholder] of [['url','服务地址','url','https://用例库服务地址'],['read_token','只读令牌','password','已配置时留空保留'],['write_token','发布令牌（仅维护者）','password','普通使用者无需填写'],['target_store','本机目标门店（用于 {{target_store}}）','text','填写测试账号有权限访问的完整门店名称'],['target_robot','本机设备标识（脚本需要时填写）','text','设备编码或MAC']]){
    const l=document.createElement('label');l.textContent=label;const input=document.createElement('input');input.type=type;input.name=key;input.placeholder=placeholder;input.autocomplete='off';fields[key]=input;l.append(input);if(key.startsWith('target_')){
      local.append(l);
      input.oninput=()=>modified.add(key);
    }else panel.append(l);
  }
  const feedback=document.createElement('span'),saveLocal=document.createElement('button');
  saveLocal.type='button';saveLocal.className='secondary';saveLocal.textContent='保存本机参数';
  feedback.setAttribute('role','status');
  local.append(saveLocal,feedback);
  saveLocal.onclick=async()=>{
    if(!modified.size)return;
    saveLocal.disabled=true;
    const changes=Object.fromEntries([...modified].map(k=>[k,fields[k].value]));
    try{
      const result=await api('/config',changes);
      for(const k of Object.keys(changes))if(fields[k].value===changes[k])modified.delete(k);
      updateBindings(result);
      feedback.textContent=' 已保存到本机';
    }catch(e){feedback.textContent=e.message}
    finally{saveLocal.disabled=false}
  };
  local.oninput=()=>feedback.textContent=' 尚未保存';
  const auto=document.createElement('input');auto.type='checkbox';auto.style.width='auto';const autoLabel=document.createElement('label');autoLabel.append(auto,' 启动及每5分钟检查云端更新（本地修改保留）');panel.append(autoLabel);
  const note=document.createElement('p');note.setAttribute('role','status');
  const buttons=document.createElement('div');buttons.style.cssText='display:flex;gap:8px;flex-wrap:wrap';panel.append(buttons,note);
  const history=document.createElement('select');history.setAttribute('aria-label','云端历史版本');panel.append(history);
  const toast=document.createElement('div');toast.className='cloud-success-toast';
  toast.setAttribute('role','status');toast.setAttribute('aria-atomic','true');
  document.body.append(toast);
  let toastTimer;
  function showSuccess(message){
    clearTimeout(toastTimer);
    toast.textContent=message;
    toastTimer=setTimeout(()=>{toast.textContent='';},4500);
  }
  const at=document.getElementById('parsedCaseLibrary');if(at)at.before(panel);else document.body.append(panel);
  if(at)at.querySelector('h2').after(local);else panel.after(local);
  let state={},busy=false,dirty=false,displayedLibraryVersion=null;const dirtyDrafts=new Set();
  for(const id of ['cleanRobotDraft','callTaskDraft'])document.getElementById(id)?.addEventListener('input',()=>dirtyDrafts.add(id));
  panel.addEventListener('input',()=>{dirty=true;});
  async function api(path='',body){const r=await fetch('/api/cloud-library'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await r.json();if(!r.ok)throw Error(data.error||'云端请求失败');return data;}
  function statusText(){if(!state.read_configured)return '尚未配置云端访问令牌，本机脚本和用例仍可使用。';const m=state.memory_sync||{};return '本机已同步版本：'+state.version+(state.last_sync?' · '+state.last_sync:'')+(state.last_error?' · '+state.last_error:'')+(state.conflicts?.length?' · '+state.conflicts.length+' 项本地修改已保留':'')+(m.last_sync?' · 知识与缓存同步：'+m.last_sync:'')+(m.pending?' · 待上传 '+m.pending+' 条':'')+(m.last_error?' · 知识与缓存：'+m.last_error:'');}
  function updateBindings(result){
    for(const key of ['target_store','target_robot']){
      state[key]=result[key]||'';
      if(!modified.has(key))fields[key].value=state[key];
    }
    window.cloudBindingStatus={store:!!state.target_store,robot:!!state.target_robot};
    window.dispatchEvent(new Event('cloud-bindings-changed'));
  }
  async function reload(){
    state=await api();
    updateBindings(state);
    fields.url.value=state.url;auto.checked=state.auto_sync;publish.disabled=!state.can_publish||Boolean(state.conflicts?.length);rollback.disabled=!state.can_publish;fields.read_token.placeholder=state.read_configured?'已配置（不显示），留空保留':'填写只读令牌';fields.write_token.placeholder=state.can_publish?'已配置（不显示），留空保留':'普通使用者无需填写';note.textContent=statusText();}
  async function action(fn,manual=false){if(busy)return;busy=true;if(manual){clearTimeout(toastTimer);toast.textContent='';}for(const b of buttons.children)b.disabled=true;try{await window.flushParsedCases?.();const message=await fn();if(manual&&message)showSuccess(message);}catch(e){note.textContent=e.message;}finally{busy=false;publish.disabled=!state.can_publish||Boolean(state.conflicts?.length);rollback.disabled=!state.can_publish;for(const b of buttons.children)if(b!==publish&&b!==rollback)b.disabled=false;}}
  function button(label,fn){const b=document.createElement('button');b.type='button';b.className='secondary';b.textContent=label;b.onclick=()=>action(fn,true);buttons.append(b);return b;}
  const save=button('保存连接配置',async()=>{await api('/config',{url:fields.url.value,read_token:fields.read_token.value,write_token:fields.write_token.value,auto_sync:auto.checked});fields.read_token.value='';fields.write_token.value='';dirty=false;await reload();note.textContent='已保存到本机。'+statusText();return '连接配置已保存';});
  async function refreshLibraries(){
    await window.refreshParsedLibrary?.();
    const flows=await (await fetch('/api/preset-flows')).json();
    if(typeof flowRecipes!=='undefined'){
      flowRecipes=flows;const modules=document.getElementById('flowModule');const old=modules.value,recipe=document.getElementById('flowRecipe'),oldRecipe=recipe.value,params=new Map([...document.querySelectorAll('#flowParameters input')].map(f=>[f.dataset.key,f.value]));modules.replaceChildren();for(const m of new Set(flows.map(f=>f.module)))modules.add(new Option(m,m));if([...modules.options].some(o=>o.value===old))modules.value=old;modules.onchange?.();if([...recipe.options].some(o=>o.value===oldRecipe)){recipe.value=oldRecipe;recipe.onchange?.();for(const f of document.querySelectorAll('#flowParameters input'))if(params.has(f.dataset.key))f.value=params.get(f.dataset.key);}
      if(typeof appendBusinessScripts==='function')appendBusinessScripts();
    }
    if(typeof refreshModules==='function')await refreshModules();
    const quick=await api('/quick-scripts');
    for(const [id,raw] of Object.entries(quick)){
      const field=document.getElementById(id);if(!field)continue;
      if(raw.includes('{{target_store}}')||raw.includes('{{target_robot}}')&&!state.target_robot){note.textContent+=' · 旧版脚本缺少运行参数';continue;}
      const value=raw.replaceAll('{{target_robot}}',state.target_robot||'');let last='';try{last=localStorage.getItem('devicecheck-cloud-draft:'+id)||'';}catch{}
      if((dirtyDrafts.has(id)||last&&field.value!==last)&&field.value!==value){note.textContent+=' · '+id+' 的本机编辑已保留';continue;}
      field.value=value;try{localStorage.setItem('devicecheck-cloud-draft:'+id,value);}catch{}
    }
  }
  async function sync(resolve=false){const hadConflicts=Boolean(state.conflicts?.length);const r=await api('/sync',{resolve_conflicts:resolve});await reload();note.textContent='已同步云端版本 '+r.version+'。'+(r.conflicts?.length?'有 '+r.conflicts.length+' 项冲突，本机修改未覆盖。':'');if(resolve||r.updated||displayedLibraryVersion!==state.url+':'+r.version){await refreshLibraries();displayedLibraryVersion=state.url+':'+r.version;}
    if(r.conflicts?.length)return;
    if(!r.version)return '检查完成，云端暂无已发布版本';
    if(resolve&&hadConflicts)return '冲突已处理，已同步云端版本 '+r.version;
    return '已同步云端版本 '+r.version;
  }
  button('检查更新并同步',()=>sync());
  button('备份本机冲突并采用云端',async()=>{if(!confirm('将先备份本机内容，再用云端版本替换冲突条目。继续？'))return;return sync(true);});
  const publish=button('发布当前脚本和用例',async()=>{const quick_scripts={};for(const id of ['cleanRobotDraft','callTaskDraft']){const f=document.getElementById(id);if(f)quick_scripts[id]=f.value;}const r=await api('/publish',{quick_scripts,note:'工具界面发布'});dirtyDrafts.clear();for(const [id,value] of Object.entries(quick_scripts))try{localStorage.setItem('devicecheck-cloud-draft:'+id,value);}catch{}await reload();await refreshLibraries();note.textContent='已发布版本 '+r.version+'：'+r.presets+' 个流程，'+r.suites+' 个用例组。其他客户端下次同步后可用。';return '发布成功，云端版本 '+r.version;});
  button('查看历史版本',async()=>{const releases=await api('/history');history.replaceChildren();for(const r of releases)history.add(new Option('版本 '+r.version+' · '+r.published_at+' · '+r.note,r.version));if(!releases.length)note.textContent='云端尚未发布版本';return releases.length?'已加载 '+releases.length+' 个历史版本':'查询完成，暂无历史版本';});
  const rollback=button('回滚至所选历史版本',async()=>{if(!history.value)throw Error('请先加载并选择历史版本');if(!confirm('回滚会发布一个新版本，并备份本机内容后同步。继续？'))return;const r=await api('/rollback',{version:Number(history.value)});await reload();await refreshLibraries();note.textContent='已恢复历史内容，新版本为 '+r.version;return '回滚成功，当前云端版本 '+r.version;});
  publish.disabled=true;rollback.disabled=true;
  button('清除本机访问令牌',async()=>{await api('/config',{url:state.url,clear_read_token:true,clear_write_token:true});fields.read_token.value='';fields.write_token.value='';dirty=false;await reload();return '本机保存的访问令牌已清除';});
  async function check(){if(busy||dirty||panel.contains(document.activeElement)||document.getElementById('parsedCaseLibrary')?.contains(document.activeElement))return;await reload();if(state.auto_sync&&state.read_configured)await action(()=>sync());}
  reload().then(()=>setTimeout(()=>check().catch(e=>{note.textContent=e.message;}),1000)).catch(e=>{note.textContent=e.message;});
  setInterval(()=>check().catch(e=>{note.textContent=e.message;}),300000);
})();

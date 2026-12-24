/* Persistent parsed-case library. Business text and executable plans are separate. */
(() => {
  const card=document.createElement('div');card.className='card';card.id='parsedCaseLibrary';
  const heading=document.createElement('h2');heading.textContent='已解析用例';
  const intro=document.createElement('p');intro.textContent='解析结果自动保存在本机。选择已保存用例即可测试；编辑后自动保存，也可重新 AI 分析。';
  const status=document.createElement('p');status.setAttribute('role','status');status.style.cssText='font-size:13px;min-height:22px';
  const toolbar=document.createElement('div');toolbar.style.cssText='display:flex;gap:8px;flex-wrap:wrap;align-items:center';
  const groups=document.createElement('select');groups.setAttribute('aria-label','已解析用例组');groups.style.cssText='flex:1;min-width:220px;margin:0';
  const button=(text,fn)=>{const b=document.createElement('button');b.type='button';b.className='secondary';b.textContent=text;b.onclick=fn;return b};
  const refresh=button('刷新列表',()=>loadList().catch(fail));
  toolbar.append(groups,refresh);
  const controls=document.createElement('div');controls.hidden=true;
  const nameLabel=document.createElement('label');nameLabel.textContent='用例组名称';
  const name=document.createElement('input');name.setAttribute('aria-label','用例组名称');
  const sourceInfo=document.createElement('p');sourceInfo.style.cssText='font-size:12px;color:#66788c';
  const logPanel=document.createElement('details'),logHeading=document.createElement('summary'),logBody=document.createElement('pre');
  logHeading.textContent='操作与 AI 分析日志';logBody.style.cssText='max-height:260px;overflow:auto;white-space:pre-wrap;font-size:12px';
  const refreshLogs=button('刷新日志',()=>loadLogs().catch(fail));
  const downloadLogs=document.createElement('a');downloadLogs.textContent='下载日志';downloadLogs.style.marginLeft='12px';
  logPanel.append(logHeading,refreshLogs,downloadLogs,logBody);
  const actions=document.createElement('div');actions.style.cssText='display:flex;gap:8px;flex-wrap:wrap;margin:12px 0';
  const list=document.createElement('div');list.style.cssText='max-height:330px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px';
  const editor=document.createElement('div');
  const all=button('全选',()=>{if(!suite)return;chosen=new Set(suite.cases.map(c=>c.id));renderList()});
  const none=button('清空选择',()=>{chosen.clear();renderList()});
  const run=button('测试所选用例',()=>runSelected().catch(fail));
  const analyze=button('重新 AI 分析所选',()=>analyzeSelected().catch(fail));
  const analyzeAll=button('重新 AI 分析整组',()=>analyzeSelected(true).catch(fail));
  const remove=button('删除本组',()=>deleteGroup().catch(fail));
  actions.append(all,none,run,analyze,analyzeAll,remove);
  const filter=document.createElement('input');filter.placeholder='筛选已解析用例标题';filter.setAttribute('aria-label','筛选已解析用例标题');filter.oninput=renderList;
  const caseLayout=document.createElement('div');caseLayout.className='parsed-case-layout';
  const caseSidebar=document.createElement('div');list.classList.add('parsed-case-list');editor.className='parsed-case-editor';
  caseSidebar.append(filter,list);caseLayout.append(caseSidebar,editor);
  const preflight=document.createElement('div');
  preflight.setAttribute('role','status');
  preflight.style.cssText='font-size:13px;color:#875216;line-height:1.7;margin:6px 0';
  controls.append(nameLabel,name,sourceInfo,actions,preflight,logPanel,caseLayout);
  card.append(heading,intro,toolbar,status,controls);
  document.getElementById('excelConversionCard').after(card);
  const open=button('已解析用例',()=>{showWorkspace('config');card.scrollIntoView({behavior:'smooth',block:'start'});loadList().catch(fail)});
  open.id='parsedLibraryEntry';
  excelEntryButton.after(open);
  let suite=null,selectedCase=null,chosen=new Set(),pending=new Map(),timer=null,queue=Promise.resolve(),saveError=null,writing=0,moduleAccounts={};
  const ACCOUNT_LIST_KEY='devicecheck-module-accounts';
  const moduleOf=c=>/^(门店管理|门店地址管理|门店信息管理|门头照)/.test((c.module||'').split('|').at(-1).trim())?'门店管理':c.module||'未分类';
  const legacyStoreAccounts=()=>new Set(suite.cases.filter(c=>moduleOf(c)==='门店管理').map(c=>moduleAccounts[c.module]).filter(Boolean));
  const storeAccountConflict=()=>!moduleAccounts['门店管理']&&legacyStoreAccounts().size>1;
  function migrateModuleAccounts(){
    if(moduleAccounts['门店管理'])return;
    const legacy=legacyStoreAccounts();
    if(legacy.size===1){moduleAccounts['门店管理']=[...legacy][0];persistModuleAccounts();}
  }

  const readAccounts=()=>{try{const v=JSON.parse(localStorage.getItem(ACCOUNT_LIST_KEY));return Array.isArray(v)?v.filter(x=>typeof x==='string'&&x):[]}catch{return[]}};
  const writeAccounts=list=>{try{localStorage.setItem(ACCOUNT_LIST_KEY,JSON.stringify(list))}catch{}};
  const DEFAULT_ACCOUNT_KEY='devicecheck-parsed-default-account';
  function defaultAccount(){
    try{
      const value=localStorage.getItem(DEFAULT_ACCOUNT_KEY);
      return readAccounts().includes(value)?value:'';
    }catch{return ''}
  }
  const loadModuleAccounts=()=>{try{const v=JSON.parse(localStorage.getItem('devicecheck-module-accounts:'+(suite?.id||'')));return v&&typeof v==='object'&&!Array.isArray(v)?v:{}}catch{return{}}};
  const persistModuleAccounts=()=>{try{localStorage.setItem('devicecheck-module-accounts:'+(suite?.id||''),JSON.stringify(moduleAccounts))}catch{}};
  const accountPanel=document.createElement('details');accountPanel.className='parsed-account-panel';
  const accountSummary=document.createElement('summary');accountSummary.textContent='测试账号（按模块分配用）';
  const accountHint=document.createElement('p');accountHint.className='parsed-account-hint';
  accountHint.textContent='模块可以单独指定账号，其余模块使用此处的默认账号。换账号时先退出再登录，密码保存在本机凭据库。';
  const accountName=document.createElement('input');accountName.placeholder='测试账号';accountName.setAttribute('aria-label','新增测试账号');
  const accountPassword=document.createElement('input');accountPassword.type='password';accountPassword.placeholder='密码（存入钥匙串）';accountPassword.setAttribute('aria-label','新增测试账号密码');
  const saveAccountButton=button('保存账号',()=>saveAccount().catch(fail));
  const accountForm=document.createElement('div');accountForm.className='parsed-account-form';
  accountForm.append(accountName,accountPassword,saveAccountButton);
  const accountList=document.createElement('div');
  accountPanel.append(accountSummary,accountHint,accountForm,accountList);
  caseSidebar.prepend(accountPanel);
  function renderAccountList(){
    accountList.replaceChildren();
    const accounts=readAccounts();
    if(!accounts.length){const p=document.createElement('p');p.className='parsed-account-empty';p.textContent='还没有保存过的账号。也可以在上方「登录」设置里保存第一个账号。';accountList.append(p);return}
    for(const account of accounts){
      const row=document.createElement('div');row.className='parsed-account-row';
      const name=document.createElement('span');name.textContent=account;name.title=account;
      const isDefault=account===defaultAccount();
      const setDefault=button('设为默认',()=>{
        try{localStorage.setItem(DEFAULT_ACCOUNT_KEY,account)}catch{fail(Error('未能保存默认账号'));return}
        renderAccountList();renderList();note('已设置默认测试账号');
      });
      setDefault.setAttribute('aria-label','将 '+account+' 设为默认账号');
      const badge=document.createElement('small');badge.className='parsed-account-default';badge.textContent='默认账号';
      const remove=button('删除',async()=>{
        try{
          const r=await fetch('/api/login/credentials',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({operation:'delete',account})});
          if(!r.ok)throw Error((await r.json()).error||'账号删除失败');
        }catch(e){fail(e);return}
        if(account===defaultAccount()){try{localStorage.removeItem(DEFAULT_ACCOUNT_KEY)}catch{}}
        writeAccounts(readAccounts().filter(a=>a!==account));
        for(const [m,a] of Object.entries(moduleAccounts))if(a===account)delete moduleAccounts[m];
        persistModuleAccounts();renderAccountList();renderList();note('已删除账号 '+account+' 及其钥匙串密码');
      });
      row.append(name,isDefault?badge:setDefault,remove);accountList.append(row);
    }
  }
  async function saveAccount(){
    const account=accountName.value.trim(),password=accountPassword.value;
    if(!account)throw Error('请输入要保存的测试账号');
    if(!password)throw Error('请输入该账号的密码，密码只保存在本机钥匙串');
    const r=await fetch('/api/login/credentials',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({operation:'save',account,password})});
    const data=await r.json();if(!r.ok)throw Error(data.error||'账号密码保存失败');
    const list=readAccounts();if(!list.includes(account))list.push(account);
    writeAccounts(list);accountName.value='';accountPassword.value='';
    renderAccountList();renderList();note('账号已保存，可在各模块组右侧选择');
  }
  const draftKey=(suiteId,caseId)=>'devicecheck-test-data-draft:'+suiteId+':'+caseId;
  function readDraft(suiteId,caseId){
    try{
      const draft=JSON.parse(localStorage.getItem(draftKey(suiteId,caseId)));
      return draft&&typeof draft.base==='string'&&typeof draft.value==='string'?draft:null;
    }catch{return null}
  }
  function writeDraft(suiteId,caseId,draft){
    try{
      if(draft&&[draft.base,draft.value].some(v=>variables({test_data:v}).issues.some(x=>x.includes('凭据'))))draft=null;
      if(draft)localStorage.setItem(draftKey(suiteId,caseId),JSON.stringify(draft));
      else localStorage.removeItem(draftKey(suiteId,caseId));
    }catch{}
  }
  const tag=c=>c.needs_reanalysis?'待重新分析':c.plan?(c.partial_reason?'部分步骤':'可测试'):'待绑定';
  const fail=e=>{status.textContent=e.message||String(e);status.style.color='#b42318'};
  const note=text=>{status.textContent=text;status.style.color='';};
  async function request(path,body,keepalive=false){
    const payload=body===undefined?null:JSON.stringify(body);
    const r=await fetch('/api/parsed-cases'+path,payload===null?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:payload,keepalive:keepalive&&new TextEncoder().encode(payload).length<48*1024});
    const data=await r.json();if(!r.ok)throw Error(data.error||'用例库请求失败');return data;
  }
  async function loadLogs(id=suite?.id){
    if(!id)return;
    const data=await request('/logs/'+encodeURIComponent(id));
    if(suite?.id!==id)return;
    logBody.textContent=data.events.length?data.events.map(event=>new Date(event.time).toLocaleString()+'  '+event.message+(event.case_id?' · '+event.case_id:'')+(event.fields?.length?' · 字段：'+event.fields.join('、'):'')+(event.batch_id?' · 批次：'+event.batch_id:'')).join('\n'):'暂无操作日志，后续解析、编辑、删除、重新分析和测试操作会自动记录。';
    logBody.scrollTop=logBody.scrollHeight;
    downloadLogs.href='/api/parsed-cases/logs/'+encodeURIComponent(id);
    downloadLogs.download=(suite.source_filename||suite.name)+'-操作日志.json';
  }
  const credentialKey=/账号|帐号|密码|口令|令牌|密钥|凭据|account|password|passwd|token|secret|api[ _-]?key|^(?:user[ _-]?name|pwd)$/i;
  function variables(c){
    const values=new Map(), issues=[], required=new Set();
    for(const line of (c.test_data||'').split(/\r?\n/)){
      const match=line.match(/^\s*(?:【\d+】\s*)?([^：:=＝{}]+?)[：:=＝](.*)$/);
      if(!match)continue;
      const key=match[1].trim(), value=match[2].trim();
      if(!key)continue;
      if(credentialKey.test(key)){
        if(value&&value!=='[本机数据]'&&value!=='[已隐藏]')issues.push('登录凭据请使用本机安全配置');
        continue;
      }
      if(!values.has(key))values.set(key,new Set());
      values.get(key).add(value);
    }
    for(const m of JSON.stringify(c.plan||{}).matchAll(/\$\{([^{}]+)\}/g)){
      const key=m[1].trim();
      if(['storefront_store','storefront_store_id'].includes(key))continue;
      required.add(key);
    }
    for(const key of required){
      if(credentialKey.test(key))issues.push('登录凭据请使用本机安全配置');
      else if(!values.has(key)||values.get(key).has(''))issues.push('缺少必需变量 '+key);
    }
    for(const [key,set] of values){
      if(set.size>1&&(required.has(key)||!['枚举','文案/枚举','按钮文案'].includes(key)))issues.push('同名变量值冲突 '+key);
    }
    return {issues,required};
  }
  function updatePreflight(){
    if(!suite)return;
    const config=window.cloudBindingStatus||{},missing=[],partial=[];
    function openCase(c,field,issues=[]){
      return async()=>{
        try{
          await flush();
          selectedCase=c.id;
          renderEditor();
          const input=editor.querySelector('[aria-label="编辑用例'+field+'"]');
          const examples=[];
          if(issues.includes('缺少测试门店'))examples.push('测试门店=完整门店名称');
          if(issues.includes('需填写唯一的机器人生产编号'))examples.push('机器人生产编号=实际生产编号');
          for(const issue of issues)if(issue.startsWith('缺少必需变量 '))examples.push(issue.slice('缺少必需变量 '.length)+'=实际值');
          if(examples.length){
            const hint=document.createElement('small');
            hint.style.cssText='display:block;color:#875216;white-space:pre-line';
            hint.textContent='每行填写一项，已有同名字段请直接修改\n'+examples.join('\n');
            input.before(hint);
          }
          input.scrollIntoView({block:'center'});
          input.focus();
        }catch(e){fail(e)}
      };
    }
    for(const c of suite.cases){
      if(!chosen.has(c.id))continue;
      if(c.plan&&c.partial_reason)partial.push([c,[c.partial_reason]]);
      const issues=variables(c).issues;
      if(c.plan?.steps?.some(s=>s.action==='input_robot_test_number')){
        const data=(c.test_data||'')+'\n'+(c.precondition||'');
        const matches=data.matchAll(/^[ \t]*(?:【\d+】[ \t]*)?(?:机器人(?:生产)?编号|机器人机编|机编)[ \t]*[：:=＝][ \t]*([A-Za-z0-9][A-Za-z0-9_-]{3,63})(?=\s|[（(，,。；;]|$)/gm);
        if(new Set(Array.from(matches,m=>m[1])).size!==1)issues.push('需填写唯一的机器人生产编号');
      }
      const raw=JSON.stringify(c);
      const names=new Set(Array.from((c.test_data||'').matchAll(/^[ \t]*(?:【\d+】[ \t]*)?测试门店[ \t]*[：:=＝][ \t]*([^\r\n]*)/gm),m=>m[1].trim()).filter(n=>n&&n!=='{{target_store}}'));
      if(!config.store&&raw.includes('{{target_store}}')&&names.size!==1)issues.push('缺少测试门店');
      if(!config.robot&&raw.includes('{{target_robot}}'))issues.push('缺少本机设备标识');
      if(issues.length)missing.push([c,issues]);
    }
    const expanded=preflight.querySelector('[data-partial]')?.open;
    preflight.replaceChildren();
    preflight.hidden=!missing.length&&!partial.length;
    function section(rows,isPartial){
      if(!rows.length)return;
      const box=document.createElement('details'),title=document.createElement('summary');
      if(isPartial)box.dataset.partial='true';
      box.open=!isPartial||!!expanded;
      title.textContent=rows.length+(isPartial?' 条用例步骤不完整，无法完整验证':' 条所选用例需要补充或修正数据');
      const body=document.createElement('div');
      body.style.cssText='max-height:280px;overflow:auto';
      for(const [c,issues] of rows){
        const row=document.createElement('div');
        row.style.cssText='display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:6px;border-bottom:1px solid #e4eaf2';
        const label=document.createElement('span');
        label.style.cssText='flex:1;min-width:180px;overflow-wrap:anywhere;color:#344961';
        label.textContent=c.id+' · '+c.title;
        row.append(label,issues.join('、'));
        if(isPartial)row.append(button('查看步骤',openCase(c,'业务步骤')));
        else{
          if(issues.some(x=>x!=='缺少本机设备标识'))row.append(button('填写测试数据',openCase(c,'测试数据',issues)));
          for(const [issue,key,text] of [['缺少测试门店','target_store','设置默认门店'],['缺少本机设备标识','target_robot','填写设备标识']]){
            if(issues.includes(issue))row.append(button(text,()=>{
              const input=card.querySelector('input[name="'+key+'"]');
              input.closest('details').open=true;
              input.scrollIntoView({block:'center'});
              input.focus();
            }));
          }
        }
        body.append(row);
      }
      box.append(title,body);preflight.append(box);
    }
    section(missing,false);section(partial,true);
  }
  window.addEventListener('cloud-bindings-changed',updatePreflight);
  function activate(){
    if(!suite)return;
    updatePreflight();
    const mapping={}, fallback=defaultAccount();
    for(const c of suite.cases)if(chosen.has(c.id)){
      const module=moduleOf(c), account=moduleAccounts[module]||fallback;
      if(account)mapping[module]=account;
    }
    window.selectedParsedSuite={id:suite.id,revision:suite.revision,case_ids:[...chosen],module_accounts:mapping,default_account:fallback};
    try{localStorage.setItem('devicecheck-parsed-suite',suite.id)}catch{}
  }
  function readyOptions(rows){
    groups.replaceChildren(new Option(rows.length?'选择已保存的用例组':'暂无解析结果，先在下方读取 Excel 并生成步骤',''));
    for(const item of rows)groups.add(new Option(item.name+' · '+item.total+' 条 / '+item.ready+' 条可测试',item.id));
    if(suite&&rows.some(r=>r.id===suite.id))groups.value=suite.id;
  }
  async function loadList(){
    const rows=await request('');readyOptions(rows);
    if(!suite){let remembered='';try{remembered=localStorage.getItem('devicecheck-parsed-suite')||''}catch{}
      if(rows.length)await loadSuite(rows.some(r=>r.id===remembered)?remembered:rows[0].id);
      else note('暂无已保存用例。新的解析结果会自动保存，也会导入已有的历史解析结果。');
    }
    return rows;
  }
  async function loadSuite(id){
    await flush();suite=await request('/'+encodeURIComponent(id));groups.value=id;selectedCase=suite.cases[0]?.id||null;moduleAccounts=loadModuleAccounts();collapsed=new Set();migrateModuleAccounts();
    const recoverable=[];
    for(const c of suite.cases){
      const draft=readDraft(id,c.id),saved=c.test_data||'';
      if(!draft)continue;
      if(draft.value===saved){writeDraft(id,c.id,null);continue;}
      recoverable.push(c.id);
      if(draft.base===saved)queueEdit(c.id,'test_data',draft.value);
    }
    if(recoverable.length)selectedCase=recoverable[0];
    chosen=new Set(suite.cases.map(c=>c.id));name.value=suite.name;controls.hidden=false;saveError=null;activate();renderList();renderEditor();
    sourceInfo.textContent=suite.cloud_origin?'云端版本 '+suite.cloud_origin.version+' · 可在本机运行参数中设置默认门店和设备':'来源 Excel：'+(suite.source_filename||'历史记录尚未关联原文件');
    await loadLogs(id);
    if(pending.size){note('已恢复本机测试数据草稿，正在保存…');await drain();}
    else if(recoverable.length)note('已恢复本机测试数据草稿，请核对后编辑保存。');
    else note('已加载 '+suite.cases.length+' 条 · 保存在本机，修改后自动保存');
  }
  groups.onchange=()=>{if(groups.value)loadSuite(groups.value).catch(fail)};
  let collapsed=new Set();
  function renderList(){
    list.replaceChildren();if(!suite)return;
    const kw=filter.value.trim().toLowerCase();
    const rows=suite.cases.filter(c=>c.title.toLowerCase().includes(kw));
    const buckets=new Map();
    for(const c of rows){const m=moduleOf(c);if(!buckets.has(m))buckets.set(m,[]);buckets.get(m).push(c)}
    const accounts=readAccounts();
    for(const [m,items] of buckets){
      const group=document.createElement('div');group.className='parsed-group';list.append(group);
      const head=document.createElement('div');head.className='parsed-group-head';
      const collapsedNow=collapsed.has(m)&&!kw;
      const toggle=button('',()=>{if(collapsed.has(m))collapsed.delete(m);else collapsed.add(m);renderList()});
      toggle.className='parsed-group-toggle';toggle.setAttribute('aria-label','展开或收起模块 '+m);
      toggle.setAttribute('aria-expanded',String(!collapsedNow));toggle.title=collapsedNow?'展开模块':'收起模块';
      const check=document.createElement('input');check.type='checkbox';check.style.width='auto';check.style.margin='0';
      const moduleCases=suite.cases.filter(c=>moduleOf(c)===m);
      const allChecked=moduleCases.every(c=>chosen.has(c.id)),someChecked=moduleCases.some(c=>chosen.has(c.id));
      check.checked=allChecked;check.indeterminate=someChecked&&!allChecked;
      check.setAttribute('aria-label','全选模块 '+m);
      check.onchange=()=>{if(check.checked)for(const c of moduleCases)chosen.add(c.id);else for(const c of moduleCases)chosen.delete(c.id);activate();renderList()};
      const leaf=m.includes('|')?m.slice(m.lastIndexOf('|')+1):m;
      const label=button(leaf.trim()||m,()=>{if(collapsed.has(m))collapsed.delete(m);else collapsed.add(m);renderList()});
      label.className='parsed-group-name';label.title=m;
      const count=document.createElement('small');count.className='parsed-group-count';count.textContent=moduleCases.filter(c=>chosen.has(c.id)).length+'/'+moduleCases.length;
      const sel=document.createElement('select');sel.className='parsed-group-account';sel.setAttribute('aria-label','模块 '+m+' 使用的测试账号');
      const fallback=defaultAccount();
      sel.append(new Option(fallback?'默认 · '+fallback:'默认账号',''));
      for(const a of accounts)sel.append(new Option(a,a));
      const assigned=moduleAccounts[m]||'';
      if(assigned&&![...sel.options].some(o=>o.value===assigned)){sel.append(new Option(assigned+'（已删除）',assigned))}
      if(m==='门店管理'&&storeAccountConflict()){
        const conflict=new Option('请选择模块账号','__store_account_conflict__');
        conflict.disabled=true;sel.append(conflict);sel.value=conflict.value;
      }else sel.value=assigned;
      sel.title=sel.options[sel.selectedIndex]?.text||'默认账号';
      sel.onchange=()=>{if(m==='门店管理')for(const c of moduleCases)if(c.module!==m)delete moduleAccounts[c.module];if(sel.value)moduleAccounts[m]=sel.value;else delete moduleAccounts[m];persistModuleAccounts();activate();
        sel.title=sel.options[sel.selectedIndex]?.text||'默认账号';
        note(sel.value?'模块「'+m+'」将使用账号 '+sel.value+' 测试':'模块「'+m+'」恢复使用默认账号')};
      const accountField=document.createElement('label');accountField.className='parsed-group-account-field';
      const accountCaption=document.createElement('span');accountCaption.textContent='测试账号';
      accountField.append(accountCaption,sel);
      head.append(toggle,check,label,count,accountField);group.append(head);
      if(collapsedNow)continue;
      const body=document.createElement('div');body.className='parsed-group-body';group.append(body);
      for(const c of items){
        const row=document.createElement('div');row.className='parsed-case-row';
        const check=document.createElement('input');check.type='checkbox';check.checked=chosen.has(c.id);check.style.width='auto';check.style.margin='0';check.setAttribute('aria-label','选择用例 '+c.title);
        check.onchange=()=>{if(check.checked)chosen.add(c.id);else chosen.delete(c.id);renderList()};
        const title=button(c.title,async()=>{try{await flush();selectedCase=c.id;renderEditor()}catch(e){fail(e)}});title.className='parsed-case-title';
        const state=document.createElement('small');state.className='parsed-case-state';state.textContent=tag(c);row.append(check,title,state);body.append(row);
      }
    }
    if(!rows.length){const p=document.createElement('p');p.textContent='没有匹配的用例';list.append(p)}
    run.textContent='测试所选用例（'+chosen.size+'）';activate();
  }
  function queueEdit(caseId,field,value){
    pending.set((caseId||'suite')+'\0'+field,{caseId,field,value});saveError=null;note('修改待保存…');
  }
  function schedule(caseId,field,value){
    if(field==='test_data'){
      const saved=suite.cases.find(c=>c.id===caseId)?.test_data||'';
      if(variables({test_data:value}).issues.some(x=>x.includes('凭据'))){
        pending.delete(caseId+'\0'+field);
        saveError=Error('登录凭据请使用本机安全配置，测试数据未保存');
        fail(saveError);return;
      }
      writeDraft(suite.id,caseId,{base:saved,value});
    }
    queueEdit(caseId,field,value);
    clearTimeout(timer);timer=setTimeout(()=>{timer=null;drain().catch(fail)},650);
  }
  name.oninput=()=>schedule(null,'name',name.value);
  async function drain(){
    const updates=[...pending.values()];pending.clear();if(!updates.length)return queue;
    const id=suite.id;
    writing++;
    queue=queue.then(async()=>{
      for(const [index,update] of updates.entries()){
        const body={id,revision:suite.revision};
        const isTestData=update.field==='test_data';
        const previous=isTestData?suite.cases.find(c=>c.id===update.caseId)?.test_data||'':'';
        if(update.caseId){body.case_id=update.caseId;body.changes={[update.field]:update.value}}
        else body.name=update.value;
        try{
          const saved=await request('/update',body,isTestData);suite=saved;activate();
          if(isTestData){
            const draft=readDraft(id,update.caseId);
            if(draft?.value===update.value)writeDraft(id,update.caseId,null);
            else if(draft?.base===previous)writeDraft(id,update.caseId,{...draft,base:update.value});
          }
          if(update.caseId&&['steps','expected','precondition','test_data'].includes(update.field)){
            const area=editor.querySelector('[data-plan-editor]');if(area&&document.activeElement!==area)area.value=JSON.stringify(suite.cases.find(c=>c.id===selectedCase)?.plan||null,null,2);
          }
          renderList();const option=[...groups.options].find(o=>o.value===suite.id);if(option)option.textContent=suite.name+' · '+suite.cases.length+' 条 / '+suite.cases.filter(c=>c.plan&&!c.needs_reanalysis).length+' 条可测试';
          await loadLogs();note('已自动保存 · '+new Date().toLocaleTimeString());
        }catch(e){for(const remaining of updates.slice(index)){const key=(remaining.caseId||'suite')+'\0'+remaining.field;if(!pending.has(key))pending.set(key,remaining)}saveError=e;throw e}
      }
    }).catch(e=>{saveError=e;fail(e)}).finally(()=>{writing--});
    return queue;
  }
  async function flush(){clearTimeout(timer);timer=null;await drain();await queue;if(saveError)throw saveError;}
  function renderEditor(){
    editor.replaceChildren();const c=suite?.cases.find(c=>c.id===selectedCase);if(!c)return;
    const h=document.createElement('h3');h.textContent='编辑：'+c.title;editor.append(h);
    const info=document.createElement('p');info.style.fontSize='12px';info.textContent='每行填写一个变量，例如 昵称=小林 或 广告名称：春季活动。支持 =、＝、:、：。在运行步骤 JSON 中用 ${昵称} 引用，保存后下次运行生效。固定文案不会自动替换。账号密码请使用本机安全配置。';editor.append(info);
    const usage=document.createElement('p');usage.style.fontSize='12px';editor.append(usage);
    function showUsage(row){
      const {required,issues}=variables(row);
      usage.textContent=[required.size?'已引用变量 '+[...required].join('、'):'',...issues].filter(Boolean).join(' · ');
      usage.hidden=!usage.textContent;
      usage.style.color=issues.length?'#b42318':'';
    }
    showUsage(c);
    for(const [field,label,rows] of [['title','标题',1],['precondition','前置条件',3],['test_data','测试数据',3],['steps','业务步骤',5],['expected','预期结果',4]]){
      const l=document.createElement('label');l.textContent=label;const input=rows===1?document.createElement('input'):document.createElement('textarea');
      const draft=field==='test_data'?readDraft(suite.id,c.id):null;
      if(rows>1)input.rows=rows;input.value=draft?.value??(c[field]||'');input.setAttribute('aria-label','编辑用例'+label);
      input.oninput=()=>{if(field==='test_data')showUsage({...suite.cases.find(row=>row.id===c.id),test_data:input.value});schedule(c.id,field,input.value)};input.onblur=()=>flush().catch(fail);editor.append(l,input);
      if(field==='test_data'&&c.plan?.steps?.some(s=>s.value==='门店地址管理'||String(s.value).includes('store-address-'))&&
          c.plan.steps.some(s=>s.action==='web_input'&&
          (s.value==='[data-testid="store-address-search"]'||s.value==='input[type=search]'||s.value==='input[type="search"]')&&s.text&&!s.text.startsWith('${'))){
        const hint=document.createElement('small');
        hint.textContent='门店地址管理用例可单独写一行「测试门店=324」或「测试门店：机器人激活门店02」。运行时替换搜索、断言和点击中的门店名，原 JSON 保留。删除该行即可恢复。';
        editor.append(hint);
      }
      if(draft&&draft.base!==(c[field]||'')&&draft.value!==(c[field]||'')){
        const details=document.createElement('details'),summary=document.createElement('summary'),saved=document.createElement('pre');
        summary.textContent='测试数据有较新的已保存版本，输入框显示本机草稿';saved.textContent=c[field]||'';
        details.append(summary,saved,button('保存本机草稿',()=>{schedule(c.id,field,input.value);flush().catch(fail)}));
        editor.append(details);
      }
    }
    const technical=document.createElement('details'),summary=document.createElement('summary'),plan=document.createElement('textarea');
    summary.textContent='编辑运行步骤（JSON）';plan.rows=14;plan.value=JSON.stringify(c.plan||null,null,2);plan.dataset.planEditor='true';plan.setAttribute('aria-label','编辑运行步骤JSON');
    plan.oninput=()=>{try{const value=JSON.parse(plan.value);showUsage({...suite.cases.find(row=>row.id===c.id),plan:value});schedule(c.id,'plan',value)}catch{pending.delete(c.id+'\0plan');saveError=Error('运行步骤 JSON 尚未完整，暂未保存');note(saveError.message)}};
    plan.onblur=()=>{try{JSON.parse(plan.value);flush().catch(fail)}catch{saveError=Error('运行步骤 JSON 格式不完整，请修正后再测试');fail(saveError)}};
    technical.append(summary,plan);editor.append(technical);
    if(c.partial_reason||c.needs_reanalysis){const p=document.createElement('p');p.textContent=c.partial_reason||'旧版本解析结果，需重新分析或修改运行步骤';p.style.cssText='font-size:12px;color:#9b702c';editor.append(p)}
    const removeCase=button('删除这条用例',()=>deleteCase(c.id).catch(fail));editor.append(removeCase);
  }
  async function deleteCase(id){
    await flush();suite=await request('/delete',{id:suite.id,revision:suite.revision,case_id:id});writeDraft(suite.id,id,null);chosen.delete(id);selectedCase=suite.cases[0]?.id||null;activate();renderList();renderEditor();await loadLogs();note('用例已删除并保存');
  }
  async function deleteGroup(){
    await flush();await request('/delete',{id:suite.id,revision:suite.revision});for(const c of suite.cases)writeDraft(suite.id,c.id,null);suite=null;window.selectedParsedSuite=null;controls.hidden=true;pending.clear();await loadList();
  }
  async function runSelected(){
    await flush();if(!chosen.size)throw Error('请至少选择一条用例');activate();
    if(!$('quickScript').querySelector('option[value=excel]'))$('quickScript').add(new Option('按 Excel 用例运行','excel'));
    $('quickScript').value='excel';$('quickScript').onchange();$('testMode').value='cases';
    note('正在使用已保存的运行步骤创建测试…');await $('run').onclick();await loadLogs();
  }
  async function analyzeSelected(entire=false){
    await flush();if(!entire&&!chosen.size)throw Error('请至少选择一条需要分析的用例');
    if(aiWorking)throw Error('已有 AI 任务，请等待当前任务完成');
    await ensureAIKey();const id=suite.id;aiBusy(true);analyze.disabled=true;analyzeAll.disabled=true;
    try{
      const settings={...aiOptions(),id,revision:suite.revision,excel_observation_mode:true};
      if(!entire)settings.case_ids=[...chosen];
      if($('source').value.trim())settings.source=$('source').value.trim();
      if($('h5Source').value.trim())settings.h5_source=$('h5Source').value.trim();
      const task=await request('/reanalyze',settings);
      for(;;){const r=await fetch('/api/ai/generations/'+encodeURIComponent(task.id));const state=await r.json();if(!r.ok)throw Error(state.error);note(state.label||'AI 正在重新分析…');await loadLogs(id);
        if(state.status==='failed')throw Error(state.error);
        if(state.status==='done'){if(suite?.id===id)await loadSuite(id);await loadList();note('重新分析完成，结果已保存');break}
        await new Promise(resolve=>setTimeout(resolve,1000));
      }
    }finally{aiBusy(false);analyze.disabled=false;analyzeAll.disabled=false}
  }
  const originalConfig=caseConfig;
  caseConfig=function(){
    if(window.selectedParsedSuite){
      if(storeAccountConflict()&&suite.cases.some(c=>chosen.has(c.id)&&moduleOf(c)==='门店管理')){
        throw Error('原门店子模块使用不同账号，请为「门店管理」选择本次使用的账号');
      }
      const config={library_id:window.selectedParsedSuite.id,library_revision:window.selectedParsedSuite.revision,case_ids:window.selectedParsedSuite.case_ids,evidence_policy:'assertions'};
      const mapping=window.selectedParsedSuite.module_accounts||{};
      if(Object.keys(mapping).length)config.module_accounts=mapping;
      return config;
    }
    return originalConfig();
  };
  const originalRun=$('run').onclick;
  $('run').onclick=async function(...args){if(window.selectedParsedSuite){try{await flush()}catch(e){fail(e);return}}return originalRun.apply(this,args)};
  const originalPreview=$('previewCases').onclick;
  $('previewCases').onclick=function(...args){window.selectedParsedSuite=null;return originalPreview.apply(this,args)};
  $('casePath').addEventListener('input',()=>{window.selectedParsedSuite=null});
  const originalGenerate=$('generateExcelAI').onclick;
  $('generateExcelAI').onclick=async function(...args){window.selectedParsedSuite=null;await originalGenerate.apply(this,args);await loadList().catch(fail)};
  window.addEventListener('beforeunload',e=>{if(pending.size||writing||saveError){e.preventDefault();e.returnValue='修改尚未保存'}});
  window.addEventListener('pagehide',()=>{if(pending.size)drain().catch(fail)});
  window.flushParsedCases=flush;
  window.refreshParsedLibrary=async()=>{
    await flush();const id=suite?.id,selected=new Set(chosen);const rows=await request('');readyOptions(rows);
    if(id&&rows.some(r=>r.id===id)){await loadSuite(id);chosen=new Set([...selected].filter(i=>suite.cases.some(c=>c.id===i)));renderList();}
    else {suite=null;window.selectedParsedSuite=null;controls.hidden=true;await loadList();}
  };
  renderAccountList();
  loadList().catch(fail);
})();

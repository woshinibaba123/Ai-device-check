from devicecheck.automation import save_outcomes
from devicecheck.runtime import host_runtime
"""Scoped WebView operations through the app's Appium session."""
import re
import random
import time
import os
import shutil
import subprocess
from pathlib import Path
from devicecheck.automation import automation
from devicecheck.runtime import runtime_metrics
from devicecheck.stores import location_probe
from contextlib import nullcontext

class H5InputMismatch(AssertionError):
    """Input was attempted, but its actual value did not match locally."""
    pass


class H5BackUnavailable(RuntimeError):
    pass


class WebViewContextTimeout(RuntimeError):
    """Appium may still be processing the switch after the client timed out."""

WEB_ACTIONS={'web_tap','web_assert','web_input','web_assert_input','web_back','web_save','web_observe','web_drag','web_address_confirm','web_select_storefront_store'}
STORE_AUDIT_ENTRY='[data-testid="store-audit-open-store"]'


def driver_path(root,device=None):
    path=Path(root)/('.runtime/chromedriver/'+host_runtime.executable('chromedriver'))
    candidates=[path]+sorted((Path(root)/'.runtime/chromedriver').glob('*/'+host_runtime.executable('chromedriver')))
    if not any(p.is_file() for p in candidates):return None
    if device:
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}',device):return None
        adb=shutil.which('adb') or str(host_runtime.sdk_root()/'platform-tools'/host_runtime.executable('adb'))
        try:
            actual=subprocess.run([adb,'-s',device,'shell','dumpsys','webviewupdate'],capture_output=True,text=True,timeout=15,check=True,**host_runtime.background_process_options()).stdout
            match=re.search(r'Current WebView package.*?,\s*(\d+)\.',actual)
            if not match:return None
            for candidate in candidates:
                if not candidate.is_file():continue
                version=subprocess.run([str(candidate),'--version'],capture_output=True,text=True,timeout=5,check=True,**host_runtime.background_process_options()).stdout
                installed=re.search(r'ChromeDriver (\d+)\.',version)
                if installed and match[1]==installed[1]:return str(candidate)
            return None
        except (OSError,subprocess.SubprocessError):return None
    return str(path)


def ensure_driver(root,device,log):
    """Install only the official driver matching this emulator's WebView build."""
    existing=driver_path(root,device)
    if existing:
        log('H5 驱动已匹配当前设备 WebView')
        return existing
    import json,urllib.request,zipfile,io,platform
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}',device):raise ValueError('设备编号无效')
    adb=shutil.which('adb') or str(host_runtime.sdk_root()/'platform-tools'/host_runtime.executable('adb'))
    actual=subprocess.run([adb,'-s',device,'shell','dumpsys','webviewupdate'],capture_output=True,text=True,timeout=15,check=True,**host_runtime.background_process_options()).stdout
    match=re.search(r'Current WebView package.*?,\s*(\d+\.\d+\.\d+)\.',actual)
    if not match:raise RuntimeError('无法识别 WebView 版本，未下载驱动')
    build=match[1];target='win64' if os.name=='nt' else ('mac-arm64' if platform.machine()=='arm64' else 'mac-x64')
    log('正在匹配 H5 驱动：WebView '+build)
    if int(build.split('.')[0])<115:
        # Chrome <=114 uses the legacy official storage, not Chrome for Testing.
        with urllib.request.urlopen('https://chromedriver.storage.googleapis.com/LATEST_RELEASE_'+build,timeout=25) as response:
            version=response.read(128).decode().strip()
        if not re.fullmatch(re.escape(build)+r'\.\d+',version):raise RuntimeError('旧版驱动版本信息无效')
        if target=='win64':archive_name='chromedriver_win32.zip'
        elif target=='mac-arm64':
            # Google renamed the Apple Silicon archive in ChromeDriver 106.
            archive_name='chromedriver_mac64_m1.zip' if int(build.split('.')[0])<106 else 'chromedriver_mac_arm64.zip'
        else:archive_name='chromedriver_mac64.zip'
        url='https://chromedriver.storage.googleapis.com/'+version+'/'+archive_name
        member=host_runtime.executable('chromedriver')
    else:
        with urllib.request.urlopen('https://googlechromelabs.github.io/chrome-for-testing/latest-patch-versions-per-build-with-downloads.json',timeout=25) as response:
            info=json.load(response)['builds'].get(build)
        if not info:raise RuntimeError('官方没有对应 WebView 构建的驱动：'+build)
        url=next((x['url'] for x in info['downloads'].get('chromedriver',[]) if x['platform']==target),'')
        if not url.startswith('https://storage.googleapis.com/chrome-for-testing-public/'):raise RuntimeError('官方驱动下载地址不可用')
        version=info['version'];member='chromedriver-'+target+'/'+host_runtime.executable('chromedriver')
    with urllib.request.urlopen(url,timeout=45) as response:data=response.read(50*1024*1024+1)
    if len(data)>50*1024*1024:raise RuntimeError('驱动包超出大小限制')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:binary=archive.read(member)
    folder=Path(root)/'.runtime/chromedriver'/build;folder.mkdir(parents=True,exist_ok=True)
    temporary=folder/host_runtime.executable('chromedriver.download');temporary.write_bytes(binary);temporary.chmod(0o755)
    try:
        binary_version=subprocess.run([str(temporary),'--version'],capture_output=True,text=True,timeout=10,check=True,**host_runtime.background_process_options()).stdout
        if not binary_version.startswith('ChromeDriver '+version+' '):raise RuntimeError('驱动版本验证失败')
        path=folder/host_runtime.executable('chromedriver');temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)
    log('H5 驱动已就绪：'+version)
    return str(path)


# The known test-environment vConsole launcher can cover fixed business buttons.
# Only its own launcher is hidden; no business overlay or console data is touched.
DEBUG_OVERLAY_SETUP=r'''
let hiddenDebugSwitches=0;
const debugRoot=document.getElementById('__vconsole');
if(debugRoot)for(const e of debugRoot.querySelectorAll('.vc-switch')){
 if(e.style.visibility!=='hidden')hiddenDebugSwitches++;
 e.style.setProperty('visibility','hidden','important');
 e.style.setProperty('pointer-events','none','important');
}
let style=document.getElementById('devicecheck-hide-vconsole');
if(!style && typeof document.createElement==='function'){style=document.createElement('style');style.id='devicecheck-hide-vconsole';
style.textContent='#__vconsole, .vc-switch, .vc-mask {display:none !important;pointer-events:none !important}';
(document.head||document.documentElement).appendChild(style);}
'''


# Shared discovery for snapshots and text actions: include real Vue/DOM handlers,
# but exclude the embedded debug console from test targets.
DOM_DIALOGS = r"""
const visible=e=>!!e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden'&&!e.closest('#__vconsole');
const dialogs=[...document.querySelectorAll('.van-dialog,[role=dialog],.van-popup')].filter(visible);
dialogs.sort((a,b)=>(Number(getComputedStyle(b).zIndex)||0)-(Number(getComputedStyle(a).zIndex)||0));
const activeDialog=dialogs[0];
"""
DOM_TARGETS = DOM_DIALOGS + r"""
const text=e=>(e.innerText||e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.getAttribute('title')||e.getAttribute('alt')||'').trim().replace(/\s+/g,' ');
const vueTargets=new Set(),seenVNodes=new Set();
const visitVNode=v=>{if(!v||seenVNodes.has(v))return;seenVNodes.add(v);if(v.elm&&v.data&&v.data.on&&Object.keys(v.data.on).some(k=>/click/i.test(k)))vueTargets.add(v.elm);for(const c of v.children||[])visitVNode(c);if(v.componentInstance)visitVNode(v.componentInstance._vnode);};
const actionable=e=>vueTargets.has(e)||e.matches('a,button,input,select,textarea,[role=button],label,li,[onclick],[tabindex]')||typeof e.onclick==='function'||!!(e._vei&&Object.keys(e._vei).some(k=>/click/i.test(k)))||!!(e.__vue__&&e.__vue__.$listeners&&e.__vue__.$listeners.click)||getComputedStyle(e).cursor==='pointer';
// CSS and XPath resolve directly. Only text actions and snapshots need Vue listeners.
const targets=()=>{
  const elements=[...document.querySelectorAll('body *')];
  for(const e of elements)if(e.__vue__)visitVNode(e.__vue__._vnode);
  return elements.filter(e=>visible(e)&&actionable(e)&&(!activeDialog||activeDialog.contains(e)));
};
"""


class AddressValidationIncomplete(RuntimeError):
    """Address validation did not reach a confirmed state."""


class StorefrontUnsupported(RuntimeError):
    """The selected store does not support storefront photo changes."""


class DOMTargetMissing(AssertionError):
    """No DOM target exists; no mutation was sent."""


SCROLL_PAGE = """const nodes=[document.scrollingElement,...document.querySelectorAll('body *')].filter(e=>e&&e.getClientRects().length&&!e.closest('#__vconsole')&&e.scrollHeight>e.clientHeight+4&&(e===document.scrollingElement||/auto|scroll/.test(getComputedStyle(e).overflowY)));nodes.sort((a,b)=>b.clientWidth*b.clientHeight-a.clientWidth*a.clientHeight);const e=nodes[0];if(!e)return {scrolled:false};const before=e.scrollTop;e.scrollTop=Math.min(e.scrollHeight-e.clientHeight,before+e.clientHeight*.65);return {scrolled:e.scrollTop!==before,before,after:e.scrollTop};"""

class WebView:
    def __init__(self,explorer,discovery_wait=0,*,reuse_context=False,origin='general'):
        self.e=explorer
        self.discovery_wait=discovery_wait
        self.reuse_context=reuse_context
        self.origin=origin

    @runtime_metrics.timed('webview_context_cached_switch')
    def _switch_cached_context(self,name):
        self.e.call('POST',self.e.base+'/context',{'name':name})

    @runtime_metrics.timed('webview_connect')
    def __enter__(self):
        e=self.e
        active=getattr(e,'_active_webview_context',None)
        if isinstance(active,tuple) and active[0]==e.base:
            runtime_metrics.emit('webview_context',origin=self.origin,outcome='already_active')
            return self
        package=getattr(e,'app_package','') or getattr(e,'app_bundle','')
        cached=getattr(e,'_webview_context_cache',None)
        if self.reuse_context and isinstance(cached,tuple):
            session,name,expires=cached
            if session==e.base and name=='WEBVIEW_'+package and time.monotonic()<expires:
                try:
                    self._switch_cached_context(name)
                except Exception as error:
                    e._webview_context_cache=None
                    if isinstance(error,WebViewContextTimeout):raise
                    runtime_metrics.emit('webview_context',origin=self.origin,outcome='fallback')
                    if e.stopped():raise
                    try:e.call('POST',e.base+'/context',{'name':'NATIVE_APP'})
                    except Exception:raise error
                else:
                    self._mark_connected(name)
                    runtime_metrics.emit('webview_context',origin=self.origin,outcome='hit')
                    return self
            else:
                runtime_metrics.emit('webview_context',origin=self.origin,outcome='expired_or_session_changed')
        else:
            runtime_metrics.emit('webview_context',origin=self.origin,outcome='cold' if self.reuse_context else 'ineligible')
        if self.reuse_context:e._webview_context_cache=None
        deadline=time.monotonic()+self.discovery_wait
        while True:
            contexts=e.call('GET',e.base+'/contexts')
            if not isinstance(contexts,list):raise RuntimeError('WebView上下文列表不可用')
            choices=[c for c in contexts if isinstance(c,str) and package and
                     (c=='WEBVIEW_'+package or c.startswith('WEBVIEW_'+package+':'))]
            if len(choices)==1:break
            if not package or time.monotonic()>=deadline or e.stopped():
                raise RuntimeError('未发现唯一的被测 App WebView，请先打开 H5 页面并启用调试')
            time.sleep(.3)
        for attempt in range(2):
            try:
                e.call('POST',e.base+'/context',{'name':choices[0]})
                break
            except Exception as error:
                if isinstance(error,WebViewContextTimeout):raise
                try:e.call('POST',e.base+'/context',{'name':'NATIVE_APP'})
                except Exception:raise error
                if (attempt or not self.discovery_wait or e.stopped() or
                        'chromedriver crashed during startup' not in str(error).lower()):
                    raise
                e.log('ChromeDriver 启动失败，恢复原生上下文后重新接入一次，业务操作尚未发送')
                time.sleep(.5)
                if e.stopped():raise
        name=choices[0]
        if self.reuse_context and name=='WEBVIEW_'+package:
            # Periodically recheck uniqueness even if the old name still works.
            e._webview_context_cache=(e.base,name,time.monotonic()+30)
        self._mark_connected(name)
        return self

    def _mark_connected(self,name):
        e=self.e
        if isinstance(getattr(e,'capability_record',None),dict):e.capability_record['webview_dom']='context_connected'
        e._active_webview_context=(e.base,name)

    def __exit__(self,*args):
        e=self.e
        if isinstance(args[1],WebViewContextTimeout):
            e._webview_context_cache=None
            e._active_webview_context=None
            return
        if args[0] and self.reuse_context:e._webview_context_cache=None
        if getattr(e,'prefer_webview',False) is True and not args[0]:return
        try:e.call('POST',e.base+'/context',{'name':'NATIVE_APP'})
        except Exception:
            if self.reuse_context:e._webview_context_cache=None
            raise
        finally:e._active_webview_context=None
    def js(self,script,args=None,*,read_only=False):
        try:
            result=self.e.call('POST',self.e.base+'/execute/sync',{'script':script,'args':args or []})
            if isinstance(getattr(self.e,'capability_record',None),dict):self.e.capability_record['webview_dom']='observed'
            return result
        except RuntimeError as error:
            # Rebind a closed browser window only for a read-only discovery call.
            # Mutations are never replayed after an uncertain driver response.
            if not read_only or not re.search(r'no such window|web view not found|target window already closed',str(error),re.I):raise
            e=self.e
            if self.reuse_context:e._webview_context_cache=None
            handles=e.call('GET',e.base+'/window/handles')
            if not isinstance(handles,list) or len(handles)!=1:raise RuntimeError('H5 窗口已失效，未找到唯一的新窗口；未重复填写') from error
            e.call('POST',e.base+'/window',{'handle':handles[0]})
            return e.call('POST',e.base+'/execute/sync',{'script':script,'args':args or []})
    def return_to_address_list(self, stopped, sleep):
        """Close the address picker, then the editor, using their own controls."""
        from devicecheck.cases.excel_execution_policy import DISTANCE_DIALOG
        state_script=DOM_TARGETS+"""
const route=location.hash.split('?')[0];
const editor=document.querySelector('.store-address-edit .location-picker');
const form=editor?.querySelector('.lp-address-form-panel');
const buttons=editor?[...editor.querySelectorAll('.lp-toolbar > button:first-child')].filter(
  e=>visible(e)&&!e.disabled&&e.getAttribute('aria-disabled')!=='true'): [];
const search=[...document.querySelectorAll('input[type=search]')].filter(e=>visible(e)&&!e.disabled&&!e.readOnly);
const previewOpen=[...document.querySelectorAll('.van-image-preview')].some(visible);
const previewClose=[...document.querySelectorAll('.van-image-preview .van-image-preview__close-icon')]
  .filter(e=>visible(e)&&(!activeDialog||activeDialog.contains(e)||e.closest('.van-image-preview')===activeDialog)
    &&e.getAttribute('aria-disabled')!=='true');
return {route, stage:editor?(form&&visible(form)?'form':editor.className):'',
        back:buttons.length===1?buttons[0]:null, dialog:activeDialog?text(activeDialog):'',
        previewClose:previewClose.length===1?previewClose[0]:null,
        editorBackStaysInWebView:window.history.length>1,
        ready:!previewOpen&&search.length===1, keyword:search.length===1?search[0].value:null};
"""
        previous=None
        actions=0
        cleared_search=False
        closed_preview=False
        for _ in range(10):
            if stopped():return False
            state=self.js(state_script,read_only=True)
            route=state.get('route')
            dialog=state.get('dialog')
            if route=='#/storeAddressManage':
                close=state.get('previewClose') or {}
                eid=close.get(automation.ELEMENT) or close.get('ELEMENT')
                if eid:
                    if not closed_preview:
                        self.e.call('POST',self.e.base+'/element/'+eid+'/click',{})
                        closed_preview=True
                    sleep(.3)
                    continue
                if state.get('ready') and not dialog:
                    if not state.get('keyword'):return True
                    if not cleared_search:
                        self.perform({'action':'web_input','by':'css','value':'input[type="search"]','text':''})
                        cleared_search=True
                sleep(.3)
                continue
            if route not in ('#/storeAddressManage/edit','#/storeAddressManage/history'):return False
            boundary=(route,state.get('stage'),dialog)
            if boundary==previous or actions>=3:
                sleep(.3)
                continue
            if dialog:
                if DISTANCE_DIALOG not in dialog:return False
                self.perform({'action':'web_address_confirm','value':'.van-dialog__cancel',
                              'messages':[DISTANCE_DIALOG],'distance_choice':'cancel','required':True})
            elif route=='#/storeAddressManage/edit' and state.get('stage'):
                if state['stage']=='form' and state.get('editorBackStaysInWebView') is False:return False
                button=state.get('back') or {}
                eid=button.get(automation.ELEMENT) or button.get('ELEMENT')
                if not eid:
                    sleep(.3)
                    continue
                # Dismiss editor UI via its own cancel/back handler, never the OS Back key.
                self.e.call('POST',self.e.base+'/element/'+eid+'/click',{})
            else:
                self.perform({'action':'web_back'})
            previous=boundary
            actions+=1
            sleep(.3)
        return False

    @runtime_metrics.timed('webview_page_check')
    def form_page(self):
        """Return a reusable H5 page identity only while the document is interactive."""
        return self.js("""
if(document.readyState==='loading'||!document.body)return null;
const visible=e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
if([...document.querySelectorAll('input[type=password],.van-dialog,[role=dialog],.van-popup')].some(visible))return null;
return location.origin+location.pathname+location.hash.split('?')[0]+'@'+performance.timeOrigin;
""",read_only=True)

    def diagnostic_snapshot(self):
        from pathlib import Path
        install=(Path(__file__).resolve().parents[2]/'web/h5_diagnostics.js').read_text()
        return self.js(install+"""
const s=window.__devicecheckDiagnosticsV1;
return {route:location.origin+location.pathname+location.hash.split('?')[0],
        ready:!!s?.ready,sample:s?.sample?.(),events:s?.events||[]};
""")

    def collect_diagnostics(self):
        monitor=getattr(self.e,'diagnostics_monitor',None)
        if monitor is None or monitor.busy or not monitor.enabled():return
        monitor.busy=True
        try:
            monitor.observe_h5(self.diagnostic_snapshot())
        finally:
            monitor.busy=False

    @runtime_metrics.timed('h5_dom_observe')
    def snapshot(self):
        self.collect_diagnostics()
        return self.js(DEBUG_OVERLAY_SETUP+DOM_TARGETS+'''
if([...document.querySelectorAll('input[type=password]')].some(visible))throw Error('secure form');
const clean=(s,limit=160)=>String(s||'').replace(/\\b\\d{7,}\\b/g,'[hidden]').replace(/[^\\s]+@[^\\s]+/g,'[hidden]').slice(0,limit);
const targetsList=targets();
const visibleText=[];
const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
while(walker.nextNode()){
 const n=walker.currentNode,p=n.parentElement;
 if(p&&!p.closest('script,style,noscript,#__vconsole')&&visible(p)&&String(n.textContent||'').trim())visibleText.push(n.textContent.trim());
}

const cssPath=e=>{const parts=[];while(e&&e.nodeType===1){const tag=e.tagName.toLowerCase();const peers=e.parentElement?[...e.parentElement.children].filter(c=>c.tagName===e.tagName):[e];parts.unshift(tag+':nth-of-type('+(peers.indexOf(e)+1)+')');e=e.parentElement;}return parts.join(' > ');};
const iconLabel=e=>{if(e.matches('.van-nav-bar__left,.van-icon-arrow-left')||e.closest('.van-nav-bar__left')||e.querySelector('.van-icon-arrow-left'))return '';const img=e.matches('img,svg,i')?e:e.querySelector('img,svg,i');if(!img)return '';const r=e.getBoundingClientRect();return '无文字图标 '+(img.getAttribute('alt')||img.getAttribute('title')||((img.getAttribute('src')||'').startsWith('data:')?'内嵌图片':(img.getAttribute('src')||'').split('?')[0].split('/').pop())||String(img.className?.baseVal||img.className||img.tagName))+'，位置'+Math.round(r.left)+','+Math.round(r.top);};
const controls=targetsList.filter(e=>!targetsList.some(c=>c!==e&&e.contains(c)&&text(c)===text(e))).slice(0,100).map(e=>({filled:['INPUT','TEXTAREA'].includes(e.tagName)?!!String(e.value||'').trim():undefined,selected:e.getAttribute('aria-selected')==='true'||e.classList.contains('van-picker-column__item--selected')||e.classList.contains('van-picker-column__item--active'),field:clean((e.closest('.van-field,.van-cell')?.querySelector('.van-field__label,.van-cell__title')?.innerText||'').trim(),80),tag:e.tagName.toLowerCase(),text:clean(e.innerText||e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.getAttribute('title')||e.getAttribute('alt')||iconLabel(e)),selector:cssPath(e.closest('button,[role=button],a')||e),id:e.id||'',type:e.getAttribute('type')||''}));
return {viewport_width:innerWidth,viewport_height:innerHeight,title:clean(document.title),path:location.pathname+location.hash.split('?')[0],visual_regions:[...document.querySelectorAll('canvas')].filter(visible).map(e=>({kind:'canvas',label:clean(e.getAttribute('aria-label')||e.title||'地图或自绘画布')})),dialog_visible:!!activeDialog,text:clean(visibleText.join('\\n'),4000),controls};''',read_only=True)
    @runtime_metrics.timed('h5_operation')
    def perform(self,step,*,allow_storefront_picker=False):
        self.collect_diagnostics()
        action=step['action']
        if action=='web_select_storefront_store':
            target=step.get('target_store')
            deadline=time.monotonic()+15
            finished_rows=None
            while not self.e.stopped() and time.monotonic()<deadline:
                selection=self.js(DOM_DIALOGS+"""
if(location.hash.split('?')[0]!=='#/storeAddressManage'||activeDialog)return {ready:false};
const rows=[...document.querySelectorAll('article[data-store-id]')].filter(visible);
const candidates=rows.flatMap(row=>{
  const empty=row.querySelector('[data-testid="store-address-no-storefront-photo"]');
  const button=row.querySelector('button[data-testid="store-address-change-storefront-photo"]');
  const name=row.querySelector('[data-testid="store-address-store-name"],.store-address-page__store-name');
  const store=name?.textContent.trim();
  if(!row.dataset.storeId||row.dataset.storeId.startsWith('S')||!store||store===arguments[0]||!empty||!visible(empty)||
     !button||button.disabled||!visible(button))return [];
  return [{store_id:row.dataset.storeId,store}];
});
if(candidates.some(row=>!arguments[1]||row.store===arguments[1]))return {ready:true,candidates};
const list=rows[0]?.closest('.van-list,[role="feed"],.store-address-page')||
           document.querySelector('.store-address-page');
if(list&&visible(list)&&rows.every(row=>list.contains(row))){
  const busy=list.getAttribute('aria-busy')==='true'||
    [...list.querySelectorAll('[aria-busy="true"],.van-list__loading,.van-list__error-text,.van-loading,[role="progressbar"]')].some(visible);
  const end=list.querySelector('.van-list__finished-text,[data-testid="store-address-list-end"]');
  const empty=list.querySelector('[data-testid="store-address-empty"]');
  const vm=list.__vue__||list.__vueParentComponent?.proxy;
  const complete=vm?.finished===true&&vm.loading!==true&&vm.error!==true;
  if(!busy&&((end&&visible(end))||complete||(!rows.length&&empty&&visible(empty)))){
    return {ready:true,candidates,finishedRows:rows.map(row=>row.dataset.storeId),complete:true};
  }
}
return {ready:true,candidates};""",
                                  ['',target] if target else [step.get('text','')],read_only=True)
                candidates=selection.get('candidates')
                if target:
                    matches=[row for row in candidates or [] if row['store']==target]
                    if len(matches)>1:
                        raise StorefrontUnsupported('指定门店名称重复，未选择门店')
                    if matches:return {'action':action,**matches[0]}
                    candidates=[]
                if candidates:
                    return {'action':action,**random.choice(candidates)}
                # Confirm the same completed list twice. A stationary scroll
                # alone is insufficient evidence while pagination is pending.
                rows=selection.get('finishedRows')
                if rows is not None and rows==finished_rows and (rows or selection.get('complete')):
                    runtime_metrics.emit('storefront_search',outcome='list_exhausted')
                    break
                finished_rows=rows
                if rows is None and selection.get("ready") and not self.e.stopped():
                    self.js(SCROLL_PAGE)
                time.sleep(.5)
            from devicecheck.cases.case_runner import CaseBlocked
            if self.e.stopped():raise CaseBlocked('用户停止')
            if target:raise CaseBlocked('用例指定门店不支持上传门头照或未找到该门店')
            raise CaseBlocked('未找到可上传门头照的候选门店')
        if action=='web_observe':
            if step.get('address_test_ids'):
                from devicecheck.stores.address_selectors import for_device
                step=for_device(step)
            if getattr(self.e,'excel_observation_mode',False) is not True:raise RuntimeError('页面观察仅用于Excel观察记录模式')
            data=self.js("""const [by,value]=arguments;
const visible=e=>{if(!e||typeof e.getBoundingClientRect!=='function'||e.closest?.('#__vconsole'))return false;const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.display!=='none'&&s.visibility!=='hidden'};
const out={route:location.hash.split('?')[0],messages:[...document.querySelectorAll('[role=alert],.van-toast,.van-field__error-message,.van-empty__description,.el-form-item__error,[class*=empty]')].filter(visible).filter(e=>!e.querySelector('input,textarea')).map(e=>(e.innerText||'').trim().slice(0,160)).filter(Boolean).slice(0,12)};
if(!by)return out;
let nodes=[];
try {
 if(by==='css')nodes=[...document.querySelectorAll(value)];
 else if(by==='xpath'){const result=document.evaluate(value,document,null,XPathResult.ORDERED_NODE_SNAPSHOT_TYPE,null);for(let i=0;i<result.snapshotLength;i++)nodes.push(result.snapshotItem(i));}
 else if(by==='text')nodes=[...document.querySelectorAll('body *')].filter(e=>(e.innerText||'').trim()===value);
 else return {...out,selector_error:'unsupported_locator'};
}catch(_){return {...out,selector_error:'invalid_selector'};}
nodes=[...new Set(nodes)];const shown=nodes.filter(visible);
return {...out,total_dom_count:nodes.length,match_count:shown.length,has_data:shown.length>0,
 texts:shown.slice(0,50).filter(e=>!e.matches?.('input,textarea')&&!e.querySelector('input[type=password]')).map(e=>(e.innerText||e.textContent||'').trim().slice(0,500)),truncated:shown.length>50};""",[step.get('by'),step.get('value','')],read_only=True)
            data=data or {}
            result={'action':action,'status':'unavailable' if data.get('selector_error') else 'observed',
                    'messages':[automation.redact(m,self.e.secrets) for m in data.get('messages',[])],
                    'address_list':data.get('route')=='#/storeAddressManage',
                    'note':automation.redact(step.get('text') or (step.get('value','') if not step.get('by') else ''),self.e.secrets)}
            if step.get('by'):
                result.update(by=step['by'],selector=step.get('value'),measurement='rendered_dom_matches_not_backend_total')
                if data.get('selector_error'):result.update(selector_error=data['selector_error'],match_count=None,has_data=None)
                else:result.update({k:data.get(k) for k in ('total_dom_count','match_count','has_data','truncated')},texts=[automation.redact(t,self.e.secrets) for t in data.get('texts',[])])
            return result
        if action=='web_scroll':
            return self.js(SCROLL_PAGE)
        if action=='web_back':
            result=self.js("""const all=[...document.querySelectorAll('.van-nav-bar__left,i.van-icon-arrow-left,[aria-label="返回"],[aria-label="Back"]')];
const visible=all.filter(e=>{if(e.closest('#__vconsole'))return false;const r=e.getBoundingClientRect(),s=getComputedStyle(e);if(r.width<=0||r.height<=0||s.visibility==='hidden'||s.display==='none'||Number(s.opacity)===0)return false;const x=r.left+r.width/2,y=r.top+r.height/2;if(x<0||y<0||x>=innerWidth||y>=innerHeight)return false;const hit=document.elementFromPoint(x,y);return hit&&(hit===e||e.contains(hit));});
const popups=[...new Set([...document.querySelectorAll('.van-calendar')].map(e=>e.closest('.van-popup')||e))].filter(e=>{const r=e.getBoundingClientRect();return r.width>0&&r.height>0&&getComputedStyle(e).display!=='none';});
if(popups.length){const close=[...new Set(popups.flatMap(p=>[...p.querySelectorAll('.van-popup__close-icon')]))].filter(e=>{const r=e.getBoundingClientRect();const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return r.width>0&&r.height>0&&hit&&(hit===e||e.contains(hit));});if(close.length===1){close[0].click();return 'calendar_close';}return {blocked:true,count:close.length,candidates:[]};}
const headers=visible.filter(e=>e.matches('.van-nav-bar__left'));const candidates=headers.length?headers:visible;
const groups=[];for(const e of candidates){const r=e.getBoundingClientRect();if(!groups.some(g=>g.e.contains(e)||e.contains(g.e)||(Math.abs(g.x-r.left-r.width/2)<4&&Math.abs(g.y-r.top-r.height/2)<4)))groups.push({e,x:r.left+r.width/2,y:r.top+r.height/2});}
if(groups.length!==1)return {blocked:true,count:groups.length,candidates:groups.map(g=>({tag:g.e.tagName,cls:g.e.className,x:Math.round(g.x),y:Math.round(g.y)}))};
groups[0].e.click();return 'header';""")
            if isinstance(result,dict) and result.get('blocked'):
                raise H5BackUnavailable('H5 返回未执行：可交互候选数='+str(result.get('count'))+'，候选='+__import__('json').dumps(result.get('candidates',[]),ensure_ascii=False))
            return {'action':action,'strategy':result}
        if action=='web_address_confirm':
            runtime_metrics.emit('address_validation',stage='confirmation_wait')
            messages=step.get('messages')
            if not isinstance(messages,list) or not messages:raise ValueError('地址确认缺少预期弹窗文案')
            choice=step.get('distance_choice')
            started=time.monotonic()
            deadline=started+20
            monitor=getattr(self.e,'diagnostics_monitor',None)
            api_cursor=step.get('address_validation_api_cursor')
            next_api_sample=started
            while True:
                if monitor is not None and api_cursor is not None and time.monotonic()>=next_api_sample:
                    self.collect_diagnostics()
                    api_events=monitor.result['api_events']
                    for event in api_events[api_cursor:]:
                        if event.get('method')=='GET' and event.get('url','').split('?')[0].endswith('/map/span/rule'):
                            runtime_metrics.emit('address_validation',stage='distance_rule_response',
                                                 failed=bool(event.get('failed')))
                    api_cursor=len(api_events)
                    next_api_sample=time.monotonic()+1

                state=self.js(DOM_TARGETS+"""
const cancel=arguments[0]==='cancel';
const dialog=arguments[1]&&!activeDialog?.closest('[data-testid="store-address-distance-dialog"]')?null:activeDialog;
const buttons=dialog?[...dialog.querySelectorAll(cancel?'.van-dialog__cancel':'.van-dialog__confirm')].filter(
  e=>visible(e)&&!e.disabled&&e.getAttribute('aria-disabled')!=='true'&&(cancel?['取消']:['确认','确认更新']).includes(text(e))):[];
return {route:location.hash.split('?')[0],dialog:activeDialog?text(activeDialog):'',
        confirm:buttons.length===1?buttons[0]:null,
        form:[...document.querySelectorAll('.store-address-edit__address-choice')].some(visible),
        picker:[...document.querySelectorAll('.lp-map-area,.lp-manual')].some(visible),
        rejected:[...document.querySelectorAll('.van-toast,.lp-manual [role=alert],.lp-manual .van-field__error-message')]
          .some(e=>visible(e)&&/地址(?:校验|验证|解析)失败|无法校验地址/.test(text(e)))};
""",[choice,True] if step.get('address_test_ids') else [choice],read_only=True)
                if state.get('route')!='#/storeAddressManage/edit':raise RuntimeError('不在地址编辑页，未点击确认')
                if state.get('rejected'):
                    runtime_metrics.emit('address_validation',stage='rejected')
                    raise AddressValidationIncomplete('页面明确提示地址校验失败，未重复确认')
                if state.get('dialog'):
                    runtime_metrics.emit('address_validation',stage='dialog_seen')
                    if not any(message in state['dialog'] for message in messages):raise AssertionError('出现非预期地址确认弹窗，未点击')
                    if step.get('required') or choice:
                        button=state.get('confirm') or {}
                        eid=button.get(automation.ELEMENT) or button.get('ELEMENT')
                        label='取消' if choice=='cancel' else '确认'
                        if not eid:raise RuntimeError('远距离弹窗已出现，但未找到唯一可点击的'+label+'按钮')
                        if self.e.stopped():raise RuntimeError('用户停止，未点击'+label)
                        self.e.call('POST',self.e.base+'/element/'+eid+'/click',{})
                        proof={'matched':True}
                    else:
                        proof=self.perform({'action':'web_tap','by':'css','value':'.van-dialog__confirm'})
                    runtime_metrics.emit('address_validation',stage='dialog_handled',duration_ms=round((time.monotonic()-started)*1000))
                    self.e.log('已处理地址确认弹窗：'+('取消' if choice=='cancel' else '确认'))
                    return {'action':action,'dialog':state['dialog'],'confirmed_once':choice!='cancel',
                            'cancelled_once':choice=='cancel','click':proof}
                if (state.get('form') and not step.get('required')
                        and (not choice or not state.get('picker') and time.monotonic()-started>=1)):
                    runtime_metrics.emit('address_validation',stage='editor_returned',duration_ms=round((time.monotonic()-started)*1000))
                    return {'action':action,'dialog_present':False,'confirmed_once':False}
                if self.e.stopped():raise RuntimeError('用户停止，未点击地址确认')
                if time.monotonic()>=deadline:
                    runtime_metrics.emit('address_validation',stage='timeout',picker_open=bool(state.get('picker')))
                    if step.get('required'):raise AssertionError('未出现预期的远距离确认弹窗')
                    raise AddressValidationIncomplete('地址校验未完成，未重复确认')
                time.sleep(.3)
        if action=='web_tap' and step.get('value')=='确认使用该地址':
            deadline=time.monotonic()+12
            while True:
                selection=self.js("""
const picker=document.querySelector('.location-picker')?.__vue__;
if(!picker)return {ready:false,reason:'picker_missing'};
const selected=picker.selected;
return {ready:picker.mapStatus==='ready'&&selected?.resolution==='resolved'&&!!selected.position,
        map_status:picker.mapStatus,resolution:selected?.resolution};
""",read_only=True)
                if selection.get('ready'):
                    runtime_metrics.emit('address_validation',stage='selection_ready')
                    break
                if self.e.stopped():raise RuntimeError('用户停止，未确认地图选点')
                if time.monotonic()>=deadline:
                    runtime_metrics.emit('address_validation',stage='selection_not_ready',
                                         map_status=selection.get('map_status'),
                                         resolution=selection.get('resolution'))
                    raise AddressValidationIncomplete('地图落点尚未解析为有效地址，未点击确认使用该地址')
                time.sleep(.3)
        if step.get('address_test_ids'):
            from devicecheck.stores.address_selectors import for_device
            step=for_device(step)
        if action=='web_input' and step.get('restore_storefront_search'):
            deadline=time.monotonic()+10
            while not self.e.stopped() and time.monotonic()<deadline:
                ready=self.js(DOM_TARGETS+"""
if(location.hash.split('?')[0]!=='#/storeAddressManage'||activeDialog)return false;
const fields=[...document.querySelectorAll(arguments[0])].filter(visible);
if(fields.length!==1||!fields[0].matches('input[type="search"]'))return false;
fields[0].scrollIntoView({block:'center',inline:'nearest'});
return true;
""",[step['value']])
                if ready is True:break
                time.sleep(.25)
            else:
                from devicecheck.cases.case_runner import CaseBlocked
                if self.e.stopped():raise CaseBlocked('用户停止')
                raise CaseBlocked('门头照保存后未恢复门店列表搜索框，无法重新查询确认')
        target_script=DEBUG_OVERLAY_SETUP+DOM_TARGETS+'''const [by,value,clickable,writingInput,draggingMap,addressFormTap,firstMatch,searchStore,mapSelection,storeAuditEntry]=arguments;
if(addressFormTap&&(location.hash.split('?')[0]!=='#/storeAddressManage/edit'||activeDialog))return {count:0};
if(storeAuditEntry&&(location.hash.split('?')[0].replace(/[/]+$/,'')!=='#/staffAccountManage'||activeDialog))return {count:0};
const picker=draggingMap?document.querySelector('.location-picker')?.__vue__:null;
if(picker&&typeof picker.mapStatus==='string'&&picker.mapStatus!=='ready')return {count:0};
let found=[];
if(by==='css')found=[...document.querySelectorAll(value)];
else if(by==='xpath'){const r=document.evaluate(value,document,null,XPathResult.ORDERED_NODE_SNAPSHOT_TYPE,null);for(let i=0;i<r.snapshotLength;i++)found.push(r.snapshotItem(i));}
else found=(clickable?targets():[...document.querySelectorAll('body *')]).filter(e=>text(e)===value.trim().replace(/\\s+/g,' '));
if(searchStore)found=found.filter(e=>e.closest('.store-address-page__card')&&text(e)===searchStore);
const selectorMatches=found.length;
if(mapSelection)found=found.filter(e=>!e.disabled&&e.getAttribute('aria-disabled')!=='true'&&getComputedStyle(e).pointerEvents!=='none');
found=found.filter(e=>visible(e)&&(!writingInput||!activeDialog||activeDialog.contains(e)));found=found.filter(e=>!found.some(c=>c!==e&&e.contains(c)));
if(storeAuditEntry)found=found.filter(e=>!e.disabled&&e.getAttribute('aria-disabled')!=='true'
  &&e.closest('[data-testid="staff-account-store-row"]')?.dataset.storeId?.trim()).slice(0,1);
if(!found.length||found.length!==1&&!firstMatch)return {count:found.length,selectorMatches};
const e=found[0], route=location.hash.split('?')[0];
const storefrontEntry=route==='#/storeAddressManage'&&e.matches('button[type="button"][data-testid="store-address-change-storefront-photo"]')&&
  !!e.closest('article[data-testid="store-address-row"]')&&!activeDialog;
const storefrontUnsupported=storefrontEntry&&(
  e.closest('article').dataset.storeId?.startsWith('S')||
  e.classList.contains('store-address-page__edit-unavailable'));
const storefrontPicker=route==='#/storeAddressManage'&&
  e.matches('button[data-testid="store-address-select-storefront-file"],button[data-testid="store-address-take-storefront-photo"]')&&
  !!e.closest('.store-address-page__photo-preview');
return {count:found.length,element:e,debug_switch_hidden:hiddenDebugSwitches>0,secure:e.type==='password',label:text(e),
  storefront_entry:storefrontEntry,storefront_unsupported:!!storefrontUnsupported,storefront_picker:storefrontPicker,
  address_validation:route==='#/storeAddressManage/edit'&&e.matches('.lp-manual button[type=submit].lp-primary')&&text(e)==='提交并校验',
  editable:['INPUT','TEXTAREA'].includes(e.tagName),maxlength:e.maxLength,value:['INPUT','TEXTAREA'].includes(e.tagName)?e.value:null};'''
        address_form_tap=action=='web_tap' and step.get('require_address_editor') is True
        observing=getattr(self.e,'excel_observation_mode',False) is True
        search_lookup=step.get('search_assertion') if action=='web_assert' else None
        target_args=[step.get('by','text'),step['value'],action in ('web_tap','web_input','web_save'),
                     action=='web_input',action=='web_drag',address_form_tap,observing]
        if search_lookup and step.get('by')=='css':
            target_args.append(' '.join(search_lookup[0].split()))
        if action=='web_tap' and step.get('map_keyword'):
            target_args.extend([None,True])
        if action=='web_tap' and step.get('by')=='css' and step['value']==STORE_AUDIT_ENTRY:
            target_args[7:]=[None,False,True]
        ids=list(dict.fromkeys(re.findall(r'data-testid\s*=\s*["\']([a-zA-Z0-9_-]+)["\']',step['value'])))
        measure=bool(ids and action in ('web_tap','web_input','web_drag','web_save'))
        started=time.monotonic() if measure else None
        info=self.js(target_script,target_args,read_only=True)
        if info.get('count')==0 and search_lookup and action=='web_assert':
            store,first_event=search_lookup
            monitor=getattr(self.e,'diagnostics_monitor',None)
            deadline=time.monotonic()+4
            while not self.e.stopped() and time.monotonic()<deadline:
                if monitor is not None:
                    from devicecheck.stores.address_case_execution import store_query_was_empty
                    self.collect_diagnostics()
                    if store_query_was_empty(monitor.result['api_events'][first_event:],store):
                        runtime_metrics.emit('store_search_assertion',outcome='empty')
                        break
                time.sleep(.3)
                info=self.js(target_script,target_args,read_only=True)
                if info.get('count'):
                    runtime_metrics.emit('store_search_assertion',outcome='matched')
                    break
            else:
                runtime_metrics.emit('store_search_assertion',outcome='stopped' if self.e.stopped() else 'timeout')
        # Terminal search evidence can end read-only discovery before the generic timeout.
        if info.get('count')==0 and (action in ('web_tap','web_input','web_save','web_drag') or not search_lookup and not observing and action in ('web_assert','web_assert_input')):
            deadline=time.monotonic()+15
            next_api_sample=0
            map_settled=False
            monitor=getattr(self.e,'diagnostics_monitor',None)
            store_lookup=step.get('store_lookup')
            map_keyword=step.get('map_keyword')
            while info.get('count')==0 and not self.e.stopped() and time.monotonic()<deadline:
                if store_lookup and monitor is not None and time.monotonic()>=next_api_sample:
                    from devicecheck.stores.address_case_execution import store_query_was_empty
                    store,first_event=store_lookup
                    self.collect_diagnostics()
                    if store_query_was_empty(monitor.result['api_events'][first_event:],store):
                        raise DOMTargetMissing('门店查询已返回空列表：'+store)
                    next_api_sample=time.monotonic()+1
                if map_keyword:
                    done=self.js("""
const picker=document.querySelector('.location-picker')?.__vue__;
return !!picker && picker.keyword?.trim()===arguments[0] && picker.resultKind==='search' &&
       ['ready','empty','failed'].includes(picker.searchStatus);
""",[map_keyword.strip()],read_only=True) is True
                    if done and map_settled:
                        runtime_metrics.emit('map_search',outcome='terminal_without_target')
                        break
                    map_settled=done
                time.sleep(.3)
                info=self.js(target_script,target_args,read_only=True)
        if info.get('secure'):raise RuntimeError('H5 密码字段由专用登录流程处理')
        if observing and action in ('web_assert','web_assert_input'):
            return {'action':action,'selector':step['value'],'present':bool(info.get('count')),'match_count':info.get('count',0),'actual_text':info.get('label',''),'actual_value':info.get('value'),'expected_text':step.get('text'),'selection_policy':'first_match'}
        if info.get('count')==0:
            if action=='web_tap' and ('lp-results' in step['value'] or 'location-picker-result' in step['value']):
                candidates=self.js(DOM_TARGETS+"""
const items=[...document.querySelectorAll('.lp-results li')].filter(visible);
return {count:items.length,labels:items.slice(0,5).map(e=>text(e).slice(0,128))};
""",read_only=True) or {}
                count=candidates.get('count')
                if count==0:
                    runtime_metrics.emit('map_search',outcome='no_visible_candidates',candidate_count=0)
                    raise DOMTargetMissing('地图搜索未返回可见候选，未执行选点')
                labels='；'.join(automation.redact(label,self.e.secrets) for label in candidates.get('labels',[]))
                if count:
                    outcome='matched_unavailable' if info.get('selectorMatches') else 'candidate_mismatch'
                    runtime_metrics.emit('map_search',outcome=outcome,candidate_count=count)
                    detail='匹配候选不可点击' if info.get('selectorMatches') else '可见候选未匹配预期选点'
                    raise DOMTargetMissing(f'地图搜索返回 {count} 条，但未找到匹配的可点击选点（{detail}）。候选：{labels}')
            raise DOMTargetMissing('H5 DOM 未找到目标：'+step['value'])
        if info.get('count')!=1 and not observing:raise AssertionError('H5 控件未唯一匹配：'+step['value']+'（'+str(info.get('count',0))+' 个）')
        if action=='web_tap' and info.get('storefront_unsupported'):
            raise StorefrontUnsupported('用例指定门店不支持上传门头照，未打开上传弹窗')
        located=time.monotonic() if measure else None
        timing={}
        def mark_triggered():
            if measure:timing['id_action_timing']=runtime_metrics.id_action(ids,action,started,located)
        if info.get('secure'):raise RuntimeError('H5 密码字段由专用登录流程处理')
        element=info['element'];eid=element.get(automation.ELEMENT) or element.get('ELEMENT')
        if action in ('web_tap','web_input'):
            label=(info.get('label','')+' '+step['value']).casefold()
            from devicecheck.ai import ai_operator
            authorized_save = action == 'web_tap' and ai_operator.save_allowed(self.e, info.get('label', '')) and (step.get('by')=='css' or ai_operator.save_allowed(self.e, step['value']))
            authorized_preview = action=='web_tap' and ai_operator.password_preview_entry(self.e,info.get('label',''))
            # Geocoding the manual address prepares a selection; it does not save the store.
            address_validation = action=='web_tap' and info.get('address_validation') is True
            storefront_preparation=(action=='web_tap' and info.get('count')==1 and
                                    (info.get('storefront_entry') is True or
                                     allow_storefront_picker and info.get('storefront_picker') is True))
            if not (authorized_save or authorized_preview or address_validation or storefront_preparation) and any(word.casefold() in label for word in (automation.DEFAULT_SKIP+',save,保存,儲存,确认提交,confirm submission').split(',') if word):
                raise RuntimeError('该 H5 操作需专用提交或设备控制流程，未执行')
        if action=='web_drag':
            # Touch coordinates belong to the WebView CSS viewport, not the native screen.
            dx,dy=step.get('dx',0),step.get('dy',0)
            if any(type(v) not in (int,float) or not __import__('math').isfinite(v) or abs(v)>.4 for v in (dx,dy)) or (dx==0 and dy==0):
                raise ValueError('地图拖动偏移需为 -0.4～0.4 的比例且不能同时为0')
            rect=self.js("const r=arguments[0].getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,vw:innerWidth,vh:innerHeight};",[element],read_only=True)
            x=round(rect['x']+rect['width']*.5);y=round(rect['y']+rect['height']*.5)
            end_x=round(x+rect['width']*dx);end_y=round(y+rect['height']*dy)
            if rect['width']<40 or rect['height']<40 or not all(0<=a<rect[b] for a,b in ((x,'vw'),(end_x,'vw'),(y,'vh'),(end_y,'vh'))):
                raise RuntimeError('地图拖动区域不可见，未发送手势')
            pick=[{'type':'pause','duration':500},{'type':'pointerDown','button':0},{'type':'pointerUp','button':0}] if step.get('pick_end') is True else []
            self.e.call('POST',self.e.base+'/actions',{'actions':[{'type':'pointer','id':'map-finger','parameters':{'pointerType':'touch'},'actions':[
                {'type':'pointerMove','duration':0,'x':x,'y':y,'origin':'viewport'},
                {'type':'pointerDown','button':0},{'type':'pause','duration':600},
                {'type':'pointerMove','duration':900,'x':end_x,'y':end_y,'origin':'viewport'},
                {'type':'pointerUp','button':0}]+pick}]})
            mark_triggered()
            return {'action':action,'selector':step['value'],'start':[x,y],'end':[end_x,end_y],'sent_once':True,'picked_end':bool(pick),**timing}
        if action=='web_save':
            from devicecheck.webview import web_save
            saved=save_outcomes.nonblocking(web_save.perform)(self,step,eid,on_click=mark_triggered)
            return {**saved,**timing}
        if action=='web_tap':
            probe=location_probe.observe(self,element,timing) if step.get('_observe_location') else nullcontext()
            with probe:
                try:
                    self.e.call('POST',self.e.base+'/element/'+eid+'/click',{})
                except RuntimeError as error:
                    if 'element not interactable' not in str(error).lower():
                        raise
                    # The driver explicitly rejected interaction; no click was sent.
                    # Bring this exact, previously resolved element into view once.
                    self.js("arguments[0].scrollIntoView({block:'center',inline:'nearest'});",[element])
                    self.e.call('POST',self.e.base+'/element/'+eid+'/click',{})
            mark_triggered()
        elif action=='web_assert' and step.get('text') and step['text'] not in info.get('label',''):
            raise AssertionError('H5 页面未出现预期文字：'+step['text'])
        elif action=='web_input':
            if not info.get('editable'):raise RuntimeError('目标不是 H5 输入框')
            if info.get('value') == step['text']:
                return {'action':action,'selector':step['value'],'matched':True,'input_unchanged':True}
            if info.get('value')!='':
                self.e.call('POST',self.e.base+'/element/'+eid+'/clear',{})
                # Notify controlled H5 inputs of the empty value before typing.
                self.js('''const e=arguments[0];const proto=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;
    const setter=Object.getOwnPropertyDescriptor(proto,'value').set;
    setter.call(e,'');e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));''',[element])
            if step['text']:
                self.e.call('POST',self.e.base+'/element/'+eid+'/value',{'text':step['text']})
            mark_triggered()
        elif action=='web_assert_input':
            if info.get('value')!=step['text']:
                limit=info.get('maxlength')
                expected=step['text'].encode('utf-16-le',errors='surrogatepass')
                if (step.get('allow_maxlength_truncation') is True and type(limit) is int and limit>0
                        and len(expected)>limit*2
                        and info.get('value')==expected[:limit*2].decode('utf-16-le',errors='surrogatepass')):
                    return {'action':action,'matched':True,'input_truncated':True,'maxlength':limit}
                raise H5InputMismatch('H5 输入内容与预期不一致')
        return {'action':action,'selector':step['value'],'matched':True,**timing}

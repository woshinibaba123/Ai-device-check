#!/usr/bin/env python3
from devicecheck.cases.case_progress import CaseProgress
from devicecheck.runtime import host_runtime
from devicecheck.devices import uia_health
import socket
from copy import deepcopy
import json, os, re, shutil, subprocess, sys, threading, time, uuid, urllib.request, urllib.error, urllib.parse
from devicecheck.runtime import cancellation
from devicecheck.runtime import runtime_health
from devicecheck.devices import session_startup, windows_uia
import importlib
from devicecheck.automation import popup_handler
from devicecheck.automation import source_navigation
from devicecheck.runtime import build_config
from devicecheck.auth import login_probe
from devicecheck.auth import login_flow
from devicecheck.devices import ios_models
from devicecheck.devices import ios_real_device
from devicecheck.runtime import matrix
from devicecheck.automation import automation
from devicecheck.language import language_tests
from devicecheck.cases import excel_ai
from devicecheck.cases import parsed_cases
from devicecheck.cloud import cloud_library
from devicecheck.cloud import cloud_memory
from devicecheck.language import language_pipeline
from devicecheck.cases import case_workbook
from devicecheck.cases import case_runner
from devicecheck.cases import flow_planner
from devicecheck.automation import form_runner
from devicecheck.webview import http_probe
from devicecheck.ai import codebuddy_bridge
from devicecheck.webview import hybrid_webview
from devicecheck.cases import manual_steps
from devicecheck.cloud import module_scripts
from devicecheck.cases import preset_flows
from devicecheck.ai import ai_operator
from devicecheck.runtime import setup_defaults
from devicecheck.ai import action_knowledge
from devicecheck.reports import page_diagnostics
from devicecheck.webview import web_diagnostics_source
from devicecheck.reports import diagnostic_privacy
from devicecheck.cases import semantic_steps
from devicecheck.language import language_workflow
from devicecheck.auth import login_credential_store
from devicecheck.runtime import runtime_inventory
from devicecheck.automation import execution_profile
from devicecheck.devices import app_adapter
from devicecheck.reports import backend_diagnostics
from devicecheck.reports import run_events
import hashlib
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = host_runtime.root()
JOBS = {}
LOCK = threading.Lock()
CONTEXT = threading.local()
BATCH_RUNNING = threading.Event()


def library_busy():
    with codebuddy_bridge.GEN_LOCK:
        generating=any(t.get('status')=='running' for t in codebuddy_bridge.GENERATIONS.values())
    return BATCH_RUNNING.is_set() or any(j['status'] in ('running','queued') for j in list(JOBS.values())) or codebuddy_bridge.BUSY.locked() or generating or language_pipeline.active()


class PipelineAPI:
    def __init__(self,port):self.url='http://127.0.0.1:'+str(port)
    def call(self,path,body=None):
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req=urllib.request.Request(self.url+path,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json'})
        try:
            with opener.open(req,timeout=180) as response:return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code==409:raise language_pipeline.QueueBusy() from None
            raise ValueError(json.load(error).get('error','语言任务提交失败')) from None
    def post(self,path,body):return self.call(path,body)
    def get(self,path):return self.call(path)


def pipeline_source_signature(project):
    project = Path(project)
    digest = hashlib.sha256(b'devicecheck-android-build-v2')
    files = set((project/'lib').rglob('*.dart'))
    for folder in ('assets', 'android/app/src', 'android/gradle', 'android/buildSrc/src'):
        files.update(path for path in (project/folder).rglob('*') if path.is_file())
    files.update(project/name for name in ('pubspec.yaml', 'pubspec.lock'))
    for folder in ('android', 'android/app', 'android/buildSrc'):
        for pattern in ('*.gradle', '*.gradle.kts', '*.properties', '*.pro'):
            files.update((project/folder).glob(pattern))
    for file in sorted(files):
        if not file.is_file():
            continue
        name = file.relative_to(project).as_posix().encode()
        digest.update(len(name).to_bytes(4, 'big'))
        digest.update(name)
        with file.open('rb') as stream:
            digest.update(os.fstat(stream.fileno()).st_size.to_bytes(8, 'big'))
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
    return digest.hexdigest()


def cache_pipeline_build(cfg,artifact,probe_name):
    identifier=cfg.get('pipeline_id') or hashlib.md5((str(cfg.get('source',''))+'|'+str(cfg.get('entrypoint',''))).encode()).hexdigest()
    if cfg.get('platform')!='Android' or not re.fullmatch(r'[a-f0-9]{32}',identifier):return str(artifact)
    folder=ROOT/'.runtime/pipeline-builds'/identifier;folder.mkdir(parents=True,exist_ok=True)
    target=folder/'app-debug.apk';shutil.copyfile(artifact,target)
    metadata={k:cfg.get(k) for k in ('source','entrypoint','source_plan','route_tracking','http_manifest','web_manifest','diagnostic_schema','flow_index')}
    metadata['source_fingerprint']=cfg.get('_pipeline_source_fingerprint');metadata['login_probe']=probe_name
    if metadata.get('flow_index'):metadata['flow_index']=dict(metadata['flow_index'],project=cfg['source'])
    (folder/'metadata.json').write_text(json.dumps(metadata,ensure_ascii=False))
    return str(target)


def apply_pipeline_build(cfg):
    if cfg.get('rebuild_app'):return False
    identifier=cfg.get('pipeline_id') or hashlib.md5((str(cfg.get('source',''))+'|'+str(cfg.get('entrypoint',''))).encode()).hexdigest()
    if not re.fullmatch(r'[a-f0-9]{32}',identifier) or not cfg.get('source') or language_workflow.applies(cfg.get('case_book',{})):return False
    if cfg.get('platform')=='iOS' or any(t.get('ios_model') or t.get('platform')=='iOS' for t in cfg.get('targets',[])):return False
    folder=ROOT/'.runtime/pipeline-builds'/identifier;file=folder/'metadata.json';artifact=folder/'app-debug.apk'
    if not file.is_file() or not artifact.is_file():return False
    try:metadata=json.loads(file.read_text())
    except (OSError,ValueError):return False
    if not isinstance(metadata,dict):return False
    if metadata.get('diagnostic_schema')!='diagnostics_v2':return False
    if metadata.get('source')!=cfg['source'] or metadata.get('entrypoint')!=cfg.get('entrypoint'):return False
    if metadata.get('source_fingerprint')!=pipeline_source_signature(cfg['source']):return False
    required={field for c in case_runner.selected_cases(cfg.get('case_book',{}),cfg.get('cases',{})) if c.get('plan_text') for s in json.loads(c['plan_text']).get('steps',[]) if s['action'] in ('save','dispatch') for field in s['api'].get('equals',{})}
    dispatch=any(s['action']=='dispatch' for c in case_runner.selected_cases(cfg.get('case_book',{}),cfg.get('cases',{})) if c.get('plan_text') for s in json.loads(c['plan_text']).get('steps',[]))
    if dispatch and (metadata.get('http_manifest') or {}).get('request_shape_version')!='call_task_fields_v1':return False
    if required-set((metadata.get('http_manifest') or {}).get('response_fields',[])):return False
    cfg.update(business_source=cfg['source'],execution_mode='source',source='',app=str(artifact),login_probe=metadata.get('login_probe'),source_plan=metadata.get('source_plan'),route_tracking=metadata.get('route_tracking'),http_manifest=metadata.get('http_manifest'),web_manifest=metadata.get('web_manifest'),flow_index=metadata.get('flow_index'),pipeline_build_reused=True)
    return True
# 任务日志只保留主要事件；逐次点击等过程噪音在日志出口统一过滤。
NOISE_LOG_PATTERN = re.compile(r'^(点击方式|隐私确认原生点击坐标|等待中页面|先让账号框失焦|收起键盘|当前登录页|准备输入密码框|已到达登录页|点击登录按钮|勾选登录协议|关闭引导弹层)')

def local_emulator_proxy():
    """Reuse the Mac's local HTTP proxy for tool-owned emulator TCP traffic."""
    from urllib.parse import urlsplit
    proxies=urllib.request.getproxies()
    for key in ('https','http'):
        value=proxies.get(key,'')
        try:
            parsed=urlsplit(value)
            if parsed.scheme=='http' and parsed.hostname in ('127.0.0.1','localhost') and parsed.port and not parsed.username and not parsed.password:
                return value
        except ValueError:continue
    return ''

def command(args, *, timeout=25):
    try:
        p = getattr(CONTEXT, 'control', cancellation.Control()).run(args, capture_output=True, text=True, timeout=timeout)
        return {'ok': p.returncode == 0, 'output': (p.stdout + p.stderr).strip()}
    except cancellation.Cancelled: raise
    except Exception as e:
        return {'ok': False, 'output': str(e)}

def android_tools():
    sdk = host_runtime.sdk_root()
    return (shutil.which('adb') or str(sdk / ('platform-tools/'+host_runtime.executable('adb'))), shutil.which('emulator') or str(sdk / ('emulator/'+host_runtime.executable('emulator'))))

def devices():
    adb, emulator = android_tools()
    android = command([adb, 'devices', '-l'])
    ios = command(['xcrun', 'simctl', 'list', 'devices', '--json'])
    hdc = shutil.which('hdc')
    found = []
    if android['ok']:
        for line in android['output'].splitlines()[1:]:
            fields = line.split()
            if len(fields) > 1 and fields[1] == 'device':
                found.append({'platform': 'Android', 'id': fields[0], 'name': line})
    avds = command([emulator, '-list-avds'])
    running_avds = set()
    for d in found:
        if d['id'].startswith('emulator-'):
            name = command([adb, '-s', d['id'], 'emu', 'avd', 'name'])
            if name['ok']: running_avds.add(name['output'].splitlines()[0])
    if avds['ok']:
        for name in avds['output'].splitlines():
            if name.strip() and name.strip() not in running_avds:
                found.append({'platform': 'Android', 'id': 'avd:' + name.strip(), 'name': name.strip() + ' · 未启动（测试时自动启动）'})
    android['output'] = ('已连接设备：\n' + android['output'] + '\n本机模拟器：\n' + avds['output'])
    if not avds['ok']: android['output'] += '\n请安装 Android Studio 并创建模拟器。'
    elif not avds['output'].strip(): android['output'] += '\n尚未创建 Android 模拟器，请在 Android Studio 的 Device Manager 创建。'
    if ios['ok']:
        try:
            for runtime, entries in json.loads(ios['output'])['devices'].items():
                for d in entries:
                    if d.get('isAvailable'):
                        found.append({'platform': 'iOS', 'id': d['udid'], 'device_type':d.get('deviceTypeIdentifier',''), 'name': d['name'] + ' · ' + runtime.split('.')[-1] + ' · ' + d['state']})
        except (ValueError, KeyError): pass
    harmony = command([hdc, 'list', 'targets']) if hdc else {'ok': False, 'output': '未找到 hdc；请安装 DevEco Studio 并配置 PATH。鸿蒙自动操作尚未接入。'}
    types_result=command(['xcrun','simctl','list','devicetypes','--json'])
    try: types=json.loads(types_result['output']).get('devicetypes',[]) if types_result['ok'] else []
    except (ValueError,TypeError): types=[]
    references=ios_models.references(types,found)
    found.extend(ios_real_device.discover(command))
    return {'reference_profiles':references, 'devices': found, 'diagnostics': {'Android': android, 'iOS': ios, 'HarmonyOS': harmony}, 'adb': adb}

WEBVIEW_SWITCH_TIMEOUT = 20


def raw_request(method, path, data=None, timeout=None):
    switching_context = method == 'POST' and re.fullmatch(r'/session/[^/]+/context', path)
    if timeout is None:
        timeout = WEBVIEW_SWITCH_TIMEOUT if switching_context else 300 if method == 'POST' and path == '/session' else 90
    req = urllib.request.Request(host_runtime.appium_url() + path, data=json.dumps(data).encode() if data is not None else None, headers={'Content-Type': 'application/json'}, method=method)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r: value = json.load(r).get('value')
    except urllib.error.HTTPError as e:
        raise RuntimeError(e.read().decode()[:3000]) from e
    except (TimeoutError, socket.timeout, urllib.error.URLError) as e:
        if isinstance(e,urllib.error.URLError) and not isinstance(e.reason,(TimeoutError,socket.timeout)):
            raise
        if switching_context:
            raise hybrid_webview.WebViewContextTimeout(
                f'Appium 切换 WebView/原生上下文超时（{timeout} 秒），已停止使用本次会话。'
            ) from e
        endpoint=re.sub(r'/session/[^/]+','/session/[session]',path.split('?')[0])
        endpoint=re.sub(r'/element/[^/]+','/element/[element]',endpoint)
        raise RuntimeError('Appium 请求超时：'+method+' '+endpoint+'；未自动重试操作') from e
    if isinstance(value, dict) and value.get('error'): raise RuntimeError(value.get('message', str(value)))
    return value

def request(method, path, data=None):
    trace=getattr(CONTEXT,'backend_trace',None)
    if trace:return trace.call(method,path,lambda:_request_impl(method,path,data))
    return _request_impl(method,path,data)

def _request_impl(method, path, data=None):
    if getattr(CONTEXT,'context_timeout',None) is not None:
        raise CONTEXT.context_timeout
    control = getattr(CONTEXT, 'control', cancellation.Control())
    monitor=getattr(CONTEXT,'monitor',None)
    if monitor:monitor.before(method,path,data)
    def late_session(value):
        if method == 'POST' and path == '/session' and isinstance(value, dict) and value.get('sessionId'):
            try: raw_request('DELETE', '/session/'+value['sessionId'], timeout=10)
            except Exception: pass
    try:
        value=control.call(lambda: raw_request(method, path, data), late_session)
    except hybrid_webview.WebViewContextTimeout as error:
        CONTEXT.context_timeout=error
        raise
    if monitor:
        try:monitor.after(method,path,data,value)
        except cancellation.Cancelled:raise
        except hybrid_webview.WebViewContextTimeout:raise
        except page_diagnostics.ContextRestoreError:raise
        except Exception:monitor.log('本次监控采样失败，原操作结果保留')
    return value


def compact_tree_settings(enabled):
    if type(enabled) is not bool:raise ValueError('压缩页面树选项必须为布尔值')
    return {'ignoreUnimportantViews':True,'snapshotMaxDepth':50,'waitForIdleTimeout':0,'waitForSelectorTimeout':0,'enableTopmostWindowFromActivePackage':True} if enabled else {}


def capture_android_png(adb, device, runner):
    data=runner([adb,'-s',device,'exec-out','screencap','-p']).stdout
    if not isinstance(data,bytes) or not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise RuntimeError('ADB未返回有效PNG截图')
    return data


def resolve_module_accounts(login,module_accounts):
    """校验「模块→账号」映射，并从钥匙串解析每个账号的密码。

    返回 {账号: 登录配置} 覆盖表；无需切换账号时返回 None。密码只存在于
    任务内存配置中，不写入报告或日志。"""
    if not module_accounts:return None
    if not isinstance(module_accounts,dict) or not module_accounts or len(module_accounts)>30 or any(
        not isinstance(k,str) or not k.strip() or len(k)>200 or not isinstance(v,str) or not v.strip() or len(v)>1024
        for k,v in module_accounts.items()):raise ValueError('模块账号配置无效')
    if not isinstance(login,dict) or not login.get('enabled'):raise ValueError('按模块指定账号前，请先启用自动登录并填写默认测试账号')
    accounts={}
    for module,account in module_accounts.items():
        if account in accounts:continue
        per=dict(login);per['account']=account
        stored=login.get('password') if account==login.get('account') else None
        stored=stored or login_credential_store.read(account)
        if not stored:raise ValueError('模块「'+module.strip()[:80]+'」的账号尚未保存密码，请先在「测试账号」里保存')
        per['password']=stored
        accounts[account]=per
    return accounts or None


def run_job(jid, cfg):
    cfg.setdefault('test_mode','manual')
    if cfg.get('live_updates'):
        importlib.reload(popup_handler);importlib.reload(login_flow);importlib.reload(automation)
    import base64
    job = JOBS[jid]
    CONTEXT.monitor=None
    CONTEXT.context_timeout=None
    monitor=None
    job['screenshot_policy']=cfg.get('screenshot_policy','anomalies_only')
    control = cancellation.Control(lambda: job.get('stop_requested', False) or job.get('watchdog_timeout', False))
    CONTEXT.control = control
    folder = ROOT / 'reports' / jid
    folder.mkdir(parents=True)
    checkpoints = CaseProgress(folder, job, LOCK)
    watchdog_done = threading.Event()
    if cfg.get('test_mode')=='cases':
        import hashlib
        job['case_source']={'path':cfg['case_book']['path'],'sha256':hashlib.sha256(cfg['case_book']['content']).hexdigest(),'sheet':cfg.get('cases',{}).get('sheet',''),'priority':cfg.get('cases',{}).get('priority','')}
    sid = None
    job_clock = time.monotonic()
    session_request = request
    def execution_stopped():
        return bool(job.get("stop_requested") or job.get("uia_failure"))
    login_cfg = cfg.get('login', {})
    secrets = [cfg['module_parameters'][s['parameter']] for s in cfg.get('module_script',{}).get('steps',[]) if s['action']=='input'] + [login_cfg.get('account',''), login_cfg.get('password','')]+form_runner.values(cfg.get('explore',{}).get('form',{}))
    secrets.extend(value for spec in cfg.get('account_logins',{}).values()
                   for value in (spec.get('account'),spec.get('password')) if value)
    capture_allowed = not login_cfg.get('enabled',False)
    staged_project = None
    probe_name = cfg.get('login_probe')
    owned_avd = None
    owned_process = None
    device = cfg.get("device", "")
    noise_pattern = NOISE_LOG_PATTERN
    last_progress=[time.monotonic()]
    def log(message):
        last_progress[0]=time.monotonic()
        text = str(message) if str(message).startswith('接口调用原文：') else automation.redact(message,secrets)
        # 只保留主要日志：阶段、页面跳转、断言、弹窗与异常；过滤逐次点击等过程噪音。
        if noise_pattern.match(text.strip()):return
        with LOCK: job['logs'].append(text)
    explorer=None
    captured_pages = set()
    route_reader = None
    def shot(index, source=None, *, login_evidence=False):
        if not capture_allowed or (getattr(explorer,'auth_case_active',False) and not login_evidence):return False
        source = source or session_request('GET', f'/session/{sid}/source')
        nodes = automation.parse_ui(source)
        route = route_reader.read() if route_reader else ''
        login_route=bool(re.match(r'^/(?:login|staffLogin)(?:/|$)',route or ''))
        if login_evidence:
            package=getattr(explorer,'app_package','')
            if package and not any(n['package']==package for n in nodes):return False
            if not (login_route or any(n['secure'] for n in nodes) or login_flow.is_login_page(nodes,package)):
                return False
        else:
            if login_route or any(n['secure'] for n in nodes):return False
            if monitor and monitor.sensitive:return False
            if job['screenshot_policy']!='all' and monitor and not monitor.should_capture(index):return False
        selected = tuple(n['label'] for n in nodes if n.get('selected'))
        page_key = (route, selected, automation.signature(nodes),index if cfg.get('test_mode')=='cases' else '')
        if page_key in captured_pages:return False
        if platform=='Android' and cfg.get('compact_ui_tree'):
            data=capture_android_png(android_tools()[0],device,lambda args:control.call(lambda:subprocess.run(args,capture_output=True,timeout=15,check=True,**host_runtime.background_process_options())))
        else:data = base64.b64decode(session_request('GET', f'/session/{sid}/screenshot'))
        if login_evidence:
            from devicecheck.reports.screenshot_privacy import mask
            try:
                current=automation.parse_ui(session_request('GET',f'/session/{sid}/source'))
                if automation.signature(current)!=automation.signature(nodes):return False
                rect=session_request('GET',f'/session/{sid}/window/rect')
                if not isinstance(rect,dict) or not rect.get('width') or not rect.get('height'):
                    return False
                data=mask(data,nodes,explorer.secrets,rect,require_inputs=True)
            except (ValueError,OSError):
                log('登录页截图未保存：无法确认输入框遮挡范围。')
                return False
        stem = (f'{index:03d}' if isinstance(index,int) else str(index))
        try:
            # 压缩报告截图：整页截图缩到 1080 宽、JPEG 保存，明显缩小报告体积。
            from PIL import Image
            import io as _io
            image=Image.open(_io.BytesIO(data))
            if image.width>1080:
                image=image.resize((1080,max(1,round(image.height*1080/image.width))))
            name=stem+'.jpg'
            image.convert('RGB').save(folder/name,format='JPEG',quality=72,optimize=True)
        except Exception:
            name=stem+'.png'
            (folder/name).write_bytes(data)
        captured_pages.add(page_key)
        with LOCK:
            url='/reports/' + jid + '/' + name
            job['screenshots'].append(url)
            job.setdefault('screenshot_records',[]).append({'url':url,'route':route,'page':str(index),
                'abnormal':bool(monitor and (monitor.current_issues or monitor.should_capture(index))) or bool(re.search(r'failure|failed|error|blocked|^999$',str(index),re.I)),
                'issues':list(monitor.current_issues) if monitor else []})
        if monitor and (monitor.current_issues or monitor.should_capture(index)):monitor.note_capture('/reports/'+jid+'/'+name)
        return True
    try:
        control.check()
        # Inspect an existing Android device before preparing any source build.
        if cfg.get('execution_mode')=='source' and not cfg.get('rebuild_app') and cfg.get('platform','Android')=='Android' and device and not device.startswith('avd:'):
            package=cfg.get('bundle','').strip()
            source_root=cfg.get('business_source') or cfg.get('source','')
            if not package and source_root:
                for name in ('build.gradle','build.gradle.kts'):
                    file=Path(source_root)/'android/app'/name
                    if file.is_file():
                        matches=re.findall(r'applicationId\s*(?:=\s*)?["\']([A-Za-z0-9_.]+)["\']',file.read_text())
                        if len(set(matches))==1:package=matches[0]
            if package:
                adb,_=android_tools()
                installed=command([adb,'-s',device,'shell','pm','path',package])
                if installed['ok'] and 'package:' in installed['output']:
                    cfg=dict(cfg,execution_mode='installed',bundle=package,source='',app='')
                    cfg['login']=dict(cfg.get('login',{}),enabled=False) if not cfg.get('module_accounts') else cfg['login']
                    for field in execution_profile.OBSERVERS:cfg.pop(field,None)
                    cfg.pop('pipeline_build_reused',None)
                    cfg.pop('reuse_test_build',None)
                    capture_allowed=True
                    app=''
                    log('设备已安装目标应用，跳过编译与安装，沿用当前登录状态直接运行。')
        cfg=execution_profile.normalize(cfg,runtime=True)
        real_ios = cfg.get('platform') == 'iOS' and ios_real_device.is_udid(device)
        real_ios_caps = ios_real_device.capabilities(cfg) if real_ios else {}
        login_cfg=cfg.get('login',{})
        proof=execution_profile.login_policy(login_cfg,cfg['execution_mode'])
        probe_name=cfg.get('login_probe')
        job['execution_profile']={'mode':cfg['execution_mode'],'preserves_installed_data':cfg['execution_mode']=='installed','login_verification':proof}
        job['capabilities']={'native_tree':'not_checked','webview_dom':'not_checked','network_observer':'unavailable','route_observer':'unavailable'}
        recorder=run_events.Recorder(folder,job)
        from devicecheck.runtime import runtime_metrics
        metrics_token=runtime_metrics.recorder.set(recorder)
        recorder.emit('run_started',mode=cfg['execution_mode'],login_verification=proof)
        adapter=app_adapter.load(cfg.get('adapter_id'))
        if adapter:job['adapter']={k:adapter.get(k) for k in ('id','version','status')}
        log('运行方式：'+{'installed':'已安装应用（保留版本和数据）','package':'指定安装包','source':'源码测试构建'}[cfg['execution_mode']])
        if cfg.get('pipeline_build_reused'):
            log('复用本轮已验证源码版本的测试包，跳过重复编译。')
            job['build_entrypoint']=cfg.get('entrypoint')
        if cfg.get('test_mode')=='cases':
            if not cfg.get('flow_index') and cfg.get('source','').strip():cfg['flow_index']=flow_planner.source_index(cfg['source'])
            document=flow_planner.build({'cases':case_runner.selected_cases(cfg['case_book'],cfg.get('cases',{}))},cfg.get('flow_index'))
            (folder/'case-flows.json').write_text(json.dumps(document,ensure_ascii=False,indent=2))
            (folder/'case-flows.md').write_text(flow_planner.markdown(document))
            job['case_flows']='/reports/'+jid+'/case-flows.json'
            if cfg['case_book'].get('ai'):
                (folder/'ai-plan.json').write_bytes(cfg['case_book']['content'])
                job['ai_plan']='/reports/'+jid+'/ai-plan.json'
            elif cfg['case_book'].get('excel_ai_document'):
                (folder/'excel-ai-plan.json').write_text(json.dumps(cfg['case_book']['excel_ai_document'],ensure_ascii=False,indent=2))
                job['ai_plan']='/reports/'+jid+'/excel-ai-plan.json'
        if cfg.get('ios_reference'):
            job['ios_reference']=cfg['ios_reference']
            log(cfg['ios_reference']['coverage'])
        platform = cfg['platform']
        device = cfg.get('device', '')
        profile = None
        if cfg.get('profile'):
            profile = matrix.resolve_profile(cfg['profile'])
            job['profile'] = profile
            log(profile['coverage'])
            owned_avd = matrix.prepare(profile, folder, log, runner=control.run)
            device = 'avd:' + owned_avd[0]
        if platform=='iOS' and os.name=='nt':raise ValueError('Windows 桌面端仅支持 Android；iOS 自动化需要 Mac 和 Xcode。')
        if platform not in ('Android', 'iOS'): raise ValueError('当前版本只执行 Android / iOS；鸿蒙仅提供环境诊断。')
        steps = cfg.get('steps', [])
        if not isinstance(steps, list) or len(steps) > 200: raise ValueError('步骤必须是数组，最多 200 步。')
        app = cfg.get('app', '').strip()
        project_text = cfg.get('source', '').strip()
        if project_text:
            project = Path(project_text).expanduser().resolve()
            if cfg.get('pipeline_id'):cfg['_pipeline_source_fingerprint']=pipeline_source_signature(project)
            target_entry=build_config.entrypoint(project,cfg.get('entrypoint','lib/main.dart'))
            job['build_entrypoint']=target_entry
            if not (project / 'pubspec.yaml').is_file(): raise ValueError('源码目录内未找到 pubspec.yaml，请选择 Flutter 项目根目录。')
            flutter = shutil.which(host_runtime.batch_name('flutter'))
            for candidate in (project / '.fvm/flutter_sdk/bin/flutter', Path.home() / 'fvm/default/bin/flutter'):
                if candidate.is_file():
                    flutter = str(candidate)
                    break
            if not flutter: raise ValueError('未找到 Flutter SDK，请先安装 Flutter 并配置 PATH。')
            if cfg.get('test_mode') in ('explore','cases','ai_live','manual'):
                cfg['source_plan']=source_navigation.analyze(project)
                job['source_navigation']=cfg['source_plan']
                log('源码分析：识别 '+str(len(cfg['source_plan']['routes']))+' 个路由，'+str(len(cfg['source_plan']['entries']))+' 个跳转入口候选。')
            if (login_cfg.get('enabled') and login_cfg.get('flow')=='keenon_china') or cfg.get('test_mode') in ('explore','cases','ai_live','manual'):
                if proof=='observer':login_probe.validate(project)
                staged_project=ROOT/'.runtime'/('login-source-'+jid)
                staged_project.parent.mkdir(parents=True,exist_ok=True)
                log('创建独立源码副本，添加登录结果或页面路由观察器。')
                host_runtime.copy_source(project,staged_project,control.run)
                project=staged_project
                if proof=='observer':probe_name=login_probe.instrument(project)
                if cfg.get('test_mode') in ('explore','cases','ai_live','manual'):
                    try:
                        source_navigation.instrument(project)
                        cfg['route_tracking']=True
                    except ValueError:
                        if cfg.get('test_mode')=='cases':raise
                        log('当前源码不支持路由插桩，将使用自动化观察耗时')
                if cfg.get('test_mode')=='cases' and (cfg.get('pipeline_id') or language_workflow.applies(cfg['case_book'])):language_workflow.instrument(project)
                cfg['flow_index']=flow_planner.source_index(project)
                fields=[]
                if cfg.get('test_mode')=='cases':
                    plans=case_runner.preview(cfg['case_book'],cfg.get('cases',{}),cfg.get('flow_index'))['cases']
                    fields=sorted({key for case in plans if case['plan'] for step in case['plan']['steps'] if step['action'] in ('save','dispatch') for key in step['api'].get('equals',{})})
                try:
                    cfg['http_manifest']=http_probe.instrument(project,cfg['flow_index'],fields,monitor=True)
                    log('已添加原生接口耗时与错误观察器；错误参数仅保留白名单字段，凭据和 Header 不记录')
                except (OSError,ValueError):log('当前源码不支持 Dio 接口插桩，报告将标记原生接口观察不可用')
                try:
                    cfg['web_manifest']=web_diagnostics_source.instrument(project)
                    log('已添加 WebView 创建、H5 可见内容和 XHR/fetch 观察器')
                except (OSError,ValueError):log('当前源码不支持 WebView 插桩，H5 将尝试运行时观察并注明范围')
                cfg['diagnostic_schema']='diagnostics_v2'
            args = ([flutter, 'build', 'apk'] if platform == 'Android' else [flutter, 'build', 'ios', '--simulator']) + ['-t',target_entry,'--debug']
            log('正在编译 Flutter 源码，启动入口：'+target_entry+'（debug 测试包）…')
            with (folder / 'build.log').open('w') as build_log:
                try:
                    result = control.run(args, cwd=str(project), stdout=build_log, stderr=subprocess.STDOUT, timeout=1800)
                except subprocess.TimeoutExpired: raise RuntimeError('编译超过 30 分钟，已停止。请查看 build.log。')
            if result.returncode:
                tail = (folder / 'build.log').read_text(errors='replace')[-5000:]
                raise RuntimeError('Flutter 编译失败：\n' + tail)
            if platform == 'Android':
                artifact = project / 'build/app/outputs/flutter-apk/app-debug.apk'
            else:
                outputs = list((project / 'build/ios/iphonesimulator').glob('*.app'))
                if len(outputs) != 1: raise RuntimeError('未找到唯一的 iOS 模拟器 .app，请改用安装包路径。')
                artifact = outputs[0]
            if not artifact.exists(): raise RuntimeError('未找到编译产物，请查看 build.log。')
            app = str(artifact)
            log('编译完成：' + app)
            if platform == 'Android':
                app=cache_pipeline_build(cfg,artifact,probe_name)
                if app!=str(artifact):log('已缓存本轮测试包；后续语言在源码及接口断言一致时直接复用。')
        if platform == 'Android' and device.startswith('avd:'):
            adb, emulator = android_tools()
            avd = device[4:]
            available = command([emulator, '-list-avds'])
            if not available['ok'] or avd not in available['output'].splitlines(): raise ValueError('Android 模拟器不存在，请刷新设备。')
            log('正在启动 Android 模拟器：' + avd)
            control.check()
            proxy=local_emulator_proxy() if owned_avd else ''
            if proxy:log('Android 模拟器沿用 Mac 本机 HTTP 代理，转发网络连接。')
            gpu_mode=cfg.get('emulator_gpu','host' if sys.platform=='darwin' else 'swiftshader')
            if gpu_mode not in ('swiftshader','host'):raise ValueError('不支持的模拟器 GPU 模式')
            if owned_avd:log('Android 模拟器渲染模式：'+gpu_mode)
            with (folder / 'emulator.log').open('w') as emulator_log:
                process = subprocess.Popen([emulator, '-avd', avd, '-no-snapshot'] + (['-gpu',gpu_mode,'-feature','-Vulkan'] if owned_avd else []) + (['-http-proxy',proxy] if proxy else []), stdout=emulator_log, stderr=subprocess.STDOUT, start_new_session=True)
                owned_process = process
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                control.check()
                listing = command([adb, 'devices'])
                for line in listing['output'].splitlines()[1:]:
                    fields = line.split()
                    if len(fields) != 2 or fields[1] != 'device' or not fields[0].startswith('emulator-'): continue
                    name = command([adb, '-s', fields[0], 'emu', 'avd', 'name'])
                    boot = command([adb, '-s', fields[0], 'shell', 'getprop', 'sys.boot_completed'])
                    if name['ok'] and name['output'].splitlines()[0] == avd and boot['output'].strip() == '1':
                        device = fields[0]
                        break
                if not device.startswith('avd:'): break
                control.sleep(2)
            if device.startswith('avd:'): raise RuntimeError('Android 模拟器启动超时，请查看 emulator.log 或在 Android Studio 手动启动。')
            log('Android 模拟器已就绪。')
        if app and not (Path(app).is_file() or (platform == 'iOS' and Path(app).is_dir() and Path(app).suffix == '.app')): raise ValueError('App 路径不存在。请提供本机绝对路径。')
        caps = {'platformName': platform, 'appium:automationName': 'UiAutomator2' if platform == 'Android' else 'XCUITest', 'appium:udid': device, 'appium:noReset': True, 'appium:newCommandTimeout': 1200}
        if platform == 'Android':
            # Some devices deny ADB writes to hidden API policy settings.
            caps['appium:ignoreHiddenApiPolicyError']=True
            try:driver=hybrid_webview.ensure_driver(ROOT,device,log)
            except Exception as error:
                driver=None;log('H5 驱动未就绪，将限制为原生控件识别：'+automation.redact(error,secrets)[:300])
            job['h5_driver_ready']=bool(driver)
            if driver:
                caps['appium:chromedriverExecutable']=driver
                # AndroidDriver checks the window on re-entry and restarts a
                # detached session. Keep it warm across case DOM checkpoints.
                caps['appium:recreateChromeDriverSessions']=cfg.get('test_mode')!='cases'
            # Flutter 页面有光标闪烁等持续动画，UiAutomator2 默认等待 UI 空闲会拖死页面树抓取。
            # 真机上一律限制快照深度并跳过不重要节点：实测可把偶发 47~90 秒的页面树抓取压回秒级。
            android_settings={'waitForIdleTimeout':0,'waitForSelectorTimeout':0,'actionAcknowledgmentTimeout':3000}
            if not device.startswith('emulator-'):
                android_settings.update({'ignoreUnimportantViews':True,'snapshotMaxDepth':50})
                caps['appium:disableSuppressAccessibilityService']=True
            caps.update({'appium:adbExecTimeout':60000,'appium:uiautomator2ServerLaunchTimeout':120000,'appium:uiautomator2ServerReadTimeout':30000,'appium:appWaitForLaunch':True,'appium:enforceAppInstall':bool(cfg.get('rebuild_app')) or cfg['execution_mode']=='package','appium:fullReset':False,'appium:settings':android_settings})
            if cfg.get('pipeline_id'):caps['appium:settings']['enableMultiWindows']=True
        if cfg.get('test_mode')=='cases' and language_workflow.applies(cfg.get('case_book',{})):
            caps['appium:appWaitForLaunch']=False
            caps['appium:autoGrantPermissions']=True
            caps['appium:newCommandTimeout']=0
            caps['appium:hideKeyboard']=True
            caps['appium:settings']['enableMultiWindows']=True
        if cfg.get('cases',{}).get('start_from_current'):caps['appium:autoLaunch']=False
        if cfg.get('language'):
            caps['appium:language']='en'
            caps['appium:locale']='US' if platform=='Android' else 'en_US'
        if app: caps['appium:app'] = app
        if cfg.get('bundle'): caps['appium:appPackage' if platform == 'Android' else 'appium:bundleId'] = cfg['bundle']
        if not app and not cfg.get('bundle'): raise ValueError('请填写安装包路径或已安装 App 的包名。')
        if real_ios:
            caps.update(real_ios_caps)
            job['ios_real_device'] = True
            log('正在连接 iOS 真机并启动 WebDriverAgent…')
        elif platform == 'iOS':
            caps.update({'appium:isHeadless':True,'appium:wdaLaunchTimeout':180000})
            log('正在启动 iOS 模拟器…')
            command(['xcrun', 'simctl', 'boot', device])
        if profile:
            adb, _ = android_tools()
            actual = {}
            for key, args in {'android':['getprop','ro.build.version.release'], 'api':['getprop','ro.build.version.sdk'], 'size':['wm','size'], 'density':['wm','density'], 'model':['getprop','ro.product.model']}.items():
                value = command([adb,'-s',device,'shell'] + args)
                if not value['ok']: raise RuntimeError('读取实际设备参数失败：'+value['output'])
                actual[key] = value['output']
            job['actual_environment'] = actual
            if actual['api'].strip().split('.')[0] != profile['image']['api'].split('.')[0]: raise RuntimeError('实际系统 API 与所选镜像不一致，停止测试。')
            sizes = re.findall(r'(\d+)x(\d+)',actual['size'])
            densities = re.findall(r'(\d+)',actual['density'])
            if not sizes or tuple(map(int,sizes[-1])) != (profile['width'],profile['height']): raise RuntimeError('实际屏幕分辨率与目标配置不一致，停止测试。')
            if not densities or int(densities[-1]) != profile['density']: raise RuntimeError('实际逻辑 DPI 与目标配置不一致，停止测试。')
            log('已核对实际 Android API 主版本、分辨率和逻辑 DPI。')
        if platform == 'Android' and app and cfg['execution_mode']=='source':
            # Flutter debug 包 versionCode 恒定，Appium 可能跳过安装导致探针不匹配；
            # 用 aapt2 解析包名后强制卸载旧包，确保安装的是本次构建。
            sdk = host_runtime.sdk_root()
            aapts = sorted(sdk.glob('build-tools/*/'+host_runtime.executable('aapt2')))
            if aapts:
                info = command([str(aapts[-1]),'dump','badging',app])
                m = re.search(r"package: name='([^']+)'", info['output']) if info['ok'] else None
                if m:
                    adb,_ = android_tools()
                    package=m.group(1)
                    installed=command([adb,'-s',device,'shell','pm','path',package])
                    if cfg.get('rebuild_app'):
                        removed=command([adb,'-s',device,'uninstall',package])
                        if not removed['ok'] and installed['ok'] and 'package:' in installed['output']:raise RuntimeError('卸载旧包失败：'+removed['output'])
                        log('已请求重新编译并安装，将安装本次构建的测试包。')
                    elif installed['ok'] and 'package:' in installed['output']:
                        caps.pop('appium:app',None)
                        caps['appium:appPackage']=package
                        log('模拟器已安装该应用，直接启动，跳过安装。')
        if cfg.get('live_updates'):runtime_health.restart(ROOT,log)
        if platform == 'Android' and device.startswith('emulator-'):
            adb, _ = android_tools()
            stylus = command([adb, '-s', device, 'shell', 'settings', 'put', 'secure', 'stylus_handwriting_enabled', '0'])
            if stylus['ok']: log('已关闭模拟器触控笔手写输入，避免 "Try out your stylus" 引导弹窗打断测试。')
        if platform == 'Android':
            # 上次会话异常退出后，设备端 UiAutomator2 服务可能残留并卡死（D 状态），
            # 导致新会话所有命令代理超时。会话创建前强制清理一次，Appium 会重新拉起。
            adb, _ = android_tools()
            command([adb, '-s', device, 'shell', 'am', 'force-stop', 'io.appium.uiautomator2.server'])
            command([adb, '-s', device, 'shell', 'am', 'force-stop', 'io.appium.uiautomator2.server.test'])
        if platform=='Android' and cfg.get('compact_ui_tree'):
            caps['appium:disableSuppressAccessibilityService']=True
            caps['appium:uiautomator2ServerReadTimeout']=30000
        if platform=='Android' and cfg.get('ai_live'):
            # Live workflows can recover through ADB screenshots; do not spend
            # thirty seconds waiting for an unresponsive UIA2 proxy command.
            caps['appium:uiautomator2ServerReadTimeout']=15000
            log('AI 自动化驱动响应上限：15 秒；读取失败后使用视觉恢复，操作不自动重放。')
        log('连接本机 Appium，创建测试会话…')
        try:
            def start(options):
                return session_startup.create(options, request, command, android_tools()[0] if platform=='Android' else None, log)
            windows_android = windows_uia.enabled(sys.platform, platform)
            def device_command(args):
                probe = args[:2] in (['shell','ps'], ['shell','appops'])
                return command([adb, '-s', device] + args, timeout=2 if probe else 8)
            def prepare_android_launch(package):
                def shell(args):
                    return command([adb, '-s', device, 'shell'] + args)
                if session_startup.dismiss_orphan_picker(package, shell, log):
                    session_startup.launch_after_picker(package, shell)
            if (platform == 'Android' and caps.get('appium:appPackage')
                    and caps.get('appium:autoLaunch', True)):
                prepare_android_launch(caps['appium:appPackage'])
            if windows_android:
                windows_uia.log_environment(ROOT, log)
                if not cfg.get('ai_live') and not device.startswith('emulator-'):
                    caps['appium:uiautomator2ServerReadTimeout'] = 10000
                    log('Windows 真机 UiAutomator2 代理响应上限为 10 秒。')
                def start_windows(options):
                    return windows_uia.create_session(start, options, device_command, log)
                session = start_windows(caps)
            else:
                session = start(caps)
        except RuntimeError as error:
            if platform == 'Android' and 'Cannot start the ' in str(error) and 'never started' in str(error):
                raise RuntimeError('启动失败，未等到被测 App 的主页面。请检查手机前台是否停留在系统选择器或其他应用。') from error
            if not real_ios:
                raise
            raise RuntimeError('iOS 真机会话启动失败。请确认手机已解锁、信任此 Mac、开启开发者模式，'
                               '并检查 Xcode 的 WDA 签名与被测 App Bundle ID。驱动返回：'+str(error)) from error
        sid = session['sessionId']
        if windows_android and not device.startswith('emulator-'):
            job['mock_location_permission'] = windows_uia.check_location(device_command, log)
        tree_settings=compact_tree_settings(cfg.get('compact_ui_tree',False))
        if platform=='Android' and tree_settings:
            session_request('POST',f'/session/{sid}/appium/settings',{'settings':tree_settings})
            job['ui_tree_mode']='compact'
            log('真机压缩页面树已启用，限制快照深度并关闭空闲等待。')
        if platform=='Android':
            try:
                actual_settings=session_request('GET',f'/session/{sid}/appium/settings')
                if not isinstance(actual_settings,dict):raise RuntimeError('驱动设置响应不是对象')
                job['uiautomator2_settings']={k:actual_settings.get(k) for k in ('waitForIdleTimeout','waitForSelectorTimeout','actionAcknowledgmentTimeout','snapshotMaxDepth','ignoreUnimportantViews','enableMultiWindows','enableTopmostWindowFromActivePackage')}
                log('已读取设备端实际 UiAutomator2 设置：'+json.dumps(job['uiautomator2_settings'],ensure_ascii=False))
            except (RuntimeError,TimeoutError) as error:
                log('设备端驱动设置读取失败：'+type(error).__name__)
        if app: job['artifact'] = app
        job['build_entrypoint']=cfg.get('entrypoint',job.get('build_entrypoint','lib/main.dart'))
        if probe_name:job['login_probe']=probe_name
        def capture_state(name, source):
            nodes=automation.parse_ui(source)
            if any(n['secure'] for n in nodes) or popup_handler.debug_panel_open(nodes):return
            saved=shot(name, source)
            if saved and not any(n['editable'] for n in nodes):
                (folder / (str(name)+'.xml')).write_text(automation.scrub_xml(source,explorer.secrets),encoding='utf-8')
        capabilities=session.get('capabilities',{})
        key='appPackage' if platform=='Android' else 'bundleId'
        bundle=capabilities.get(key) or capabilities.get('appium:'+key) or cfg.get('bundle')
        if cfg.get('source_plan'):job['source_navigation']=cfg['source_plan']
        if bundle and not real_ios:
            route_reader=source_navigation.RouteReader(platform,device,bundle,command,android_tools()[0])
        def tracked_call(method,path,data=None):
            last_progress[0]=time.monotonic()
            endpoint=re.sub(r'/session/[^/]+','/session/[session]',path.split('?')[0])
            endpoint=re.sub(r'/element/[^/]+','/element/[element]',endpoint)
            request_id=os.urandom(4).hex()
            started=time.monotonic()
            log(f'Appium 请求开始 id={request_id} {method} {endpoint}')
            try:
                if (platform == 'Android' and method == 'POST' and path.endswith('/appium/device/activate_app')
                        and bundle and (data or {}).get('appId') == bundle):
                    prepare_android_launch(bundle)
                value=recorder.call(run_events.operation(method,path),lambda:session_request(method,path,data))
            except Exception as error:
                if isinstance(error,hybrid_webview.WebViewContextTimeout):
                    explorer.webview_context_failure=str(error)
                log(f'Appium 请求失败 id={request_id} {method} {endpoint} 耗时={time.monotonic()-started:.2f}s 异常={type(error).__name__}')
                raise
            log(f'Appium 请求完成 id={request_id} 耗时={time.monotonic()-started:.2f}s')
            if path.endswith('/source') and isinstance(value,str) and value.lstrip().startswith('<'):job['capabilities']['native_tree']='observed'
            return value
        explorer = automation.Explorer(tracked_call,sid,platform,log,capture_state,execution_stopped,secrets,
            shell=(lambda args,d=device: command([android_tools()[0],'-s',d,'shell']+args)) if platform=='Android' else None)
        explorer.capture_login_page=lambda name:job['screenshots'][-1] if shot(name,login_evidence=True) else None
        explorer.wait_for_read=control.sleep
        explorer.progress_tick=lambda:last_progress.__setitem__(0,time.monotonic())
        explorer.h5_visual_config={'midscene_model':cfg.get('midscene_model') or 'glm-5.3-flashx','region':cfg.get('region','cn')}

        if platform=='Android':
            explorer.native_health_probe=lambda:uia_health.blocked(android_tools()[0],device)
        watch_freezer = (platform == 'Android' and sys.platform in ('darwin','win32')
                         and not device.startswith('emulator-'))
        windows_recovery = windows_android and not cfg.get('ai_live')
        if watch_freezer or windows_recovery:
            guard = uia_health.FreezeGuard(adb, device, log, execution_stopped) if watch_freezer else None
            if guard:
                explorer.native_health_probe = guard.visual_blocked
            def bind_session(new_sid):
                nonlocal sid
                sid = explorer.sid = new_sid
                explorer.base = '/session/' + sid
                if tree_settings:
                    request('POST', explorer.base + '/appium/settings', {'settings': tree_settings})
            def recovery_failed(message):
                job['uia_failure'] = explorer.driver_failure = automation.redact(message, secrets)
                log(message)
            session_request = windows_uia.NativeSession(
                sid, caps, request, start_windows if windows_android else start, device_command, bind_session,
                lambda: execution_stopped() or CONTEXT.context_timeout is not None or job.get('status') != 'running',
                recovery_failed, log, guard=guard, freeze_only=not windows_recovery)
            if windows_recovery:
                job['uia_timings'] = session_request.metrics
        def watchdog():
            # Appium 驱动在个别 WebView 上可能死锁，指令只能靠 socket 超时逐个失败。
            # 连续 7 分钟既无指令返回也无日志，就自动停止任务，避免无限卡住。
            while job.get('status')=='running' and not job.get('stop_requested'):
                if watchdog_done.wait(20) or job.get('status')!='running' or job.get('stop_requested'):
                    return
                if time.monotonic()-last_progress[0]>420:
                    if windows_android:
                        job['uia_failure'] = explorer.driver_failure = 'Windows 自动化连续 7 分钟无进展，看门狗已停止本轮。'
                        job['watchdog_timeout'] = True
                    else:
                        job['stop_requested']=True
                    log('看门狗：连续 7 分钟无任何指令进展，自动停止任务以便复核。')
                    break
        threading.Thread(target=watchdog,daemon=True).start()
        explorer.app_bundle = bundle if platform=='iOS' and bundle else ''
        explorer.adapter=adapter
        explorer.capability_record=job['capabilities']
        explorer.route_reader = route_reader
        explorer.app_package = bundle if platform=='Android' and bundle else ''
        explorer.device_id = device
        job['app_identity']={'bundle':bundle or cfg.get('bundle',''),'version_name':'unknown','version_code':'unknown'}
        if platform=='Android' and bundle and cfg['execution_mode']=='installed':
            info=command([android_tools()[0],'-s',device,'shell','dumpsys','package',bundle])
            if info['ok']:
                for field,pattern in [('version_name',r'\bversionName=([^\s]+)'),('version_code',r'\bversionCode=(\d+)'),('last_update_time',r'\blastUpdateTime=([^\r\n]+)')]:
                    match=re.search(pattern,info['output'])
                    if match:job['app_identity'][field]=match[1]
        if platform=='Android':
            def cleanup_shell(args,d=device):
                value=subprocess.run([android_tools()[0],'-s',d,'shell']+args,capture_output=True,text=True,timeout=10,**host_runtime.background_process_options())
                return {'ok':value.returncode==0,'output':value.stdout}
            explorer.cleanup_shell=cleanup_shell
        if cfg.get('flow_index'):
            explorer.flow_index=cfg['flow_index']
            explorer.page_policies={p['path']:p['return'] for p in cfg['flow_index']['pages']}
            explorer.control_aliases={label:item for item in cfg['flow_index']['translations'].values() for label in item}
            for item in cfg['flow_index']['translations'].values():
                for label in item:
                    plain=re.sub(r'^(?:请输入|请填写|输入)','',label)
                    if plain!=label:explorer.control_aliases.setdefault(plain,item)
        if cfg.get('http_manifest'):
            explorer.http_probe=http_probe.Probe(platform,device,bundle,cfg['http_manifest'],command,android_tools()[0])
            job['http_manifest']=cfg['http_manifest']
        if cfg.get('web_manifest'):
            explorer.web_probe=web_diagnostics_source.Probe(platform,device,bundle,cfg['web_manifest'],command,android_tools()[0])
            job['web_manifest']=cfg['web_manifest']
        explorer.diagnostic_clock=web_diagnostics_source.DeviceClock(platform,device,command,android_tools()[0])
        if not real_ios and not getattr(explorer,'web_probe',None) and bundle:
            try:
                explorer.web_probe=web_diagnostics_source.discover(platform,device,bundle,command,android_tools()[0])
                if explorer.web_probe:log('已读取当前已安装测试包的 WebView 生命周期观察器。')
                else:log('当前包无 WebView 创建事件；将记录原生点击至 H5 就绪的观察总时长，分段实测需带观察器的源码测试包。')
            except (OSError,ValueError):log('当前包 WebView 生命周期观察器不可读，将使用运行时观察。')
        monitor=page_diagnostics.Monitor(explorer,job,folder,lambda:capture_allowed and not getattr(explorer,'auth_case_active',False),log)
        CONTEXT.monitor=monitor
        explorer.diagnostics_monitor=monitor
        if login_cfg.get('enabled') and login_cfg.get('flow')=='keenon_china' and proof=='observer':
            capabilities=session.get('capabilities',{})
            key='appPackage' if platform=='Android' else 'bundleId'
            bundle=capabilities.get(key) or capabilities.get('appium:'+key) or cfg.get('bundle')
            explorer.login_probe=login_probe.Probe(platform,device,bundle,probe_name or '',command,android_tools()[0])
        job['capabilities']['network_observer']='available' if getattr(explorer,'http_probe',None) else 'unavailable'
        job['capabilities']['route_observer']='available' if route_reader and (cfg.get('route_tracking') or route_reader.read()) else 'unavailable'
        if cfg.get('test_mode')=='cases' and language_workflow.applies(cfg['case_book']):
            if platform!='Android' or not login_cfg.get('enabled') or login_cfg.get('flow')!='keenon_china':raise ValueError('语言完整回归需 Android 测试副本并启用内置账号密码登录')
            capture_allowed=True
            def suite_capture(name,source):
                before=len(job['screenshots']);capture_state(name,source)
                return job['screenshots'][-1] if len(job['screenshots'])>before else None
            suite_progress = checkpoints
            results=language_workflow.run(explorer,cfg['case_book'],login_cfg,cfg['flow_index']['project'],log,suite_capture,suite_progress,control.sleep)
            job['login']=getattr(explorer,'login_result',{'status':'not_confirmed'})
            job['status']='stopped' if job.get('stop_requested') else 'failed' if any(r['result']=='fail' for r in results) else 'blocked' if any(r['result']=='blocked' for r in results) else 'review' if any(r['result']=='review' for r in results) else 'passed'
            if CONTEXT.context_timeout is not None:
                job.update(status='blocked',failure_category='webview_context_timeout',failure_reason=str(CONTEXT.context_timeout))
            return
        planned_cases=case_runner.preview(cfg['case_book'],cfg.get('cases',{}),cfg.get('flow_index'))['cases'] if cfg.get('test_mode')=='cases' else []
        auth_count=sum(case_runner.requires_isolated_login(case) for case in planned_cases)
        isolated_auth=bool(auth_count and platform=='Android'
                          and (cfg.get('source') or cfg.get('pipeline_build_reused') or cfg.get('reuse_test_build'))
                          and getattr(explorer,'app_package',''))
        app_logout_auth=bool(not isolated_auth and platform=='Android' and getattr(explorer,'app_package','')
                             and any((case.get('plan') or {}).get('start_state')=='login' for case in planned_cases))
        module_accounts=cfg.get('module_accounts') if isinstance(cfg.get('module_accounts'),dict) else None
        account_logins=cfg.get('account_logins') if isinstance(cfg.get('account_logins'),dict) else None
        module_auth=bool(module_accounts and account_logins and platform=='Android' and getattr(explorer,'app_package',''))
        if module_accounts and not module_auth:
            raise ValueError('按模块切换账号需要 Android App 包名和可用的登录配置')
        auth_planned=isolated_auth or app_logout_auth or module_auth
        only_blocked_auth=bool(auth_count and not auth_planned and not cfg.get('ai_generation')
                               and auth_count==sum(bool(case.get('plan')) for case in planned_cases))
        if auth_count and not auth_planned:
            log(f'{auth_count} 条登录类用例缺少 Android 源码测试副本，将逐条标记为受阻；其他已绑定用例照常执行。')
        if not only_blocked_auth and cfg.get('language',{}).get('phase')=='before_login':
            job['language']=explorer.switch_language(cfg['language'])
        if module_auth:
            log('本批优先使用当前会话检查用例入口，入口缺失时使用模块关联账号重试。')
        if module_auth and isolated_auth:
            from devicecheck.auth import auth_case_setup
            def reset_login_test_app():
                package=explorer.app_package
                explorer.call('POST',explorer.base+'/appium/device/terminate_app',{'appId':package})
                outcome=command([android_tools()[0],'-s',device,'shell','pm','clear',package])
                if not outcome['ok'] or 'Success' not in outcome['output']:raise automation.LoginBlocked('无法初始化当前源码测试副本，未继续执行')
                explorer.call('POST',explorer.base+'/appium/device/activate_app',{'appId':package})
            auth_case_setup.install(explorer,login_cfg,reset_login_test_app,log,control.sleep,cfg.get('language'),account_logins)
        elif module_auth:
            from devicecheck.auth import auth_case_setup
            auth_case_setup.install_app_logout(explorer,login_cfg,log,control.sleep,cfg.get('language'),account_logins)
        elif app_logout_auth:
            from devicecheck.auth import auth_case_setup
            log('本批先执行登录后用例，再通过 App 内退出登录准备登录类用例。')
            auth_case_setup.install_app_logout(explorer,login_cfg,log,control.sleep,cfg.get('language'))
        elif isolated_auth:
            from devicecheck.auth import auth_case_setup
            def reset_login_test_app():
                package=explorer.app_package
                explorer.call('POST',explorer.base+'/appium/device/terminate_app',{'appId':package})
                outcome=command([android_tools()[0],'-s',device,'shell','pm','clear',package])
                if not outcome['ok'] or 'Success' not in outcome['output']:raise automation.LoginBlocked('无法初始化当前源码测试副本，未继续执行')
                explorer.call('POST',explorer.base+'/appium/device/activate_app',{'appId':package})
            auth_case_setup.install(explorer,login_cfg,reset_login_test_app,log,control.sleep,cfg.get('language'))
        try:
            if auth_planned:
                job['login']={'status':'deferred','reason':('优先检查当前会话的用例入口' if module_auth else '按用例分别准备登录前或登录后状态')}
            elif only_blocked_auth:
                job['login']={'status':'not_requested','reason':case_runner.ISOLATED_LOGIN_REQUIRED}
            else:
                job['login']=explorer.login(login_cfg)
        except automation.LoginBlocked:raise
        except Exception as e:
            if getattr(explorer,'login_timeout_diagnostic',None):job['login_diagnostic']=explorer.login_timeout_diagnostic
            raise automation.LoginBlocked('登录未完成，请检查登录控件或账号配置：'+automation.redact(e,secrets)) from e
        if not auth_planned and not only_blocked_auth:
            login_flow.install_session_recovery(explorer,login_cfg,control.sleep,lambda event:job.setdefault('login_recoveries',[]).append(event))
        explorer.allow_source_recovery=job.get('login',{}).get('status')=='confirmed'
        explorer.recovery_events=[]
        if job.get('login',{}).get('confirmation')=='login_api_success_callback':
            log('登录接口已成功，等待页面完成跳转。')
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                if not any(n['secure'] for n in automation.parse_ui(explorer.source())):break
                control.sleep(.5)
        capture_allowed = True
        if job.get('login',{}).get('status')=='confirmed':
            log('等待登录后的业务页面就绪，最长 90 秒。')
            login_flow.wait_post_login(explorer,control.sleep)
        if not only_blocked_auth:control.sleep(3)
        if not auth_planned and not only_blocked_auth and not cfg.get('cases',{}).get('start_from_current'):
            if cfg.get('test_mode') == 'ai_live':
                # The live loop identifies actual overlays before deciding actions,
                # and can recover a failed native tree through Midscene/ADB.
                # A mandatory native preflight would prevent that recovery entirely.
                log('进入 AI 页面识别：仅检测到遮挡弹窗时处理，无弹窗则直接执行目标。')
                explorer.visual_source_fallback = True
            else:
                try:
                    log('正在检查当前页面；仅在识别到引导或权限弹窗时处理。')
                    login_flow.dismiss_onboarding(explorer)
                    log('页面检查完成，继续执行测试。')
                except Exception as e:
                    raise automation.LoginBlocked('启动页面检查失败（未确认存在弹窗）：'+automation.redact(e,secrets)[:120]) from e
        if cfg.get('pipeline_id') and platform=='Android':
            catalog=language_tests.load_runtime_aliases(explorer)
            if catalog:job['runtime_language_catalog']=catalog
        if not auth_planned and not only_blocked_auth and cfg.get('language') and cfg['language'].get('phase','after_login')=='after_login':job['language']=explorer.switch_language(cfg['language'])
        if not only_blocked_auth and cfg.get('language') and cfg.get('pipeline_id') and platform=='Android':
            job['language']=language_tests.verify_persisted_language(explorer,cfg['language'])
        if cfg.get('language') and not auth_planned and not only_blocked_auth:
            capture_state('language-switched',explorer.source())
        if cfg.get('test_mode')=='cases':
            def case_capture(name,source):
                before=len(job['screenshots'])
                capture_state(name,source)
                return job['screenshots'][-1] if len(job['screenshots'])>before else None
            job.setdefault('case_results',[])
            def report_case_step(identifier,number,total):
                with LOCK:
                    job['active_case']={'id':identifier,'number':number,'total':total} if identifier else None
            explorer.report_case_step=report_case_step
            case_progress = checkpoints
            generation=cfg.get('ai_generation')
            if generation:
                results=stream_case_run(explorer,generation,cfg,log,case_capture,case_progress,execution_stopped,control.sleep)
                job['generation_summary']=cfg['generation_summary']
                job['case_source']['sha256']=hashlib.sha256(cfg['case_book']['content']).hexdigest()
                case_progress(results)
                log('边生成边执行结束：共记录 '+str(len(results))+' 条用例结果')
            else:
                job['case_total']=len(case_runner.selected_cases(cfg['case_book'],cfg.get('cases',{})))
                results=case_runner.run(explorer,cfg['case_book'],cfg.get('cases',{}),log,case_capture,case_progress,execution_stopped,control.sleep)
            job['case_results']=results
            if auth_planned:job['login']=getattr(explorer,'login_result',job['login'])
            job['status']='stopped' if job.get('stop_requested') else 'failed' if any(r['result']=='fail' for r in results) else 'blocked' if any(r['result']=='blocked' for r in results) else 'review' if any(r['result']=='review' for r in results) else 'passed'
            return
        if cfg.get('test_mode') == 'ai_live':
            explorer.business_groups=semantic_steps.load_groups(cfg.get('business_source') or cfg.get('source',''),cfg.get('h5_source',''))
            try:
                explorer.knowledge_scope=action_knowledge.application_scope(dict(cfg,installed_app_identity=job.get('app_identity')),bundle,job.get('artifact',''))
                log('已确认操作知识库作用域；实际启用状态将在执行器初始化后记录' if explorer.knowledge_scope else '当前无法确认 App，本次不启用知识库复用')
            except Exception:log('本次知识库版本识别失败，继续使用正常决策')
            def live_progress(result):
                job['ai_operator']=json.loads(json.dumps(result))
                (folder/'ai-operator.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
            try:
                result=ai_operator.run(explorer,cfg['ai_live'],live_progress)
            except Exception as error:
                result=job.get('ai_operator',{'steps':[],'checkpoints':[]})
                result.update(status='stopped' if job.get('stop_requested') else 'blocked',termination='stopped' if job.get('stop_requested') else 'operation_error')
                result['termination_detail']='用户已停止任务。' if job.get('stop_requested') else automation.redact(str(error),explorer.secrets)[:1000]
                live_progress(result)
                raise
            job['ai_operator']=result
            job['status']='stopped' if job.get('stop_requested') else 'review'
            log('AI 自主操作结束：'+result['termination']+'；原因：'+str(result.get('termination_detail') or '请复核检查点及操作报告'))
            return
        if cfg.get('test_mode','manual') == 'explore':
            job['exploration'] = explorer.explore(dict(cfg.get('explore',{}),source_plan=cfg.get('source_plan',{})))
            result = job['exploration']
            log('探索结束：'+str(len(result['pages']))+' 个页面状态，'+str(result['actions'])+' 次操作；结束原因：'+result['termination'])
            job['status'] = automation.exploration_status(result)
            return
        explorer.business_groups=semantic_steps.load_groups(cfg.get('business_source') or cfg.get('source',''),cfg.get('h5_source','')) if any(s.get('action')=='business' for s in steps) else []
        if cfg.get('module_script'):
            job['module_script']={k:cfg['module_script'][k] for k in ('id','name','status')}
            job['module_candidate']=module_scripts.validate(cfg['module_script'])
        else:shot(0)
        for i, step in enumerate(steps, 1):
            if job.get('stop_requested'):job['status']='stopped';return
            action = step['action']
            log(f'步骤 {i}: {action}')
            if cfg.get('module_script'):
                started=time.monotonic()
                try:
                    evidence=module_scripts.perform(tracked_call,f'/session/{sid}',step,cfg.get('module_parameters',{}),control.sleep,execution_stopped)
                except Exception:
                    job.setdefault('custom_step_results',[]).append({'step':i,'action':action,'status':'failed','elapsed_ms':round((time.monotonic()-started)*1000)})
                    raise
                job.setdefault('custom_step_results',[]).append({'step':i,**evidence})
                continue
            if action=='business':
                log('业务步骤：'+automation.redact(step['instruction'],secrets))
                evidence=semantic_steps.perform(explorer,step,control.sleep,job.get('login',{}))
                job.setdefault('custom_step_results',[]).append({'step':i,**evidence})
            elif action in manual_steps.ACTIONS:
                evidence=manual_steps.perform(explorer,step,control.sleep)
                job.setdefault('custom_step_results',[]).append({'step':i,**evidence})
            elif action in ('tap', 'input', 'assert'):
                selector = step.get('by', 'accessibility id')
                if selector not in ('accessibility id', 'id', 'xpath', '-android uiautomator', '-ios predicate string','target'): raise ValueError('不支持的定位方式')
                if selector=='target':eid=explorer.find(step)
                else:
                    element = session_request('POST', f'/session/{sid}/element', {'using': selector, 'value': step['value']})
                    eid = element.get('element-6066-11e4-a52e-4f735466cecf') or element.get('ELEMENT')
                if action == 'tap': session_request('POST', f'/session/{sid}/element/{eid}/click', {})
                if action == 'input': session_request('POST', f'/session/{sid}/element/{eid}/value', {'text': step['text']})
            elif action == 'wait': control.sleep(min(max(float(step.get('seconds', 1)), 0), 30))
            elif action == 'back': session_request('POST', f'/session/{sid}/back', {})
            elif action == 'swipe':
                points = [int(step[k]) for k in ('x1', 'y1', 'x2', 'y2')]
                session_request('POST', f'/session/{sid}/actions', {'actions': [{'type': 'pointer', 'id': 'finger', 'parameters': {'pointerType': 'touch'}, 'actions': [{'type': 'pointerMove', 'duration': 0, 'x': points[0], 'y': points[1]}, {'type': 'pointerDown', 'button': 0}, {'type': 'pointerMove', 'duration': 600, 'x': points[2], 'y': points[3]}, {'type': 'pointerUp', 'button': 0}]}]})
            elif action != 'screenshot': raise ValueError('未知操作: ' + action)
            source = session_request('GET', f'/session/{sid}/source')
            saved=shot(i,source)
            if saved and not popup_handler.debug_panel_open(automation.parse_ui(source)):
                (folder / f'{i:03d}.xml').write_text(automation.scrub_xml(source,secrets), encoding='utf-8')
        log('步骤执行完成。耗时、接口与异常已记录；视觉疑点需复核，正常页面不保存截图。')
        job['status'] = 'passed'
    except Exception as e:
        job['status'] = 'stopped' if job.get('stop_requested') else 'blocked' if isinstance(e,automation.LoginBlocked) or not sid else 'failed'
        job['failure_reason']=automation.redact(str(e),secrets)
        job['failure_category']='precondition_or_login' if isinstance(e,automation.LoginBlocked) else 'configuration' if isinstance(e,ValueError) else 'tool_error'
        log(str(e))
        if sid and capture_allowed and not job.get('stop_requested'):
            try: shot(999)
            except Exception: pass
    finally:
        watchdog_done.set()
        if job.get('uia_failure') and not job.get('stop_requested'):
            job.update(status='blocked', failure_category='tool_error', failure_reason=job['uia_failure'])
        if 'metrics_token' in locals():runtime_metrics.recorder.reset(metrics_token)
        if 'recorder' in locals():recorder.emit('run_finished',status=job.get('status'),failure_category=job.get('failure_category'))
        if explorer is not None and isinstance(getattr(explorer,'login_diagnostics',None),dict):
            job['login_diagnostics']={k:v for k,v in explorer.login_diagnostics.items() if k in ('phase','editable_fields','secure_fields','raw_switch_labels','unique_switch_controls','switch_clicks')}
        CONTEXT.monitor=None
        CONTEXT.control = cancellation.Control()
        if monitor:
            try:monitor.finalize()
            except Exception:log('诊断汇总保存失败，已有操作记录保留')
            if job.get('status')=='passed' and (monitor.result['issues'] or monitor.result['api_errors']):job['status']='review'
        if 'explorer' in locals() and getattr(explorer,'http_probe',None):
            try:
                trace=diagnostic_privacy.trace(explorer.http_probe.read(),explorer.secrets)
                (folder/'http-events.json').write_text(json.dumps(trace,ensure_ascii=False,indent=2))
                job['http_events']='/reports/'+jid+'/http-events.json'
            except Exception as error:log('接口观察数据读取失败：'+str(error))
        if cfg.get('test_mode')=='cases':
            job.pop('active_case',None)
            results=list(job.get('case_results',[]))
            seen={r['id'] for r in results}
            for case in case_runner.selected_cases(cfg['case_book'],cfg.get('cases',{})):
                if case['id'] in seen:
                    continue
                results.append({'id':case['id'],'sheet':case['sheet'],'row':case['row'],'title':case['title'],
                                'result':'blocked' if job.get('uia_failure') else 'fail',
                                'status':'已停止' if job.get('stop_requested') else '未执行',
                                'reason':job.get('uia_failure') or '测试中断或登录/环境未就绪，未完成此用例','screenshots':[]})
            job['case_results']=results
            try:checkpoints.finish(results)
            except (OSError,TypeError,ValueError) as error:log('用例快照保存失败，保留增量记录：'+str(error))
            try:
                case_workbook.export_results(cfg['case_book'],results,folder/'case-results.xlsx')
                job['case_workbook']='/reports/'+jid+'/case-results.xlsx'
                log('用例结果 Excel 已生成：case-results.xlsx')
            except Exception as error:log('用例 Excel 导出失败：'+str(error))
        if job.get('stop_requested'):
            job['status'] = 'stopped'
        if isinstance(session_request, windows_uia.NativeSession) and session_request.guard:
            stats = session_request.guard.stats
            if stats['freezes']:
                job['uia_freeze'] = stats.copy()
                job['uia_timings'] = session_request.metrics
        cleanup_clock = time.monotonic()
        if sid:
            try: raw_request('DELETE', f'/session/{sid}', timeout=5 if CONTEXT.context_timeout or job.get('uia_failure') else 90)
            except Exception as e: log('会话清理失败: ' + str(e))
        if 'uia_timings' in job:
            job['uia_timings']['cleanup_ms'] = round((time.monotonic()-cleanup_clock)*1000)
        CONTEXT.context_timeout=None
        if owned_process and (owned_avd or job.get('stop_requested')):
            try:
                owned_process.terminate()
                try:owned_process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    owned_process.kill()
                    owned_process.wait(timeout=2)
            except (OSError,subprocess.TimeoutExpired) as error:
                log('模拟器进程清理失败：'+str(error))
        if owned_avd:
            try: matrix.cleanup(*owned_avd)
            except Exception as e: log('模拟器文件清理失败：'+str(e))
        if 'uia_timings' in job:
            timing = job['uia_timings']
            timing['total_ms'] = round((time.monotonic()-job_clock)*1000)
            timing['other_ms'] = max(0, timing['total_ms'] - sum(timing[k] for k in
                ('source_ms','failed_read_ms','recovery_ms','cleanup_ms')))
            job['uia_summary'] = (
                f"控件树读取 {timing['source_ms']/1000:.1f} 秒，失败等待 {timing['failed_read_ms']/1000:.1f} 秒"
                f"（{timing['read_failures']} 次），恢复 {timing['recovery_ms']/1000:.1f} 秒"
                f"（成功 {timing['recovered']}/{timing['rebuilds']} 次），清理 {timing['cleanup_ms']/1000:.1f} 秒，"
                f"其他准备和执行 {timing['other_ms']/1000:.1f} 秒")
            if job.get('uia_freeze'):
                stats = job['uia_freeze']
                job['uia_summary'] += (f"，冻结 {stats['freezes']} 次，确认解冻 {stats['thawed']} 次，"
                                       f"唤醒耗时 {stats['wake_ms']/1000:.2f} 秒（已包含在请求耗时中）")
            log('Android 驱动耗时统计：' + job['uia_summary'])
        job['finished'] = time.strftime('%Y-%m-%d %H:%M:%S')
        # 汇总缺少可访问性标识的控件清单，供 App 侧补充 Semantics/contentDescription。
        missing={}
        for skip in (job.get('exploration') or {}).get('skipped',[]):
            if str(skip.get('reason','')).startswith('缺少可读标识'):
                missing.setdefault(str(skip.get('page','')),[]).append({'label':skip.get('label',''),'kind':skip.get('kind','')})
        if missing:
            (folder/'missing-labels.json').write_text(json.dumps(missing,ensure_ascii=False,indent=2),encoding='utf-8')
            job['missing_labels']='/reports/'+jid+'/missing-labels.json'
        (folder / 'report.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')
        # PDF 在下载接口按需实时生成，不再逐任务同步生成，避免阻塞批次锁数分钟。


def finalize_batch(jids, *, close_pending=False):
    """批次结束后给每个任务补明确的结束标记，避免“正在中断”成为最后一行。"""
    with LOCK:
        for jid in jids:
            job=JOBS.get(jid)
            if not job:continue
            if not close_pending and job.get('status') in ('queued','running'):continue
            stop_requested = job.pop('stop_requested', False)
            if job.get('status') in ('queued', 'running'):
                job['status'] = 'stopped' if stop_requested else 'failed'
                job['finished'] = time.strftime('%Y-%m-%d %H:%M:%S')
                job['logs'].append('批次提前结束，此任务未完成。')
                try:
                    folder = ROOT/'reports'/jid
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder/'report.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')
                except OSError:
                    job['logs'].append('报告保存失败，任务状态已更新。')
            if job.get('status')=='stopped' and not any('批次已全部结束' in line for line in job.get('logs',[])):
                job['logs'].append('批次已全部结束，测试资源清理完成。')

def stream_case_run(explorer, generation, cfg, log, capture, progress, stopped, sleep):
    """边生成边执行：先跑已生成用例，生成任务每追加一批就继续执行，直到生成结束且全部执行完。"""
    seen=set();results=[]
    summary=cfg['generation_summary']={'status':'stopped','generated':0,'recorded':0}
    previous=[]
    last_document=None
    while not stopped():
        snapshot=codebuddy_bridge.generation_snapshot(generation)
        document=snapshot['document']
        full=None;pending=[]
        if document and document.get('cases') and document != last_document:
            last_document=document
            full=codebuddy_bridge.book(document)
            # AI IDs are positional. Never apply old evidence to a revised
            # draft or repeat a potentially state-changing operation.
            if full['cases'][:len(previous)] != previous:
                summary['status']='revised'
                log('生成任务修改了已读取的用例，已停止追加，保留原版本结果，请核对后重测。')
                break
            previous=full['cases']
            summary['generated']=len(previous)
            cfg['case_book']=full
            pending=[c for c in previous if c['id'] not in seen]
        if pending:
            if seen:log('生成任务已追加 '+str(len(pending))+' 条用例，继续执行')
            round_book={**full,'cases':pending}
            def round_progress(rows,_results=results):
                progress(_results+rows)
            results.extend(case_runner.run(explorer,round_book,cfg.get('cases',{}),log,capture,round_progress,stopped,sleep))
            seen.update(r['id'] for r in results)
            summary['recorded']=len(seen)
            if stopped():break
            if any(c['id'] not in seen for c in pending):
                summary['status']='incomplete'
                log('部分用例没有返回结果，停止追加以避免重复操作。')
                break
        if snapshot['status'] in ('done','failed'):
            summary['status']=snapshot['status']
            if snapshot['status']=='done' and not (document and document.get('cases')):
                summary['status']='incomplete'
                log('生成结束时未取得完整用例文档，保留已有结果。')
            if snapshot['status']=='failed':log('生成任务提前结束：'+str(snapshot.get('error',''))[:200]+'；已生成的用例仍按以上结果为准')
            break
        if not pending:sleep(3)
    return results


def queue_test_job(jid, target, label, batch, round_number, rounds):
    job = {
        'id': jid, 'batch': batch, 'label': label, 'status': 'queued',
        'device': target['device'], 'platform': target['platform'],
        'language': ({k: target['language'][k] for k in ('code', 'name')}
                     if target.get('language') else None),
        'logs': [], 'screenshots': [], 'started': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    if rounds != 1:
        round_label = str(round_number) if rounds == 0 else f'{round_number}/{rounds}'
        job.update(label=f'{label} · 第 {round_label} 轮', target_label=label,
                   test_round=round_number, test_rounds=rounds)
    JOBS[jid] = job


def start_batch_worker(entries):
    try:
        threading.Thread(target=run_batch,args=(entries,),daemon=True).start()
    except Exception:
        try:
            finalize_batch([jid for jid, _ in entries], close_pending=True)
        finally:
            BATCH_RUNNING.clear()
        raise


def run_batch(entries):
    try:
        try:
            cloud_memory.sync(ROOT)
        except (OSError, ValueError):
            with LOCK:
                for jid, _ in entries:
                    JOBS[jid]['logs'].append('共享缓存读取或保存失败，本批次继续执行。')
        _run_batch(entries)
    finally:
        try:
            for jid, _ in entries:
                shutil.rmtree(ROOT/'.runtime'/('login-source-'+jid),ignore_errors=True)
            finalize_batch([jid for jid,_ in entries], close_pending=True)
        finally:
            BATCH_RUNNING.clear()
            cloud_memory.notify()

def _run_batch(entries):
    artifacts = {}
    repeat_targets = []
    if entries and JOBS[entries[0][0]].get('test_rounds') == 0:
        repeat_targets = [(cfg, JOBS[jid]['target_label']) for jid, cfg in entries]
    for index, (jid, cfg) in enumerate(entries, 1):
        with LOCK:
            job = JOBS[jid]
            stopped = job.get('stop_requested')
            if stopped:
                job['status'] = 'stopped'
                job['logs'].append('本批次已停止，未执行此目标。')
                job['finished'] = time.strftime('%Y-%m-%d %H:%M:%S')
            else:
                job['status'] = 'running'
                # Keep the next round queued while the current round's last job runs.
                # A stop request can then cancel it under the same lock.
                if repeat_targets and index % len(repeat_targets) == 0:
                    for target, label in repeat_targets:
                        next_id = uuid.uuid4().hex[:12]
                        queue_test_job(next_id, target, label, job['batch'], job['test_round'] + 1, 0)
                        entries.append((next_id, target))
        if stopped:
            folder=ROOT/'reports'/jid;folder.mkdir(parents=True,exist_ok=True)
            (folder/'report.json').write_text(json.dumps(job,ensure_ascii=False,indent=2))
            continue
        if job.get('test_rounds', 1) != 1:
            cfg = deepcopy(cfg)
        platform = cfg['platform']
        if cfg.get('source') and platform in artifacts:
            cfg = dict(cfg, business_source=cfg.get('source',''), source='', app=artifacts[platform]['app'],login_probe=artifacts[platform].get('login_probe'), source_plan=artifacts[platform].get('source_plan'),route_tracking=artifacts[platform].get('route_tracking'),http_manifest=artifacts[platform].get('http_manifest'),web_manifest=artifacts[platform].get('web_manifest'),flow_index=artifacts[platform].get('flow_index'))
        try:
            run_job(jid,cfg)
        except Exception as e:
            with LOCK:
                JOBS[jid]['status'] = 'failed'
                JOBS[jid]['logs'].append('任务异常：'+automation.redact(e,[cfg.get('login',{}).get('account',''),cfg.get('login',{}).get('password','')]))
                JOBS[jid]['finished'] = time.strftime('%Y-%m-%d %H:%M:%S')
        if JOBS[jid].get('artifact'): artifacts[platform] = {'app':JOBS[jid]['artifact'],'login_probe':JOBS[jid].get('login_probe'),'source_plan':cfg.get('source_plan'),'route_tracking':cfg.get('route_tracking'),'http_manifest':cfg.get('http_manifest'),'web_manifest':cfg.get('web_manifest'),'flow_index':cfg.get('flow_index')}
    for _, cfg in entries:
        login = cfg.get('login',{})
        login.pop('account',None); login.pop('password',None)

def job_summary(job):
    if 'case_results' not in job:
        return job
    rows=job['case_results']
    counts=dict(total=len(rows),passed=0,review=0,assertions=0,blocked=0,skipped=0,missing=0)
    for row in rows:
        status=row.get('status')
        if status in ('数据不足','步骤不完整'):
            key='data_missing' if status=='数据不足' else 'incomplete'
            counts[key]=counts.get(key,0)+1
            continue
        if row.get('result')=='fail' and status not in ('断言失败','执行受阻','前置条件不满足','未执行','已停止'):
            counts['other_failures']=counts.get('other_failures',0)+1
        counts['passed']+=row.get('result')=='pass'
        counts['review']+=bool(row.get('review_items'))
        counts['assertions']+=status=='断言失败'
        counts['blocked']+=status in ('执行受阻','前置条件不满足')
        counts['skipped']+=row.get('result')=='skip' or status=='待转换'
        counts['missing']+=status in ('未执行','已停止')
    return {k:v for k,v in job.items() if k!='case_results'} | {'case_counts':counts}


class Handler(BaseHTTPRequestHandler):
    def send_json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status); self.send_header('Cache-Control','no-store'); self.send_header('Content-Type', 'application/json; charset=utf-8'); self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        if self.path=='/cloud_library.js':
            body=(ROOT/'web/cloud_library.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/javascript; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body);return
        if self.path=='/api/cloud-library':return self.send_json(cloud_library.status(ROOT))
        if self.path=='/api/cloud-memory':
            state=cloud_library.read(cloud_memory.folder(ROOT)/'state.json',{})
            return self.send_json({k:v for k,v in state.items() if k not in ('known','client')})
        if self.path=='/api/cloud-library/quick-scripts':
            scripts=cloud_library.read(cloud_library.folder(ROOT)/'quick-scripts.json',{})
            cfg=cloud_library.config(ROOT)
            legacy_store=cfg.get('target_store') or cloud_library.infer_store(ROOT)
            if legacy_store:
                scripts=cloud_library.replace(scripts,cloud_library.PARAM,legacy_store)
            return self.send_json(scripts)
        if self.path=='/api/cloud-library/history':
            try:return self.send_json(cloud_library.history(ROOT))
            except ValueError as error:return self.send_json({'error':str(error)},400)
        if self.path=='/parsed_cases.js':
            body=(ROOT/'web/parsed_cases.js').read_bytes()
            self.send_response(200);self.send_header('Content-Type','text/javascript; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body);return
        if self.path=='/api/parsed-cases':
            store=parsed_cases.Store(ROOT/'.runtime/parsed-case-library')
            store.import_existing(ROOT/'.runtime/excel-ai-plans')
            return self.send_json(store.listing())
        if self.path.startswith('/api/parsed-cases/logs/'):
            try:return self.send_json({'events':parsed_cases.Store(ROOT/'.runtime/parsed-case-library').logs(self.path.rsplit('/',1)[-1])})
            except ValueError as error:return self.send_json({'error':str(error)},400)
        if self.path.startswith('/api/parsed-cases/'):
            try:
                store=parsed_cases.Store(ROOT/'.runtime/parsed-case-library')
                identifier=self.path.rsplit('/',1)[-1]
                suite=store.ensure_modules(identifier)
                for row in suite['cases']:row['module_group']=parsed_cases.module_group(row.get('module'))
                return self.send_json(suite)
            except ValueError as error:return self.send_json({'error':str(error)},404)
        if self.path=='/api/preset-flows':return self.send_json(preset_flows.catalog())
        if self.path=='/api/module-scripts':return self.send_json(module_scripts.listing(ROOT))
        if self.path=='/api/action-knowledge':return self.send_json(action_knowledge.summary())
        if self.path=='/api/setup-defaults':return self.send_json(setup_defaults.read(ROOT))
        if self.path=='/api/language-pipelines':
            with language_pipeline.LOCK:identifiers=list(language_pipeline.TASKS)
            return self.send_json([language_pipeline.snapshot(i) for i in identifiers])
        if self.path.startswith('/api/language-pipelines/'):
            try:return self.send_json(language_pipeline.snapshot(self.path.rsplit('/',1)[-1]))
            except ValueError as error:return self.send_json({'error':str(error)},404)
        if self.path.startswith('/api/report/'):
            jid=self.path.rsplit('/',1)[-1]
            with LOCK: job=json.loads(json.dumps(JOBS.get(jid)))
            if not job:return self.send_json({'error':'任务不存在'},404)
            from devicecheck.reports import html_report
            body=html_report.render(job).encode('utf-8')
            self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body);return
        if self.path.startswith('/api/pdf/'):
            jid=self.path.rsplit('/',1)[-1]
            with LOCK: job=json.loads(json.dumps(JOBS.get(jid)))
            if not job or not job.get('finished'):return self.send_json({'error':'报告尚未完成'},404)
            report=ROOT/'reports'/jid/'report.json'
            runtime=ROOT/'.runtime/pdf-venv/bin/python'
            if getattr(__import__('sys'),'frozen',False) or not runtime.is_file():
                import pdf_report
                pdf_report.build(job,ROOT,report.with_suffix('.pdf'))
            else:
                result=subprocess.run([str(runtime),str(ROOT/'pdf_report.py'),str(report)],capture_output=True,timeout=60)
                if result.returncode:return self.send_json({'error':'PDF 生成失败，请检查 PDF 运行环境'},500)
            body=report.with_suffix('.pdf').read_bytes()
            self.send_response(200);self.send_header('Content-Type','application/pdf');self.send_header('Content-Disposition','attachment; filename="device-'+jid+'.pdf"');self.end_headers();self.wfile.write(body);return
        if self.path.startswith('/api/batches/'):

            bid = self.path.rsplit('/',1)[-1]
            with LOCK: items = json.loads(json.dumps([j for j in JOBS.values() if j.get('batch')==bid]))
            if not items: return self.send_json({'error':'批次不存在'},404)
            return self.send_json({'batch':bid,'total':len(items),'counts':{s:sum(j['status']==s for j in items) for s in ('queued','running','passed','failed','blocked','stopped','review')},'jobs':items})
        if self.path == '/api/languages':return self.send_json({'languages':language_tests.LANGUAGES,'source':'App 源码 DataCache.getLanguageList；实际可用语言由云端配置决定'})
        if self.path == '/api/catalog': return self.send_json({'profiles':matrix.catalog(), 'images':matrix.images()})
        if self.path == '/api/devices': return self.send_json(devices())
        if self.path == '/api/ios-signing': return self.send_json(ios_real_device.signing_options(command))
        if self.path.startswith('/api/job-cases/'):
            with LOCK:
                job=JOBS.get(self.path.rsplit('/',1)[-1])
                rows=list(job.get('case_results',[])) if job else None
            if rows is None:return self.send_json({'error':'任务不存在'},404)
            return self.send_json(rows)
        if self.path in ('/api/jobs','/api/jobs?summary=1'):
            from devicecheck.reports import history_retention
            with LOCK:
                if time.monotonic()-getattr(history_retention,'last_check',-100000)>3600:
                    try:history_retention.prune(ROOT,JOBS,deep=False)
                    except (OSError,ImportError) as error:
                        print('历史清理失败，仍可查询任务：',error,file=sys.stderr)
                    history_retention.last_check=time.monotonic()
            with LOCK:
                items=list(JOBS.values())
                if self.path.endswith('?summary=1'):
                    items=[job_summary(j) for j in items]
                snapshot = json.loads(json.dumps(items))
            return self.send_json(snapshot)
        if self.path == '/api/adapters':return self.send_json(app_adapter.catalog())
        if self.path == '/api/ai/status': return self.send_json(codebuddy_bridge.status())
        if self.path.startswith('/api/ai/generations/'):
            try:return self.send_json(codebuddy_bridge.generation_status(self.path.rsplit('/',1)[-1]))
            except ValueError as error:return self.send_json({'error':str(error)},404)
        file_path=urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        root = ROOT.resolve()
        target = root / ('web/index.html' if file_path in ('/', '/index.html') else file_path.lstrip('/'))
        target = target.resolve()
        if (target != root / 'web/index.html' and root / 'reports' not in target.parents) or not target.is_file(): return self.send_error(404)
        self.send_response(200); self.send_header('Cache-Control', 'no-store'); self.send_header('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' if target.suffix == '.xlsx' else 'image/jpeg' if target.suffix.lower() in ('.jpg','.jpeg') else 'image/png' if target.suffix == '.png' else 'application/json' if target.suffix == '.json' else 'text/plain; charset=utf-8' if target.suffix in ('.log', '.xml', '.md') else 'text/html; charset=utf-8'); self.end_headers(); self.wfile.write(target.read_bytes())
    def do_POST(self):
        if self.headers.get('Origin') not in (None, 'http://127.0.0.1:'+str(self.server.server_port)): return self.send_json({'error': '来源不允许'}, 403)
        if self.path not in ('/api/cloud-library/config','/api/cloud-library/sync','/api/cloud-library/publish','/api/cloud-library/rollback','/api/parsed-cases/update','/api/parsed-cases/delete','/api/parsed-cases/reanalyze','/api/module-scripts','/api/execution/preview','/api/run', '/api/batch','/api/steps/preview','/api/stop','/api/cases/preview','/api/ai/config','/api/ai/models/refresh','/api/ai/test','/api/ai/generate','/api/ai/generations','/api/ai/runtime','/api/login/credentials','/api/language-pipelines','/api/language-pipelines/stop'): return self.send_error(404)
        try:
            length = int(self.headers.get('Content-Length', 0))
            if length > 2000000: raise ValueError('请求过大')
            cfg = json.loads(self.rfile.read(length))
            if not isinstance(cfg,dict):raise ValueError('请求必须是对象')
            if self.path.startswith('/api/cloud-library/'):
                if self.path=='/api/cloud-library/config':
                    result=cloud_library.save_config(ROOT,cfg);cloud_memory.notify()
                    return self.send_json(result)
                with LOCK:
                    if library_busy():return self.send_json({'error':'测试或用例分析进行中，结束后再同步或发布用例'},409)
                    if self.path=='/api/cloud-library/sync':result=cloud_library.pull(ROOT,resolve=cfg.get('resolve_conflicts') is True)
                    elif self.path=='/api/cloud-library/publish':result=cloud_library.publish(ROOT,cfg.get('quick_scripts'),cfg.get('note',''))
                    elif self.path=='/api/cloud-library/rollback':result=cloud_library.rollback(ROOT,cfg.get('version'))
                    else:raise ValueError('云端操作不存在')
                return self.send_json(result)
            if self.path.startswith('/api/parsed-cases/'):
                store=parsed_cases.Store(ROOT/'.runtime/parsed-case-library')
                try:
                    if self.path=='/api/parsed-cases/update':
                        result=store.update_case(cfg.get('id'),cfg.get('revision'),cfg.get('case_id'),cfg.get('changes')) if cfg.get('case_id') else store.rename(cfg.get('id'),cfg.get('revision'),cfg.get('name'))
                        return self.send_json(result)
                    if self.path=='/api/parsed-cases/delete':return self.send_json(store.delete(cfg.get('id'),cfg.get('revision'),cfg.get('case_id')))
                    if self.path=='/api/parsed-cases/reanalyze':
                        suite=store.get(cfg.get('id'));store.check(suite,cfg.get('revision'))
                        settings={k:cfg[k] for k in parsed_cases.SETTINGS if k in cfg}
                        ids=cfg.get('case_ids')
                        if ids is not None and (not isinstance(ids,list) or not ids or set(ids)-{c['id'] for c in suite['cases']}):raise ValueError('请选择需要分析的用例')
                        return self.send_json(codebuddy_bridge.start_generation({**settings,'parsed_library_id':suite['id'],'parsed_revision':suite['revision'],'parsed_case_ids':ids}),202)
                except parsed_cases.Conflict as error:return self.send_json({'error':str(error)},409)
            if self.path=='/api/module-scripts':return self.send_json(module_scripts.save(ROOT,cfg,cfg.get('run_id'),cfg.get('confirmed')),201)
            if self.path in ('/api/run','/api/batch'):
                rounds = cfg.pop('test_rounds', 1)
                if type(rounds) is not int or not 0 <= rounds <= 100:
                    raise ValueError('测试轮数须为 0～100 的整数，0 表示无限循环')
                cfg.pop('module_script',None)
                if cfg.get('module_id') or cfg.get('module_draft') is not None:module_scripts.prepare(ROOT,cfg)
            if self.path=='/api/execution/preview':
                result=execution_profile.preview(cfg)
                adapter=app_adapter.load(cfg.get('adapter_id'))
                result['adapter']={k:adapter.get(k) for k in ('id','name','version','status')} if adapter else None
                return self.send_json(result)
            if self.path=='/api/language-pipelines/stop':return self.send_json(language_pipeline.stop(cfg.get('id')))
            if self.path=='/api/language-pipelines':
                with LOCK:
                    if BATCH_RUNNING.is_set() or any(j['status'] in ('running','queued') for j in JOBS.values()):raise ValueError('请先等待当前设备测试完成')
                return self.send_json(language_pipeline.start(cfg,PipelineAPI(self.server.server_port)),202)
            if self.path == '/api/steps/preview':
                plan=semantic_steps.compile_text(cfg.get('text',''))
                return self.send_json({'steps':plan,'note':'输入内容保持原文；运行时根据源码翻译映射和页面控件定位。提交仅适配报修表单。'})
            if self.path == '/api/login/credentials':
                account=cfg.get('account','')
                operation=cfg.get('operation','status')
                if operation=='save':login_credential_store.save(account,cfg.get('password'))
                elif operation=='delete':login_credential_store.delete(account)
                elif operation!='status':raise ValueError('未知登录信息操作')
                return self.send_json({'saved':False if operation=='delete' else login_credential_store.saved(account)})
            if self.path == '/api/ai/runtime':
                with LOCK:
                    if BATCH_RUNNING.is_set() or any(j['status'] in ('running','queued') for j in JOBS.values()):raise ValueError('测试队列正在使用设备，请完成后再采集')
                    return self.send_json(runtime_inventory.collect(request,cfg,ROOT))
            if self.path == '/api/ai/models/refresh':return self.send_json(codebuddy_bridge.refresh_models())
            if self.path == '/api/ai/config':return self.send_json(codebuddy_bridge.configure(cfg))
            if self.path == '/api/ai/test':return self.send_json(codebuddy_bridge.connection(cfg))
            if self.path == '/api/ai/generate':return self.send_json(codebuddy_bridge.generate(cfg))
            if self.path == '/api/ai/generations':return self.send_json(codebuddy_bridge.start_generation(cfg),202)
            if self.path=='/api/cases/preview':
                book=parsed_cases.Store(ROOT/'.runtime/parsed-case-library').book(cfg['library_id'],cfg.get('library_revision'),cfg.get('case_ids')) if cfg.get('library_id') else excel_ai.apply(case_workbook.read(cfg.get('path','')),cfg)
                import hashlib
                index=flow_planner.source_index(cfg['source']) if cfg.get('source','').strip() else None
                flows=flow_planner.build({'cases':case_runner.selected_cases(book,cfg)},index)
                return self.send_json({**case_workbook.summary(book),**case_runner.preview(book,cfg,index),'flow_summary':{'source_pages':len(index['pages']) if index else 0,'located':sum(bool(f['page_candidates']) for f in flows['flows']),'total':len(flows['flows']),'note':flows['note']},'flow_examples':flows['flows'][:3],'fingerprint':hashlib.sha256(book['content']).hexdigest()})
            if self.path == '/api/stop':
                with LOCK:
                    job=JOBS.get(cfg.get('id',''))
                    if not job:return self.send_json({'error':'任务不存在'},404)
                    for item in JOBS.values():
                        if (item.get('batch') == job.get('batch') if job.get('batch') else item['id'] == job['id']) and item['status'] in ('running','queued'):
                            item['stop_requested']=True
                            if item['status']=='queued':item['status']='stopped'
                            item['logs'].append('收到停止请求，正在中断操作并清理测试资源。')
                return self.send_json({'ok':True})
            if cfg.get('screenshot_policy','anomalies_only') not in ('anomalies_only','all'):raise ValueError('截图策略无效')
            if cfg.get('test_mode')=='explore':
                cfg.setdefault('explore',{})['form']=form_runner.validate(cfg.get('explore',{}).get('form'))
            if cfg.get('test_mode','manual') not in ('manual','explore','cases','ai','ai_live'):raise ValueError('未知测试模式')
            if cfg.get('test_mode')=='ai_live':
                cfg['ai_live']=ai_operator.validate(cfg.get('ai_live'))
                if codebuddy_bridge.status()['busy']:raise ValueError('已有 AI 生成任务，请先等待或停止后再开始自主操作')
            if cfg.get('test_mode')=='ai':
                generation=cfg.pop('ai_generation',None)
                document=cfg.pop('ai_plan',None)
                if generation and document is None:
                    # 边生成边执行：从进行中的生成任务读取当前草稿，执行任务后续自动追加新用例。
                    snapshot=codebuddy_bridge.generation_snapshot(generation)
                    document=snapshot['document']
                    if not document or not document.get('cases'):raise ValueError('生成任务尚未产出任何用例，请稍候再开始')
                    cfg['ai_generation']=generation
                cfg['case_book']=codebuddy_bridge.book(document)
                cfg['cases']={'start_from_current':cfg.pop('ai_start_from_current',False) is True,'evidence_policy':cfg.get('case_evidence_policy','screenshots')}
                if not any(c['plan_text'] for c in cfg['case_book']['cases']):raise ValueError('业务计划已生成，但尚无完整可执行用例；请查看各步骤的自动化适配说明')
                cfg['test_mode']='cases'
            elif cfg.get('test_mode')=='cases':
                options=cfg.get('cases',{})
                if not isinstance(options,dict):raise ValueError('用例配置无效')
                if options.get('library_id'):
                    book=parsed_cases.Store(ROOT/'.runtime/parsed-case-library').book(options['library_id'],options.get('library_revision'),options.get('case_ids'))
                    store=parsed_cases.Store(ROOT/'.runtime/parsed-case-library')
                    store.record(store.get(options['library_id']),'test_requested','请求使用已保存用例测试',count=len(book['cases']))
                    cfg['cases']={k:v for k,v in options.items() if k not in ('case_ids','sheet','priority','plans')}
                    options=cfg['cases']
                else:
                    book=case_workbook.read(options.get('path',''))
                    import hashlib
                    if not options.get('fingerprint') or options['fingerprint']!=hashlib.sha256(book['content']).hexdigest():raise ValueError('用例文件已变化或尚未预览，请重新读取用例')
                    book=excel_ai.apply(book,options)
                preview=case_runner.preview(book,options)
                issues=[row['id']+' '+row['reason'] for row in preview['cases'] if row['reason'].startswith('测试数据错误：')]
                if issues:raise ValueError('请先修正测试数据，再启动任务。'+'；'.join(issues))
                if not preview['selected']:raise ValueError('当前筛选没有手机用例')
                if not preview['ready']:raise ValueError('当前没有可执行用例，请先完成 AI 步骤生成并确认有可执行结果；测试未启动')
                cfg['case_book']=book
            cfg=execution_profile.normalize(cfg)
            app_adapter.load(cfg.get('adapter_id'))
            if cfg['execution_mode']=='source' and cfg.get('test_mode')=='cases' and cfg.get('cases',{}).get('source','').strip():
                cfg['flow_index']=flow_planner.source_index(cfg['cases']['source'])
            cached_build = False
            if cfg['execution_mode']=='source':cached_build=apply_pipeline_build(cfg)
            if cfg.get('reuse_test_build'):
                cache=ROOT/'.runtime/flow-replay'
                metadata=json.loads((cache/'build-metadata.json').read_text())
                artifact=cache/'app-debug.apk'
                if metadata.get('entrypoint','lib/main.dart')!=cfg.get('entrypoint','lib/main.dart'):raise ValueError('缓存测试包的启动入口不一致，请重新从源码构建')
                if not artifact.is_file() or not re.fullmatch(r'devicecheck-login-[a-f0-9]{32}\.json',metadata.get('login_probe','')):raise ValueError('可重测的测试包不存在，请先从源码构建')
                login_probe.verify_apk_probe(artifact,metadata['login_probe'])
                cfg.update(source='',app=str(artifact),login_probe=metadata['login_probe'],source_plan=metadata['source_plan'],route_tracking=True)
                cfg['http_manifest']=metadata.get('http_manifest')
                cfg['web_manifest']=metadata.get('web_manifest')
                cfg['flow_index']=metadata.get('flow_index',cfg.get('flow_index'))
                cached_build=True
            if cfg.get('cases',{}).get('start_from_current'):
                if cfg.get('source','').strip() or cfg.get('app','').strip() or (isinstance(cfg.get('login'),dict) and cfg['login'].get('enabled')) or (isinstance(cfg.get('languages'),dict) and cfg['languages'].get('enabled')):
                    raise ValueError('从当前页面开始时，请只填写已安装 App 的包名，清空源码和安装包，关闭自动登录及语言切换')
            login=cfg.get('login',{})
            if not isinstance(login,dict):raise ValueError('登录配置无效')
            login_credential_store.resolve(login)
            module_accounts=cfg['cases'].get('module_accounts') if isinstance(cfg.get('cases'),dict) else None
            if isinstance(module_accounts,dict) and cfg.get('case_book',{}).get('parsed_suite_id'):
                modules={c.get('module') for c in cfg['case_book']['cases']}
                module_accounts={k:v for k,v in module_accounts.items() if k in modules}
                cfg['cases']['module_accounts']=module_accounts
                if module_accounts and not login.get('enabled') and modules<=module_accounts.keys():
                    account=next(iter(module_accounts.values()))
                    if not isinstance(account,str) or not account.strip():raise ValueError('模块账号配置无效')
                    login=cfg['login']={'enabled':True,'account':account,'flow':'keenon_china',
                                        'verification':'ui','success':{'by':'builtin_home','value':'keenon_root_navigation'}}
            if module_accounts and language_workflow.applies(cfg.get('case_book',{})):raise ValueError('语言完整回归暂不支持按模块指定账号')
            account_logins=resolve_module_accounts(login,module_accounts)
            if account_logins and not login.get('password'):
                login['password']=account_logins[login['account']]['password']
            if account_logins:
                cfg['module_accounts']=dict(module_accounts)
                cfg['account_logins']=account_logins
            if login.get('enabled'):
                if not all(isinstance(login.get(k),str) and 0<len(login[k])<=1024 for k in ('account','password')):raise ValueError('请填写有效的测试账号和密码')
                if login.get('flow') not in (None,'custom','keenon_china'):raise ValueError('未知登录流程')
                proof=execution_profile.login_policy(login,cfg['execution_mode'])
                if proof=='observer':
                    if not cached_build and not cfg.get('source','').strip():raise ValueError('内置流程需要 Flutter 源码来验证登录接口成功；安装包请选自定义页面标识验证。')
                    if not cached_build:login_probe.validate(Path(cfg['source']).expanduser().resolve())
                if proof=='ui' and (not isinstance(login.get('success'),dict) or not login['success'].get('value','').strip()):raise ValueError('请填写登录成功标识')
                if not isinstance(login.get('prepare',[]),list) or len(login.get('prepare',[]))>10 or not all(isinstance(x,str) and 0<len(x)<=512 for x in login.get('prepare',[])):raise ValueError('登录前操作需为最多 10 项按钮文字')
            if language_workflow.applies(cfg.get('case_book',{})):
                if not login.get('enabled') or login.get('flow')!='keenon_china' or login.get('verification')!='observer' or not cfg.get('source','').strip():raise ValueError('完整登录/语言回归需要填写 Flutter 源码，并启用内置账号密码自动登录；保存的密码可留空自动使用')
            if cfg.get('source','').strip():
                cfg['entrypoint']=build_config.entrypoint(Path(cfg['source']).expanduser(),cfg.get('entrypoint','lib/main.dart'))
            if cfg.get('test_mode','manual')=='manual' and cfg.get('step_format')=='chinese':
                cfg['steps']=semantic_steps.compile_text(cfg.get('business_text',''))
                if any(x['op']=='login' for x in cfg['steps']) and not login.get('enabled'):raise ValueError('中文步骤包含自动登录，请先启用并配置自动登录')
            cfg['live_updates']=True
            selections = cfg.get('targets') if self.path == '/api/batch' else [{'platform':cfg.get('platform'), 'device':cfg.get('device')}]
            if not isinstance(selections,list) or not 1 <= len(selections) <= 60: raise ValueError('请选择 1～60 个测试目标')
            if not cfg.get('source','').strip() and not cfg.get('app','').strip() and not cfg.get('bundle','').strip(): raise ValueError('请填写源码、安装包或已安装 App 包名')
            steps = cfg.get('steps',[])
            if not isinstance(steps,list) or len(steps)>200: raise ValueError('步骤必须是数组，最多 200 步')
            for step in steps:
                if not isinstance(step,dict):raise ValueError('每个步骤必须为 JSON 对象')
                manual_steps.validate(step)
            entries = []
            batch = uuid.uuid4().hex[:12]
            known = {p['id']:p for p in matrix.catalog()}
            connected_ios = None
            for selection in selections:
                target = dict(cfg)
                target.pop('targets',None)
                if selection.get('ios_model'):
                    model, simulator = ios_models.resolve(selection['ios_model'], devices()['reference_profiles'])
                    target.pop('profile',None)
                    target.update(platform='iOS',device=simulator['id'],ios_reference=model)
                    label='苹果 '+model['name']+' · '+simulator['name']
                elif selection.get('profile'):
                    profile = selection['profile']
                    if profile.get('id') not in known: raise ValueError('未知机型')
                    if not cfg.get('source','').strip() and not cfg.get('app','').strip(): raise ValueError('机型模拟需要源码或安装包')
                    target.update(platform='Android', device='', profile=profile)
                    label = known[profile['id']]['brand']+' '+known[profile['id']]['name']
                else:
                    if selection.get('platform') not in ('Android','iOS') or not selection.get('device'): raise ValueError('请选择有效设备')
                    target.update(platform=selection['platform'],device=selection['device'])
                    label = selection.get('name',selection['device'])
                    if target['platform'] == 'iOS' and ios_real_device.is_udid(target['device']):
                        ios_real_device.capabilities(target)
                        if connected_ios is None:
                            connected_ios = {d['id'].casefold(): d for d in ios_real_device.discover(command)}
                        phone = connected_ios.get(target['device'].casefold())
                        if phone is None:
                            raise ValueError('所选 iOS 真机当前不可用。请解锁、信任此 Mac，并刷新本机环境。')
                        target['device'] = phone['id']
                        label = phone['name']+' · iOS 真机'
                jid = uuid.uuid4().hex[:12]
                entries.append((jid,target, label))
            if module_accounts and any(target['platform']!='Android' for _,target,_ in entries):
                raise ValueError('按模块切换账号当前仅支持 Android')
            entries=language_tests.expand(entries,cfg.get('languages',{}))
            jobs_per_round = len(entries)
            if jobs_per_round * rounds > 300:
                raise ValueError('每批最多执行 300 个任务，请减少测试轮数、设备或语言')
            problems = []
            for jid,target,label in entries:
                if target.get('profile'):
                    try: matrix.resolve_profile(target['profile'])
                    except (ValueError,TypeError) as e: problems.append(label+'：'+str(e))
            try: request('GET','/status')
            except Exception: problems.append('Appium 未就绪：请先配置 Appium 与平台驱动（桌面版运行自动化环境配置）。')
            if problems: return self.send_json({'error':'测试未开始，启动前检查发现：\n'+'\n'.join(problems)},400)
            additional_entries = [
                (uuid.uuid4().hex[:12], target, label)
                for _ in range(rounds - 1)
                for _, target, label in entries
            ]
            entries.extend(additional_entries)
            with LOCK:
                pipeline_id=cfg.get('pipeline_id')
                if pipeline_id and not language_pipeline.owns(pipeline_id):raise ValueError('语言接力标识已失效')
                if language_pipeline.active() and not pipeline_id:return self.send_json({'error':'语言接力正在使用测试队列，请等待完成或停止接力任务'},409)
                if BATCH_RUNNING.is_set() or any(j['status'] in ('running','queued') for j in JOBS.values()):
                    busy=[j for j in JOBS.values() if j['status'] in ('running','queued')]
                    if not busy:message='上一批次正在收尾清理，请几秒后重试。'
                    else:message='请等待当前批量队列和资源清理完成（执行中 %d 个，排队 %d 个）'%(sum(j['status']=='running' for j in busy),sum(j['status']=='queued' for j in busy))
                    return self.send_json({'error':message},409)
                # Keep previous runs for comparison; starting a run is not a retention policy.
                for index, (jid,target,label) in enumerate(entries):
                    round_number = index // jobs_per_round + 1
                    queue_test_job(jid, target, label, batch, round_number, rounds)
                BATCH_RUNNING.set()
            start_batch_worker([(jid,target) for jid,target,label in entries])
            if cfg.get('case_book',{}).get('parsed_suite_id'):
                try:
                    store=parsed_cases.Store(ROOT/'.runtime/parsed-case-library')
                    suite=store.get(cfg['case_book']['parsed_suite_id'])
                    schedule = (f'无限循环，首轮 {jobs_per_round} 个任务' if rounds == 0
                                else f'共 {rounds} 轮 / {len(entries)} 个任务')
                    store.record(suite,'test_queued',f'测试已加入队列，{schedule}',count=len(cfg['case_book']['cases']),batch_id=batch)
                except (OSError,ValueError):pass
            self.send_json({'id':batch,'count':len(entries)})
        except Exception as e:
            identifier=cfg.get('cases',{}).get('library_id') if isinstance(locals().get('cfg'),dict) and isinstance(cfg.get('cases'),dict) else None
            if identifier:
                try:
                    store=parsed_cases.Store(ROOT/'.runtime/parsed-case-library')
                    store.record(store.get(identifier),'test_not_started','测试未启动：'+str(e)[:300])
                except (OSError,ValueError):pass
            self.send_json({'error': str(e)}, 400)

def restore_history():
    language_pipeline.restore_history()
    for saved in (ROOT / 'reports').glob('*/report.json'):
        try:
            item = json.loads(saved.read_text())
            if item.get('status') in ('running','queued'): item['status'] = 'failed'; item.setdefault('logs',[]).append('工具重启，任务已中断。')
            if item.get('status')=='failed' and any(any(t in line for t in ('基线待核验','镜像，本机未安装','App 路径不存在')) for line in item.get('logs',[])):
                item['status']='blocked'
                saved.write_text(json.dumps(item,ensure_ascii=False,indent=2),encoding='utf-8')
            JOBS[item['id']] = item
        except (ValueError, KeyError): pass


if __name__ == '__main__':
    restore_history()
    cloud_library.auto_sync(ROOT,library_busy)
    cloud_memory.start(ROOT)
    print('DeviceCheck 已启动：http://127.0.0.1:8765', flush=True)
    ThreadingHTTPServer(('127.0.0.1', 8765), Handler).serve_forever()

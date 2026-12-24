"""Explicit cloud publishing and non-destructive local synchronization."""
import copy
import ipaddress
import json
import os
import re
import threading
import traceback
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from devicecheck.cloud import cloud_protocol as wire

LOCK=threading.RLock()
PARAM='{{target_store}}'
ROBOT_PARAM='{{target_robot}}'

def folder(root):return Path(root)/'.runtime/cloud-library'
def read(path,default):
    try:return json.loads(Path(path).read_text())
    except FileNotFoundError:return copy.deepcopy(default)
def write(path,value,private=False):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp')
    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600 if private else 0o644)
    try:
        with os.fdopen(fd,'w') as f:json.dump(value,f,ensure_ascii=False,indent=2)
        os.replace(temp,path)
    finally:
        if temp.exists():temp.unlink()

def url(value):
    if not isinstance(value,str):raise ValueError('云端地址无效')
    value=value.strip().rstrip('/');p=urllib.parse.urlsplit(value)
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.query or p.fragment:raise ValueError('请填写无账号密码和查询参数的HTTP(S)服务地址')
    if p.scheme=='http':
        try:local=ipaddress.ip_address(p.hostname).is_private
        except ValueError:local=p.hostname=='localhost'
        if not local:raise ValueError('公网服务必须使用HTTPS；HTTP只允许本机及内网IP')
    return value

def config(root):
    cfg=read(folder(root)/'config.json',{})
    defaults=read(Path(root)/'cloud-defaults.json',{})
    cfg.setdefault('url',os.environ.get('DEVICECHECK_CLOUD_URL') or defaults.get('url',''))
    private = read(folder(root)/'defaults.private.json', {})
    if private.get('url') != cfg['url']:
        private = {}
    for key in ('read_token', 'write_token'):
        cfg.setdefault(key, private.get(key, ''))
        cfg[key] = os.environ.get('DEVICECHECK_CLOUD_'+key.upper()) or cfg[key]
    cfg.setdefault('auto_sync',True);cfg.setdefault('target_store','');cfg.setdefault('target_robot','')
    return cfg

def infer_store(root):
    for p in sorted((Path(root)/'.runtime/parsed-case-library').glob('*.json')):
        if not re.fullmatch('[a-f0-9]{32}',p.stem):continue
        for c in read(p,{}).get('cases',[]):
            m=re.search(r'(?:本次测试目标门店|测试门店)[ \t]*[：:=＝][ \t]*([^；;。\r\n]+)',c.get('precondition','')+'\n'+c.get('test_data',''))
            if m and PARAM not in m[1]:return m[1].strip()
    return ''

def save_config(root,value):
    with LOCK:
        cfg=config(root)
        destination=url(value.get('url',cfg['url']))
        if destination != cfg['url']:
            private=read(folder(root)/'defaults.private.json', {})
            for key in ('read_token', 'write_token'):
                cfg[key]=private.get(key,'') if private.get('url')==destination else ''
        cfg['url']=destination
        for key in ('read_token','write_token'):
            token=value.get(key)
            if token:
                if not isinstance(token,str) or not token.isascii() or len(token)>4096 or any(c.isspace() for c in token):raise ValueError('令牌格式无效')
                cfg[key]=token
            if value.get('clear_'+key):cfg[key]=''
        if 'auto_sync' in value:
            if type(value['auto_sync']) is not bool:raise ValueError('自动同步设置无效')
            cfg['auto_sync']=value['auto_sync']
        target=value.get('target_store',cfg.get('target_store',''))
        if not isinstance(target,str) or len(target)>100 or any(x in target for x in ('"',"'",'{','}','\n','\r')):raise ValueError('本机目标门店不能包含引号、花括号或换行')
        robot=value.get('target_robot',cfg.get('target_robot',''))
        if not isinstance(robot,str) or len(robot)>100 or any(x in robot for x in ('\"',"'",'{','}','\n','\r')):raise ValueError('本机设备标识格式无效')
        cfg['target_robot']=robot.strip()
        cfg['target_store']=target.strip();write(folder(root)/'config.json',cfg,private=True)
    return status(root)

def state(root):
    cfg=config(root);s=read(folder(root)/'state.json',{})
    return s if s.get('url')==cfg.get('url') else {'url':cfg.get('url'),'version':0,'suites':{},'base_presets':{},'cloud_deleted':[]}

def status(root):
    cfg=config(root);s=state(root)
    memory=read(Path(root)/'.runtime/cloud-memory/state.json',{})
    return {'url':cfg.get('url',''),'read_configured':bool(cfg.get('read_token') or cfg.get('write_token')),'can_publish':bool(cfg.get('write_token')),
            'auto_sync':cfg['auto_sync'],'target_store':cfg.get('target_store',''),'target_robot':cfg.get('target_robot',''),'version':s.get('version',0),
            'last_sync':s.get('last_sync'),'conflicts':s.get('conflicts',[]),'last_error':s.get('last_error',''),
            'memory_sync':{k:memory.get(k) for k in ('last_sync','last_error','pending','uploaded','downloaded')} if memory.get('url')==cfg.get('url') else {}}

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def request(root,path,body=None,write_access=False,timeout=15):
    cfg=config(root);base=url(cfg.get('url',''))
    token=cfg.get('write_token') if write_access else cfg.get('read_token') or cfg.get('write_token')
    if not token:raise ValueError('请在本机配置'+('发布' if write_access else '只读')+'令牌')
    req=urllib.request.Request(base+path,data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect()).open(req,timeout=timeout) as response:
            raw=response.read(wire.MAX_BYTES+65537)
            if len(raw)>wire.MAX_BYTES+65536:raise ValueError('云端响应过大')
            return json.loads(raw)
    except urllib.error.HTTPError as e:
        if e.code in (401,403):raise ValueError('云端拒绝访问，请检查只读/发布令牌及服务接口') from None
        if e.code==409:raise ValueError('云端已有新版本，请先同步并处理本地冲突后再发布') from None
        raise ValueError('云端接口请求失败（HTTP '+str(e.code)+'）') from None
    except (urllib.error.URLError,TimeoutError):raise ValueError('无法连接云端；本机用例仍可使用') from None
    except json.JSONDecodeError:raise ValueError('地址返回的不是共享用例接口JSON，请核对接口路径') from None

def replace(value,old,new):
    if isinstance(value,str):return value.replace(old,new) if old else value
    if isinstance(value,list):return [replace(x,old,new) for x in value]
    if isinstance(value,dict):return {k:replace(v,old,new) for k,v in value.items()}
    return value

def suite_data(suite):return {k:copy.deepcopy(suite[k]) for k in wire.SUITE_KEYS if k in suite}
def suite_hash(suite):return wire.digest(suite_data(suite))

def parameterize_store(value,names):
    """Keep identifiers, selector types and existing template tokens intact."""
    if not names:return value
    pattern=re.compile(r'({{[^{}]+}})|'+'|'.join(re.escape(n) for n in sorted(names,key=len,reverse=True)))
    def visit(item):
        if isinstance(item,list):return [visit(v) for v in item]
        if isinstance(item,dict):
            return {k:v if k in ('id','key','action','by','start_state','priority','module','scope','status','platforms')
                    or (k=='value' and item.get('by')=='id') else visit(v) for k,v in item.items()}
        if isinstance(item,str):return pattern.sub(lambda m:m[1] or PARAM,item)
        return item
    return visit(value)


def build_snapshot(root,quick_scripts=None):
    from devicecheck.cases import parsed_cases, preset_flows
    store=parsed_cases.Store(Path(root)/'.runtime/parsed-case-library');suites=[]
    for item in store.listing():
        suite=store.ensure_modules(item['id'])
        from devicecheck.cases.data_variables import check_credentials
        for case in suite['cases']:check_credentials(case.get('test_data',''))
        suites.append({'id':suite['id'],'name':suite['name'],'cases':[{k:copy.deepcopy(c[k]) for k in wire.CASE_KEYS if k in c} for c in suite['cases']]})
    flows=[{k:copy.deepcopy(f[k]) for k in wire.FLOW_KEYS if k in f} for f in preset_flows.catalog(root)]
    quick=quick_scripts if quick_scripts is not None else read(folder(root)/'quick-scripts.json',{})
    local_store=config(root).get('target_store')
    stores={local_store} if local_store else set()
    quick_stores=stores.copy()
    robots=set()
    for f in flows:
        for p in f.get('parameters',[]):
            key=p.get('key','')
            if key in ('store','target_store'):
                if p.get('default') and p['default']!=PARAM:quick_stores.add(p['default'])
                p['default']=PARAM
            elif key in ('robot','device','target_robot','target_device'):
                if p.get('default') and p['default']!=ROBOT_PARAM:robots.add(p['default'])
                p['default']=ROBOT_PARAM
            elif re.search(r'account|password|token|secret|api_key',key,re.I):p['default']=''
    for text in quick.values():
        robots.update(re.findall(r'(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b',text))
    data={'schema':wire.SCHEMA,'presets':parameterize_store(flows,stores),
          'quick_scripts':parameterize_store(quick,quick_stores),'suites':parameterize_store(suites,stores)}
    for name in sorted(robots,key=len,reverse=True):
        if name!=ROBOT_PARAM:data=replace(data,name,ROBOT_PARAM)

    from devicecheck.cloud import module_scripts
    shared_modules = [
        {key: document[key] for key in ('id', 'name', 'steps')}
        for document in module_scripts.listing(root)
    ]
    if shared_modules:data['module_scripts'] = shared_modules
    wire.validate(data)
    checked_release({'version':1,'data':data,'digest':wire.digest(data)})
    return data

def checked_release(release):
    if not isinstance(release,dict) or type(release.get('version')) is not int or release['version']<0:raise ValueError('云端版本响应不兼容')
    wire.validate(release.get('data'))
    if wire.digest(release['data'])!=release.get('digest'):raise ValueError('云端数据校验失败，未更新本机')
    from devicecheck.cases import case_runner
    for suite in release['data']['suites']:
        for case in suite['cases']:
            if case.get('plan'):case_runner.validate_plan(case['plan'],template=True,require_assertion=not bool(case.get('partial_reason')))
    return release

def publish(root,quick_scripts=None,note=''):
    from devicecheck.cases import parsed_cases
    with LOCK,parsed_cases.LOCK:
        s=state(root)
        if s.get('conflicts'):
            raise ValueError('请先处理本机与云端的同步冲突，再发布用例和脚本')
        data=build_snapshot(root,quick_scripts)
        remote=checked_release(request(root,'/v1/library'))
        if remote['version']!=s.get('version',0):raise ValueError('请先同步云端版本，再发布本机修改')
        release=checked_release(request(root,'/v1/releases',{'base_version':remote['version'],'data':data,'note':note},True))
        from devicecheck.cases import parsed_cases, preset_flows
        store=parsed_cases.Store(Path(root)/'.runtime/parsed-case-library')
        s.update(version=release['version'],digest=release['digest'],suites={i['id']:suite_hash(store.get(i['id'])) for i in store.listing()},base_presets={f['id']:wire.digest(f) for f in preset_flows.native_catalog(root)},last_sync=time.strftime('%Y-%m-%d %H:%M:%S'),last_error='',conflicts=[])
        published=release['data']
        write(folder(root)/'presets.json',published['presets'])
        write(folder(root)/'quick-scripts.json',published['quick_scripts'])
        write(folder(root)/'module-scripts.json', {
            'url':config(root)['url'], 'records':published.get('module_scripts', [])
        })
        write(folder(root)/'state.json',s)
        return {'version':release['version'],'presets':len(data['presets']),'suites':len(data['suites'])}

def pull(root,resolve=False):
    from devicecheck.cases import parsed_cases
    with LOCK,parsed_cases.LOCK:
        release=checked_release(request(root,'/v1/library'));s=state(root)
        if release['version']==0:return {'version':0,'updated':0,'conflicts':[]}
        if s.get('version')==release['version'] and not resolve:return {'version':release['version'],'updated':0,'conflicts':s.get('conflicts',[])}
        from devicecheck.cases import parsed_cases, preset_flows
        store=parsed_cases.Store(Path(root)/'.runtime/parsed-case-library');conflicts=[];updated=0
        backup=folder(root)/'backups'/(str(time.time_ns())+'-v'+str(release['version']))
        # One recoverable transaction journal before any files are changed.
        old_files={}
        for p in (store.directory).glob('*.json'):old_files[str(p.relative_to(Path(root)))]=read(p,{})
        for name in ('state.json','presets.json','quick-scripts.json','module-scripts.json'):
            p=folder(root)/name
            if p.exists():old_files[str(p.relative_to(Path(root)))]=read(p,{})
        write(backup/'before.json',old_files,private=True)
        deleted=read(store.directory/'deleted.json',[]);cloud_deleted=set(s.get('cloud_deleted',[]))
        baseline=s.setdefault('suites',{});remote_ids={i['id'] for i in release['data']['suites']}
        try:
            for data in release['data']['suites']:
                ident=data['id'];p=store.path(ident);local=store.get(ident) if p.exists() else None
                # Older publishers omitted module entirely. Keep known labels for unchanged cases.
                if local and all('module' not in c for c in data['cases']):
                    labels={(c['id'],c.get('title')):c['module'] for c in local['cases'] if c.get('module')}
                    data=copy.deepcopy(data)
                    for case in data['cases']:
                        label=labels.get((case['id'],case.get('title')))
                        if label:case['module']=label
                modified=(local is not None and suite_hash(local)!=baseline.get(ident) and suite_hash(local)!=wire.digest(data))
                locally_deleted=ident in deleted and ident not in cloud_deleted
                if (modified or locally_deleted) and not resolve:conflicts.append({'kind':'suite','id':ident,'name':data['name'],'reason':'本机已修改或删除，已保留'});continue
                if local is not None and suite_hash(local)==wire.digest(data):baseline[ident]=suite_hash(local);continue
                suite=copy.deepcopy(data);suite.update(revision=(local or {}).get('revision',0),created_at=(local or {}).get('created_at',parsed_cases.now()),deleted_cases=[],cloud_origin={'url':config(root)['url'],'version':release['version']})
                store.commit(suite);store.record(suite,'cloud_updated','已从云端同步用例组',count=len(suite['cases']))
                baseline[ident]=suite_hash(suite);updated+=1
                if ident in deleted:deleted.remove(ident)
                cloud_deleted.discard(ident)
            for ident in list(baseline):
                if ident in remote_ids:continue
                p=store.path(ident)
                if p.exists():
                    local=store.get(ident)
                    if suite_hash(local)!=baseline[ident] and not resolve:conflicts.append({'kind':'suite','id':ident,'name':local['name'],'reason':'云端已移除，本机修改已保留'});continue
                    store.delete(ident,local['revision']);deleted=read(store.directory/'deleted.json',[]);cloud_deleted.add(ident);updated+=1
                baseline.pop(ident,None)
            store.write(store.directory/'deleted.json',deleted)
            native={f['id']:f for f in preset_flows.native_catalog(root)};old_cache=read(folder(root)/'presets.json',[])
            cache={f['id']:f for f in old_cache};base=s.setdefault('base_presets',{})
            for flow in release['data']['presets']:
                ident=flow['id'];current=native.get(ident)
                if ident in base and current and wire.digest(current)!=base[ident] and not resolve:
                    conflicts.append({'kind':'preset','id':ident,'name':flow['name'],'reason':'本机脚本源码有修改，已保留'});cache.pop(ident,None);continue
                cache[ident]=flow
                if current:base[ident]=wire.digest(current)
            remote_flow_ids={f['id'] for f in release['data']['presets']}
            managed=set(s.get('managed_presets',[]))|set(base)|remote_flow_ids
            kept=[]
            for ident in managed-remote_flow_ids:
                if ident in native and ident in base and wire.digest(native[ident])!=base[ident] and not resolve:
                    conflicts.append({'kind':'preset','id':ident,'name':native[ident]['name'],'reason':'云端已移除，本机修改已保留'});kept.append(ident)
            s.update(managed_presets=sorted(managed),remote_presets=sorted(remote_flow_ids),kept_presets=kept)
            write(folder(root)/'presets.json',[f for i,f in cache.items() if i in remote_flow_ids])
            write(folder(root)/'quick-scripts.json',release['data']['quick_scripts'])
            write(folder(root)/'module-scripts.json', {
                'url': config(root)['url'], 'records': release['data'].get('module_scripts', [])
            })
            s.update(version=release['version'],digest=release['digest'],conflicts=conflicts,cloud_deleted=sorted(cloud_deleted),last_sync=time.strftime('%Y-%m-%d %H:%M:%S'),last_error='')
            write(folder(root)/'state.json',s)
        except Exception:
            # Restore every pre-sync file; remove newly imported suites.
            for p in store.directory.glob('*.json'):
                if str(p.relative_to(Path(root))) not in old_files:p.unlink()
            for path,data in old_files.items():write(Path(root)/path,data,private=path.endswith('config.json'))
            for name in ('state.json','presets.json','quick-scripts.json','module-scripts.json'):
                p=folder(root)/name
                if str(p.relative_to(Path(root))) not in old_files and p.exists():p.unlink()
            raise
        return {'version':release['version'],'updated':updated,'conflicts':conflicts}

def history(root):return request(root,'/v1/releases')
def rollback(root,version):
    with LOCK:
        current=checked_release(request(root,'/v1/library'))
        release=checked_release(request(root,'/v1/rollback',{'base_version':current['version'],'version':version},True))
        return {'version':release['version'],'restored_from':version,'sync':pull(root,resolve=True)}

def bind_suite(suite,root):
    raw=json.dumps(suite,ensure_ascii=False)
    if PARAM not in raw and ROBOT_PARAM not in raw:return suite,''
    cfg=config(root);bound=copy.deepcopy(suite)
    from devicecheck.stores.address_case_execution import test_stores
    for index,row in enumerate(bound.get('cases',[])):
        targets=test_stores(row.get('test_data') or '')-{PARAM}
        if len(targets)==1 and PARAM in json.dumps(row,ensure_ascii=False):
            target=next(iter(targets))
            if len(target)<=100 and not any(c in target for c in ('"',"'","{","}")):
                bound['cases'][index]=replace(row,PARAM,target)
    for marker,key in ((PARAM,'target_store'),(ROBOT_PARAM,'target_robot')):
        if cfg.get(key):bound=replace(bound,marker,cfg[key])
    raw=json.dumps(bound,ensure_ascii=False)
    return bound,('请在已解析用例的本机运行参数中填写本机目标门店/设备后再运行' if PARAM in raw or ROBOT_PARAM in raw else '')

def auto_sync(root,busy=lambda:False):
    def run():
        while True:
            try:
                cfg=config(root)
                if cfg.get('url') and cfg.get('auto_sync') and (cfg.get('read_token') or cfg.get('write_token')) and not busy():pull(root)
            except Exception as e:
                traceback.print_exc()
                with LOCK:
                    s=state(root);s['last_error']=str(e);write(folder(root)/'state.json',s)
            time.sleep(300)
    thread=threading.Thread(target=run,daemon=True,name='library-sync');thread.start();return thread

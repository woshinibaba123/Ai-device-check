"""Event-driven, incremental sharing with durable local fallback and no idle polling."""
import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from devicecheck.cloud import cloud_library as client
from devicecheck.cloud import cloud_memory_protocol as wire

LOCK = threading.RLock()
WAKE = threading.Event()
WORKER = None


def folder(root):
    return Path(root) / '.runtime/cloud-memory'


def safe(record):
    wire.validate(record)
    data = record['data']
    if record['kind'] == 'transition':
        from devicecheck.ai import action_knowledge
        return data['action'] == 'back' or action_knowledge.safe_navigation(data['label'])
    if record['kind'] == 'navigation':
        from devicecheck.ai import action_knowledge
        return action_knowledge.safe_navigation(data['value'].get('label'))
    if record['kind'] == 'plan':
        from devicecheck.cases import excel_plan_cache, excel_ai, case_runner
        if data['version'] != excel_plan_cache.VERSION:return False
        text=json.dumps(data['entry'],ensure_ascii=False,sort_keys=True)
        if excel_ai.safe_text(text)!=text:return False
        plan=data['entry']['plan']
        case_runner.validate_plan(plan)
        for step in plan.get('requires',[])+plan.get('steps',[]):
            if step.get('action') in ('input_secret','workflow_case'):return False
            if step.get('action') != 'input_local' and re.search(r'password|密码|密碼|账号|帐号|account|token|secret|验证码',str(step.get('value','')),re.I):return False
    return True


def rows(path, table):
    if not path.is_file():return []
    with closing(sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,timeout=3)) as db:
        db.row_factory=sqlite3.Row
        if not db.execute('SELECT 1 FROM sqlite_master WHERE type="table" AND name=?',(table,)).fetchone():return []
        return [dict(row) for row in db.execute('SELECT * FROM '+table)]


def collect(root, state):
    root=Path(root); records=[]
    def add(kind,key,data,modified):
        record=dict(kind=kind,key=key,data=data,modified=modified)
        try:
            if safe(record):records.append(record)
        except (ValueError,TypeError,KeyError):pass
    path=root/'.runtime/action-knowledge'
    for row in rows(path/'navigation.sqlite3','transitions'):
        data={k:row[k] for k in wire.FIELDS['transition']}
        for k in ('successes','failures'):data[k]=data[k] or 0
        add('transition',data['key'],data,data['updated'])
    for row in rows(path/'execution.sqlite3','navigation'):
        row['value']=json.loads(row['value'])
        add('navigation',wire.digest([row['scope'],row['key']]),row,row['updated'])
    for row in rows(path/'execution.sqlite3','operations'):
        row['client']=state['client']
        add('operation',wire.digest([row['client'],row['scope'],row['operation']]),row,time.time())
    for path in sorted((root/'.runtime/excel-ai-plans/reusable').glob('*.json')):
        try:add('plan',path.stem,json.loads(path.read_text()),path.stat().st_mtime)
        except (OSError,ValueError):continue
    return records


def apply(root, record):
    """Imported records never become new local observations or pass results."""
    data=record['data'];kind=record['kind'];root=Path(root)
    if kind=='plan':
        path=root/'.runtime/excel-ai-plans/reusable'/(record['key']+'.json')
        if path.exists() and path.stat().st_mtime>record['modified']:return False
        client.write(path,data,private=True)
        import os
        os.utime(path,(record['modified'],record['modified']))
    elif kind=='transition':
        from devicecheck.ai import action_knowledge
        path=root/'.runtime/action-knowledge/navigation.sqlite3'
        # Create the exact local schema; suppress implicit enablement during import.
        action_knowledge.Knowledge('', '', path=path)
        with closing(sqlite3.connect(path,timeout=5)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT updated FROM transitions WHERE key=?',(data['key'],)).fetchone()
            if old and old[0]>record['modified']:return False
            columns=list(data)
            db.execute('INSERT OR REPLACE INTO transitions ('+','.join(columns)+',run) VALUES ('+','.join('?' for _ in columns)+',NULL)',[data[c] for c in columns])
    else:
        path=root/'.runtime/action-knowledge/execution.sqlite3';path.parent.mkdir(parents=True,exist_ok=True)
        with closing(sqlite3.connect(path,timeout=5)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            if kind=='navigation':
                db.execute('CREATE TABLE IF NOT EXISTS navigation(scope TEXT,key TEXT,value TEXT,updated REAL,PRIMARY KEY(scope,key))')
                old=db.execute('SELECT updated FROM navigation WHERE scope=? AND key=?',(data['scope'],data['key'])).fetchone()
                if old and old[0]>record['modified']:return False
                db.execute('INSERT OR REPLACE INTO navigation VALUES (?,?,?,?)',(data['scope'],data['key'],json.dumps(data['value'],ensure_ascii=False),data['updated']))
            else:
                # Per-device cumulative statistics stay separate to avoid double counting.
                db.execute('CREATE TABLE IF NOT EXISTS shared_operations(key TEXT PRIMARY KEY,data TEXT,updated REAL)')
                db.execute('INSERT OR REPLACE INTO shared_operations VALUES (?,?,?)',(record['key'],json.dumps(data),record['modified']))
    return True


def sync(root):
    root=Path(root)
    with LOCK:
        cfg=client.config(root)
        if not cfg.get('url') or not (cfg.get('read_token') or cfg.get('write_token')):return {'configured':False}
        path=folder(root)/'state.json';state=client.read(path,{})
        identity=state.get('client') or uuid.uuid4().hex
        if state.get('url')!=cfg['url']:state={'url':cfg['url'],'client':identity,'cursor':0,'known':{}}
        state.setdefault('client',identity);state.setdefault('known',{})
        uploaded=downloaded=0
        try:
            pending=[]
            for record in collect(root,state):
                key=record['kind']+':'+record['key']
                if state['known'].get(key)!=wire.digest(record['data']):pending.append(record)
            # Persist device identity before any network operation, including failures.
            client.write(path,state,private=True)
            if cfg.get('write_token'):
                for i in range(0,len(pending),10):
                    batch=pending[i:i+10]
                    client.request(root,'/v1/memory',{'records':batch},True,timeout=3)
                    for r in batch:state['known'][r['kind']+':'+r['key']]=wire.digest(r['data'])
                    uploaded+=len(batch);client.write(path,state,private=True)
            # Process a finite page budget; continuation is scheduled only for backlog.
            for _ in range(100):
                page=client.request(root,'/v1/memory?after='+str(state.get('cursor',0)),timeout=3)
                if not isinstance(page,dict) or type(page.get('cursor')) is not int or page['cursor']<state.get('cursor',0) or not isinstance(page.get('records'),list):raise ValueError('共享缓存响应无效')
                for record in page['records']:
                    if not safe(record):continue
                    key=record['kind']+':'+record['key'];sha=wire.digest(record['data'])
                    if state['known'].get(key)==sha:continue
                    if apply(root,record):
                        state['known'][key]=sha;downloaded+=1
                state['cursor']=page['cursor'];client.write(path,state,private=True)
                if not page.get('more'):break
            else:WAKE.set()
            state.update(last_sync=time.strftime('%Y-%m-%d %H:%M:%S'),last_error='',uploaded=uploaded,downloaded=downloaded,pending=0 if cfg.get('write_token') else len(pending))
        except Exception as error:
            state.update(last_error=str(error),pending=max(0,len(locals().get('pending',[]))-uploaded))
        client.write(path,state,private=True)
        return {k:v for k,v in state.items() if k not in ('known','client')}


def notify():
    """Writes only signal a worker; never send HTTP from an executor callback."""
    WAKE.set()


def start(root):
    global WORKER
    if WORKER and WORKER.is_alive():return WORKER
    def run():
        failures=0
        while True:
            WAKE.wait();WAKE.clear()
            time.sleep(2)  # Coalesce a burst of learning events into one upload.
            WAKE.clear()
            result=sync(root)
            if result.get('last_error'):
                failures+=1
                # Retry failures with bounded backoff; successful idle clients do not poll.
                WAKE.wait(min(300,5*2**min(failures,6)));WAKE.set()
            else:failures=0
    WORKER=threading.Thread(target=run,daemon=True,name='cloud-memory-sync');WORKER.start();notify()
    return WORKER

"""Portable, bounded records for shared navigation and plan caches."""
import hashlib
import json
import math
import re

MAX_RECORD = 256 * 1024
FIELDS = {
    'transition': {'key','scope','goal','context','before','action','label','after','enabled','successes','failures','updated'},
    'navigation': {'scope','key','value','updated'},
    'operation': {'scope','operation','count','failures','total_ms','client'},
    'plan': {'version','scope','case','entry'},
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def validate(record):
    if not isinstance(record, dict) or set(record) != {'kind','key','data','modified'}:
        raise ValueError('共享记录格式无效')
    kind, key, data = record['kind'], record['key'], record['data']
    if kind not in FIELDS or not isinstance(key, str) or not re.fullmatch('[a-f0-9]{64}', key):
        raise ValueError('共享记录类型或编号无效')
    if not isinstance(data, dict) or set(data) != FIELDS[kind]:
        raise ValueError('共享记录字段无效')
    if type(record['modified']) not in (int,float) or not math.isfinite(record['modified']) or record['modified'] <= 0:
        raise ValueError('共享记录时间无效')
    text = json.dumps(data, ensure_ascii=False, allow_nan=False)
    if len(text.encode()) > MAX_RECORD:
        raise ValueError('共享记录过大')
    if kind == 'transition':
        for field in ('key','scope','goal','context','before','after'):
            if not isinstance(data[field], str) or not re.fullmatch('[a-f0-9]{64}', data[field]):
                raise ValueError('导航记录作用域无效')
        if key != data['key'] or data['action'] not in ('tap','back') or data['enabled'] not in (0,1):
            raise ValueError('导航记录无效')
        if not isinstance(data['label'],str) or len(data['label']) > 200:
            raise ValueError('导航名称无效')
        for field in ('successes','failures'):
            if type(data[field]) is not int or data[field] < 0:raise ValueError('导航统计无效')
        if data['updated'] != record['modified']:raise ValueError('导航时间不一致')
    elif kind == 'navigation':
        value = data['value']
        if not isinstance(value,dict) or set(value)-{'action','label','reason','center_normalized'} or value.get('action') != 'tap':
            raise ValueError('视觉导航格式无效')
        center = value.get('center_normalized')
        if not isinstance(center,list) or len(center)!=2 or any(type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=1 for n in center):
            raise ValueError('视觉导航坐标无效')
        if data['updated'] != record['modified']:raise ValueError('导航时间不一致')
    elif kind == 'operation':
        if key != digest([data['client'],data['scope'],data['operation']]):raise ValueError('统计编号无效')
        if any(type(data[f]) is not int or data[f]<0 for f in ('count','failures')) or data['failures']>data['count']:
            raise ValueError('执行统计无效')
        if type(data['total_ms']) not in (int,float) or not math.isfinite(data['total_ms']) or data['total_ms']<0:
            raise ValueError('执行耗时无效')
    elif kind == 'plan':
        if not all(isinstance(data[f],str) and data[f] for f in ('version','scope','case')) or not isinstance(data['entry'],dict) or not isinstance(data['entry'].get('plan'),dict):
            raise ValueError('计划缓存无效')
        expected=hashlib.sha256((data['scope']+':'+data['case']).encode()).hexdigest()
        if key != expected:raise ValueError('计划缓存编号无效')
    return record


class MemoryStore:
    def __init__(self, releases):
        self.releases = releases
        with releases.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS memory_records (revision INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, key TEXT NOT NULL, data TEXT NOT NULL, modified REAL NOT NULL, digest TEXT NOT NULL, UNIQUE(kind,key))')

    def publish(self, records):
        if not isinstance(records,list) or not 1<=len(records)<=100:raise ValueError('共享记录批次无效')
        for record in records:validate(record)
        with self.releases.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for r in records:
                old=db.execute('SELECT modified,digest FROM memory_records WHERE kind=? AND key=?',(r['kind'],r['key'])).fetchone()
                sha=digest(r['data'])
                if old and (old[0]>=r['modified'] or old[1]==sha):continue
                db.execute('DELETE FROM memory_records WHERE kind=? AND key=?',(r['kind'],r['key']))
                db.execute('INSERT INTO memory_records(kind,key,data,modified,digest) VALUES (?,?,?,?,?)',(r['kind'],r['key'],json.dumps(r['data'],ensure_ascii=False),r['modified'],sha))
        return {'ok':True}

    def changes(self, after):
        if after<0:raise ValueError('同步游标无效')
        with self.releases.connect() as db:
            rows=db.execute('SELECT revision,kind,key,data,modified FROM memory_records WHERE revision>? ORDER BY revision LIMIT 20',(after,)).fetchall()
        return {'cursor':rows[-1][0] if rows else after,'records':[{'kind':r[1],'key':r[2],'data':json.loads(r[3]),'modified':r[4]} for r in rows], 'more':len(rows)==20}

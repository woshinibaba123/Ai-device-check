"""Standalone shared-library service. Python standard library only."""
import argparse
import hmac
import json
import os
import sqlite3
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from devicecheck.cloud import cloud_protocol as wire
from urllib.parse import urlsplit, parse_qs
from devicecheck.cloud.cloud_memory_protocol import MemoryStore

class Conflict(ValueError):pass

class Releases:
    def __init__(self,path):
        self.path=str(path);Path(path).parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:db.execute('CREATE TABLE IF NOT EXISTS releases (version INTEGER PRIMARY KEY, digest TEXT NOT NULL, data TEXT NOT NULL, published_at TEXT NOT NULL, note TEXT NOT NULL)')
    def connect(self):return sqlite3.connect(self.path,timeout=15)
    def current(self,version=None):
        with self.connect() as db:
            row=db.execute('SELECT version,digest,data,published_at,note FROM releases '+('WHERE version=?' if version is not None else 'ORDER BY version DESC LIMIT 1'),(version,) if version is not None else ()).fetchone()
        if not row:
            if version is not None:raise ValueError('历史版本不存在')
            data=wire.empty();return dict(version=0,digest=wire.digest(data),data=data,published_at=None,note='尚未发布')
        return dict(version=row[0],digest=row[1],data=json.loads(row[2]),published_at=row[3],note=row[4])
    def history(self):
        with self.connect() as db:return [dict(version=v,digest=d,published_at=t,note=n) for v,d,t,n in db.execute('SELECT version,digest,published_at,note FROM releases ORDER BY version DESC LIMIT 100')]
    def publish(self,data,base,note=''):
        wire.validate(data)
        if type(base) is not int or base<0:raise ValueError('必须提供发布基线版本')
        if not isinstance(note,str) or len(note)>1000:raise ValueError('发布说明过长')
        sha=wire.digest(data)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT version,digest FROM releases ORDER BY version DESC LIMIT 1').fetchone()
            version=row[0] if row else 0
            if version!=base:raise Conflict('云端版本已变化，请同步后再发布')
            if row and row[1]==sha:return self.current(version)
            db.execute('INSERT INTO releases VALUES (?,?,?,?,?)',(version+1,sha,json.dumps(data,ensure_ascii=False),datetime.now(timezone.utc).isoformat(timespec='seconds'),note))
        return self.current(version+1)

def handler(releases,read_token,write_token):
    memory=MemoryStore(releases)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass  # Do not log bearer tokens or case bodies.
        def reply(self,data,status=200):
            body=json.dumps(data,ensure_ascii=False).encode();self.send_response(status)
            self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(body)))
            self.end_headers();self.wfile.write(body)
        def authorized(self,write=False):
            token=self.headers.get('Authorization','').removeprefix('Bearer ')
            allowed=(write_token,) if write else (read_token,write_token)
            if not any(t and hmac.compare_digest(token,t) for t in allowed):self.reply({'error':'无权访问云端用例库'},401);return False
            return True
        def do_GET(self):
            if self.path=='/health':return self.reply({'ok':True,'schema':wire.SCHEMA})
            if not self.authorized():return
            try:
                if urlsplit(self.path).path=='/v1/memory':
                    return self.reply(memory.changes(int(parse_qs(urlsplit(self.path).query).get('after',['0'])[0])))
                if self.path=='/v1/library':return self.reply(releases.current())
                if self.path=='/v1/releases':return self.reply(releases.history())
                if self.path.startswith('/v1/releases/'):return self.reply(releases.current(int(self.path.rsplit('/',1)[-1])))
                self.reply({'error':'接口不存在'},404)
            except ValueError as e:self.reply({'error':str(e)},404)
        def do_POST(self):
            if not self.authorized(write=True):return
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=wire.MAX_BYTES+4096:raise ValueError('请求为空或过大')
                value=json.loads(self.rfile.read(length))
                if not isinstance(value,dict):raise ValueError('请求必须为对象')
                if self.path=='/v1/memory':return self.reply(memory.publish(value.get('records')))
                if self.path=='/v1/releases':return self.reply(releases.publish(value.get('data'),value.get('base_version'),value.get('note','')))
                if self.path=='/v1/rollback':
                    version=value.get('version')
                    if type(version) is not int or version<1:raise ValueError('回滚版本无效')
                    old=releases.current(version)
                    return self.reply(releases.publish(old['data'],value.get('base_version'),'回滚至版本 '+str(version)))
                self.reply({'error':'接口不存在'},404)
            except Conflict as e:self.reply({'error':str(e)},409)
            except (ValueError,TypeError) as e:self.reply({'error':str(e)},400)
    return Handler

def make_server(host,port,path,read_token,write_token):
    if min(len(read_token),len(write_token))<24 or read_token==write_token or any(not t.isascii() or any(c.isspace() for c in t) for t in (read_token,write_token)):raise ValueError('请分别设置不同的只读/发布令牌（至少24字符）')
    return ThreadingHTTPServer((host,port),handler(Releases(path),read_token,write_token))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--host',default='127.0.0.1');p.add_argument('--port',type=int,default=8848);p.add_argument('--data',default='cloud-data/library.sqlite3');a=p.parse_args()
    server=make_server(a.host,a.port,a.data,os.environ.get('DEVICECHECK_LIBRARY_READ_TOKEN',''),os.environ.get('DEVICECHECK_LIBRARY_WRITE_TOKEN',''))
    print('共享用例库服务已启动',flush=True);server.serve_forever()

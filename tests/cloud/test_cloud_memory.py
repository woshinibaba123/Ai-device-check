import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from devicecheck.ai import action_knowledge as ak
from devicecheck.cloud import cloud_library as client
from devicecheck.cloud import cloud_memory as memory
from devicecheck.cloud import cloud_memory_protocol as wire
import cloud_server
from devicecheck.cases import excel_plan_cache as cache
from tests.ai.test_action_knowledge import page


class CloudMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.a=self.root/'a';self.b=self.root/'b'
        self.read='reader-memory-token-1234567890';self.write='writer-memory-token-1234567890'
        self.server=cloud_server.make_server('127.0.0.1',0,self.root/'server.sqlite3',self.read,self.write)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.url='http://127.0.0.1:'+str(self.server.server_port)
        for root in (self.a,self.b):client.save_config(root,dict(url=self.url,read_token=self.read,write_token=self.write))

    def seed(self):
        self.scope=ak.digest('app-scope')
        kb=ak.Knowledge(self.scope,'测试某个导航',path=self.a/'.runtime/action-knowledge/navigation.sqlite3')
        kb.observe(page('排班列表'),{'action':'tap','target':'real'},page('详情'),[],label='排班列表')
        cache.save(self.a/'.runtime/excel-ai-plans','source-hash','case-hash',{'plan':{'steps':[{'action':'assert','value':'详情'}]}})
        return kb

    def test_upload_pull_replay_and_idempotence(self):
        self.seed()
        result=memory.sync(self.a);self.assertFalse(result['last_error']);self.assertEqual(result['uploaded'],2)
        result=memory.sync(self.b);self.assertEqual(result['downloaded'],2)
        kb=ak.Knowledge(self.scope,'测试某个导航',path=self.b/'.runtime/action-knowledge/navigation.sqlite3')
        self.assertEqual(kb.lookup(page('排班列表','fresh'),[])['target'],'fresh')
        self.assertIsNone(ak.Knowledge(ak.digest('other'),'测试某个导航',path=kb.path).lookup(page('排班列表'),[]))
        self.assertIsNotNone(cache.load(self.b/'.runtime/excel-ai-plans','source-hash','case-hash'))
        self.assertIsNone(cache.load(self.b/'.runtime/excel-ai-plans','other-source','case-hash'))
        for root in (self.a,self.b):
            result=memory.sync(root);self.assertEqual((result['uploaded'],result['downloaded']),(0,0))

    def test_invalidation_propagates_and_stale_records_do_not_revive(self):
        kb=self.seed();memory.sync(self.a);memory.sync(self.b)
        old=memory.collect(self.a,{'client':'a'})[0]
        kb.invalidate(kb.key(page('排班列表'),[]));memory.sync(self.a);memory.sync(self.b)
        remote=ak.Knowledge(self.scope,'测试某个导航',path=self.b/'.runtime/action-knowledge/navigation.sqlite3')
        self.assertIsNone(remote.lookup(page('排班列表'),[]))
        client.request(self.a,'/v1/memory',{'records':[old]},True)
        self.assertEqual(memory.sync(self.b)['downloaded'],0)

    def test_offline_queue_retries_and_keeps_local_cache(self):
        self.seed()
        with patch.object(client,'request',side_effect=ValueError('offline')):
            result=memory.sync(self.a)
        self.assertEqual(result['pending'],2);self.assertEqual(result['last_error'],'offline')
        self.assertIsNotNone(cache.load(self.a/'.runtime/excel-ai-plans','source-hash','case-hash'))
        result=memory.sync(self.a);self.assertEqual(result['pending'],0);self.assertEqual(result['uploaded'],2)

    def test_reader_can_download_but_cannot_upload(self):
        self.seed();memory.sync(self.a)
        client.save_config(self.b,dict(clear_write_token=True))
        self.assertEqual(memory.sync(self.b)['downloaded'],2)
        with self.assertRaises(ValueError):client.request(self.b,'/v1/memory',{'records':[]},True)

    def test_statistics_remain_per_device_without_upload_echo(self):
        for root in (self.a,self.b):
            path=root/'.runtime/action-knowledge/execution.sqlite3';path.parent.mkdir(parents=True)
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE operations(scope TEXT,operation TEXT,count INTEGER,failures INTEGER,total_ms REAL,PRIMARY KEY(scope,operation))')
                db.execute('INSERT INTO operations VALUES(?,?,2,1,10)',(ak.digest('scope'),'tap'))
        memory.sync(self.a);memory.sync(self.b);memory.sync(self.a)
        rows=client.request(self.a,'/v1/memory?after=0')['records']
        self.assertEqual(len(rows),2)
        self.assertEqual(sum(r['data']['count'] for r in rows),4)
        self.assertEqual(memory.sync(self.b)['uploaded'],0)

    def test_secret_and_unsupported_plan_are_not_shared(self):
        self.seed()
        path=self.a/'.runtime/excel-ai-plans/reusable'/('f'*64+'.json')
        data={'version':cache.VERSION,'scope':'x','case':'y','entry':{'password':'secret','plan':{'steps':[{'action':'input_secret','value':'secret'}]}}}
        path.write_text(json.dumps(data))
        self.assertEqual(memory.sync(self.a)['uploaded'],2)
        r=memory.collect(self.a,{'client':'a'})[0];r['data']['extra']='no'
        with self.assertRaises(ValueError):client.request(self.a,'/v1/memory',{'records':[r]},True)

    def test_pagination_and_database_persistence(self):
        releases=cloud_server.Releases(self.root/'paged.sqlite3');store=wire.MemoryStore(releases)
        records=[]
        for i in range(25):
            data={'client':'a','scope':ak.digest('s'),'operation':str(i),'count':1,'failures':0,'total_ms':1}
            records.append(dict(kind='operation',key=wire.digest(['a',data['scope'],str(i)]),data=data,modified=1))
        store.publish(records);first=store.changes(0)
        self.assertEqual(len(first['records']),20);self.assertTrue(first['more'])
        second=wire.MemoryStore(cloud_server.Releases(self.root/'paged.sqlite3')).changes(first['cursor'])
        self.assertEqual(len(second['records']),5);self.assertFalse(second['more'])

    def test_source_scope_is_portable_but_content_changes_invalidate(self):
        for name in ('one','two'):
            root=self.root/name;root.mkdir();(root/'pubspec.yaml').write_text('name: example')
        one=cache.scope({'source':str(self.root/'one')});two=cache.scope({'source':str(self.root/'two')})
        self.assertEqual(one,two)
        (self.root/'two/pubspec.yaml').write_text('name: changed')
        self.assertNotEqual(one,cache.scope({'source':str(self.root/'two')}))


if __name__=='__main__':unittest.main()

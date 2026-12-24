import copy,json,tempfile,threading,unittest,urllib.request,urllib.error
from pathlib import Path
from devicecheck.cloud import cloud_library as client
from devicecheck.cloud import cloud_protocol as wire
import cloud_server
from devicecheck.cases import parsed_cases

READ='reader-test-token-1234567890';WRITE='writer-test-token-1234567890';SUITE='a'*32

def sample(title='地址用例'):
    return {'id':SUITE,'name':'团队地址用例','revision':0,'created_at':parsed_cases.now(),'updated_at':parsed_cases.now(),'source_path':'/private/workstation/original.xlsx','cases':[{'id':'c1','title':title,'priority':'P0','precondition':'测试门店：492KM','steps':'查看492KM','expected':'显示492KM','test_data':'测试门店：492KM','plan':{'steps':[{'action':'assert','value':'492KM'}]},'partial_reason':'','needs_reanalysis':False}]}

class CloudTests(unittest.TestCase):
    def test_case_store_precedes_local_default(self):
        suite=client.replace(sample(),'492KM',client.PARAM)
        suite['cases'][0]['test_data']='【4】测试门店=324'
        for local in ('','其他门店'):
            client.save_config(self.recipient,{'target_store':local})
            bound,error=client.bind_suite(suite,self.recipient)
            self.assertFalse(error)
            self.assertEqual(bound['cases'][0]['plan']['steps'][0]['value'],'324')

    def test_local_store_setting_binds_legacy_cases_without_editing_source(self):
        store=parsed_cases.Store(self.recipient/'.runtime/parsed-case-library')
        store.commit(client.replace(sample(),'492KM',client.PARAM))
        client.save_config(self.recipient,{'target_store':''})
        self.assertIn('本机目标门店',store.book(SUITE)['cases'][0]['ai_pending'])
        client.save_config(self.recipient,{'target_store':'门店B'})
        self.assertEqual(client.status(self.recipient)['target_store'],'门店B')
        self.assertIn('门店B',store.book(SUITE)['cases'][0]['plan_text'])
        self.assertIn(client.PARAM,store.get(SUITE)['cases'][0]['test_data'])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.server=cloud_server.make_server('127.0.0.1',0,self.root/'server.sqlite3',READ,WRITE)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.url='http://127.0.0.1:'+str(self.server.server_port)
        self.publisher=self.root/'publisher';self.recipient=self.root/'recipient'
        client.save_config(self.publisher,{'url':self.url,'read_token':READ,'write_token':WRITE,'target_store':'492KM'})
        client.save_config(self.recipient,{'url':self.url,'read_token':READ,'target_store':'其他测试门店'})
        store=parsed_cases.Store(self.publisher/'.runtime/parsed-case-library');store.commit(sample())
    def test_module_upgrade_and_clean_download_without_excel(self):
        publisher=parsed_cases.Store(self.publisher/'.runtime/parsed-case-library')
        recipient=parsed_cases.Store(self.recipient/'.runtime/parsed-case-library')
        suite=publisher.get(SUITE)
        suite['cases'].append({**suite['cases'][0],'id':'c2','title':'数据卡片用例'})
        publisher.commit(suite)
        client.publish(self.publisher)
        client.pull(self.recipient)
        self.assertEqual({c['module'] for c in recipient.book(SUITE)['cases']},{'未分类'})
        modules=['手机appV2.8.0|登录方式','手机appV2.8.0|数据卡片']
        for case,module in zip(suite['cases'],modules):
            case['module']=module
        publisher.commit(suite)
        client.publish(self.publisher)
        fresh=self.root/'fresh'
        client.save_config(fresh,{'url':self.url,'read_token':READ})
        for root in (self.recipient,fresh):
            self.assertEqual(client.pull(root)['updated'],1)
            store=parsed_cases.Store(root/'.runtime/parsed-case-library')
            self.assertEqual([c['module'] for c in store.book(SUITE)['cases']],modules)
            self.assertNotIn('source_path',store.get(SUITE))
        client.rollback(self.publisher,1)
        client.pull(self.recipient)
        self.assertEqual([c['module'] for c in recipient.get(SUITE)['cases']],modules)

    def test_reject_invalid_case_module(self):
        data=client.build_snapshot(self.publisher)
        data['suites'][0]['cases'][0]['module']=['错误格式']
        with self.assertRaises(ValueError):wire.validate(data)

    def test_publish_download_bind_and_credential_isolation(self):
        result=client.publish(self.publisher,{'cleanRobotDraft':'只测试492KM'})
        self.assertEqual(result['version'],1)
        self.assertNotIn('read_token',client.status(self.publisher));self.assertNotIn('write_token',client.status(self.publisher))
        remote=client.request(self.publisher,'/v1/library');raw=json.dumps(remote,ensure_ascii=False)
        for secret in (READ,WRITE,'/private/workstation','492KM'):self.assertNotIn(secret,raw)
        self.assertIn(client.PARAM,raw)
        self.assertEqual(client.pull(self.recipient)['updated'],1)
        store=parsed_cases.Store(self.recipient/'.runtime/parsed-case-library')
        self.assertIn('其他测试门店',store.book(SUITE)['cases'][0]['plan_text'])
        self.assertEqual(client.pull(self.recipient)['updated'],0)
        with self.assertRaises(ValueError):client.publish(self.recipient)
    def test_conflict_backup_explicit_resolution_and_rollback(self):
        client.publish(self.publisher);client.pull(self.recipient)
        store=parsed_cases.Store(self.recipient/'.runtime/parsed-case-library');s=store.get(SUITE)
        store.update_case(SUITE,s['revision'],'c1',{'title':'本机编辑'})
        pub=parsed_cases.Store(self.publisher/'.runtime/parsed-case-library');s=pub.get(SUITE);pub.update_case(SUITE,s['revision'],'c1',{'title':'云端更新'})
        client.publish(self.publisher)
        result=client.pull(self.recipient);self.assertEqual(len(result['conflicts']),1);self.assertEqual(store.get(SUITE)['cases'][0]['title'],'本机编辑')
        client.save_config(self.recipient, {'write_token': WRITE})
        with self.assertRaisesRegex(ValueError, '同步冲突'):
            client.publish(self.recipient)
        self.assertEqual(client.request(self.publisher, '/v1/library')['version'], 2)
        client.pull(self.recipient,resolve=True);self.assertEqual(store.get(SUITE)['cases'][0]['title'],'云端更新')
        backups=list((client.folder(self.recipient)/'backups').glob('*/before.json'));self.assertTrue(any('本机编辑' in p.read_text() for p in backups))
        client.rollback(self.publisher,1);client.pull(self.recipient)
        self.assertEqual(store.get(SUITE)['cases'][0]['title'],'地址用例')
    def test_cloud_removal_and_rollback_restore_but_user_delete_is_preserved(self):
        client.publish(self.publisher);client.pull(self.recipient)
        pub=parsed_cases.Store(self.publisher/'.runtime/parsed-case-library');s=pub.get(SUITE);pub.delete(SUITE,s['revision']);client.publish(self.publisher)
        client.pull(self.recipient);store=parsed_cases.Store(self.recipient/'.runtime/parsed-case-library');self.assertFalse(store.path(SUITE).exists())
        client.rollback(self.publisher,1);client.pull(self.recipient);self.assertTrue(store.path(SUITE).exists())
        s=store.get(SUITE);store.delete(SUITE,s['revision'])
        # A later publication must not resurrect an intentional local deletion.
        s=pub.get(SUITE);pub.update_case(SUITE,s['revision'],'c1',{'title':'新版本'});client.publish(self.publisher)
        self.assertTrue(client.pull(self.recipient)['conflicts']);self.assertFalse(store.path(SUITE).exists())
    def test_missing_local_binding_blocks_only_parameterized_cases(self):
        client.publish(self.publisher);client.pull(self.recipient)
        client.save_config(self.recipient,{'url':self.url,'target_store':''})
        case=parsed_cases.Store(self.recipient/'.runtime/parsed-case-library').book(SUITE)['cases'][0]
        self.assertEqual(case['plan_text'],'');self.assertIn('目标门店',case['ai_pending'])
    def test_server_access_roles_cas_and_bad_checksum(self):
        op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with self.assertRaises(urllib.error.HTTPError) as e:op.open(self.url+'/v1/library')
        self.assertEqual(e.exception.code,401)
        client.publish(self.publisher)
        with self.assertRaises(ValueError):client.request(self.recipient,'/v1/releases',{'base_version':1,'data':wire.empty()})
        self.assertEqual(len(cloud_server.Releases(self.root/'server.sqlite3').history()),1)
        with self.assertRaises(cloud_server.Conflict):cloud_server.Releases(self.root/'server.sqlite3').publish(wire.empty(),0)
        data=client.request(self.publisher,'/v1/library');data['digest']='bad'
        with self.assertRaises(ValueError):client.checked_release(data)
    def test_unknown_engine_action_and_literal_password_rejected(self):
        data=wire.empty();s=sample();s={k:s[k] for k in wire.SUITE_KEYS};data['suites']=[s]
        s['cases'][0]['plan']={'steps':[{'action':'input_secret','value':'password','text':'do-not-publish'}]}
        with self.assertRaises(ValueError):wire.validate(data)
        s['cases'][0]['plan']={'steps':[{'action':'future_unsupported'}]}
        with self.assertRaises(ValueError):client.checked_release({'version':1,'digest':wire.digest(data),'data':data})
    def test_script_defaults_and_quick_drafts_use_local_store_and_robot(self):
        from devicecheck.cases import preset_flows
        (self.publisher/'presets').mkdir()
        flow={'id':'robot-flow','name':'设备脚本','module':'测试','scope':'business','steps':['进入{{store}}并操作{{robot}}'],'parameters':[{'key':'store','label':'门店','default':'另一门店'},{'key':'robot','label':'设备','default':'AA:BB:CC:DD:EE:FF'}],'platforms':['App'],'status':'source_candidate'}
        (self.publisher/'presets/robot.json').write_text(json.dumps({'module':'测试','flows':[flow]}))
        client.publish(self.publisher,{'cleanRobotDraft':'搜索并进入「另一门店」，操作 AA:BB:CC:DD:EE:FF'})
        raw=json.dumps(client.request(self.publisher,'/v1/library'),ensure_ascii=False)
        self.assertNotIn('另一门店',raw);self.assertNotIn('AA:BB:CC:DD:EE:FF',raw)
        client.save_config(self.recipient,{'url':self.url,'target_robot':'LOCAL-DEVICE'})
        client.pull(self.recipient)
        loaded=preset_flows.catalog(self.recipient)[0]
        self.assertEqual(loaded['parameters'][0]['default'],'其他测试门店');self.assertEqual(loaded['parameters'][1]['default'],'LOCAL-DEVICE')
    def test_native_script_edits_survive_cloud_refresh(self):
        from devicecheck.cases import preset_flows
        flow={'id':'f','name':'脚本','module':'测试','scope':'business','steps':['旧步骤'],'parameters':[],'platforms':['App']}
        for root in (self.publisher,self.recipient):
            (root/'presets').mkdir();(root/'presets/f.json').write_text(json.dumps({'module':'测试','flows':[flow]}))
        client.publish(self.publisher);client.pull(self.recipient)
        local=copy.deepcopy(flow);local['steps']=['本机新步骤'];(self.recipient/'presets/f.json').write_text(json.dumps({'module':'测试','flows':[local]}))
        self.assertEqual(preset_flows.catalog(self.recipient)[0]['steps'],['本机新步骤'])
        remote=copy.deepcopy(flow);remote['steps']=['云端新步骤'];(self.publisher/'presets/f.json').write_text(json.dumps({'module':'测试','flows':[remote]}));client.publish(self.publisher)
        self.assertTrue(client.pull(self.recipient)['conflicts']);self.assertEqual(preset_flows.catalog(self.recipient)[0]['steps'],['本机新步骤'])
        client.pull(self.recipient,resolve=True);self.assertEqual(preset_flows.catalog(self.recipient)[0]['steps'],['云端新步骤'])

    def test_partial_apply_failure_restores_local_data(self):
        from unittest.mock import patch
        client.publish(self.publisher)
        original=client.write;failed=[False]
        def write(path,value,private=False):
            if Path(path).name=='presets.json' and not failed[0]:failed[0]=True;raise OSError('simulated disk error')
            return original(path,value,private)
        with patch.object(client,'write',side_effect=write):
            with self.assertRaises(OSError):client.pull(self.recipient)
        self.assertFalse(parsed_cases.Store(self.recipient/'.runtime/parsed-case-library').path(SUITE).exists())
        self.assertEqual(client.state(self.recipient)['version'],0)
        self.assertEqual(client.config(self.recipient)['read_token'],READ)
        self.assertEqual(client.pull(self.recipient)['updated'],1)

    def test_url_and_store_quoting_validation(self):
        for value in ('http://public.example.com','https://user:pass@example.com','https://example.com/?token=private'):
            with self.assertRaises(ValueError):client.url(value)
        with self.assertRaises(ValueError):client.save_config(self.recipient,{'url':self.url,'target_store':'" or 1=1'})


class LocalCloudAPITests(unittest.TestCase):
    def test_local_config_hides_tokens_and_sync_is_blocked_while_running(self):
        import app
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp,patch.object(app,'ROOT',Path(tmp)),patch.dict(app.JOBS,{},clear=True),patch.object(app,'library_busy',return_value=False):
            server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                base='http://127.0.0.1:'+str(server.server_port);op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                body={'url':'http://127.0.0.1:8848','read_token':READ,'write_token':WRITE,'target_store':'门店A'}
                req=urllib.request.Request(base+'/api/cloud-library/config',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
                with op.open(req) as f:response=f.read().decode()
                self.assertNotIn(READ,response);self.assertNotIn(WRITE,response);self.assertIn('can_publish',response)
                with patch.object(app,'library_busy',return_value=True):
                    req=urllib.request.Request(base+'/api/cloud-library/sync',data=b'{}',headers={'Content-Type':'application/json'})
                    with self.assertRaises(urllib.error.HTTPError) as e:op.open(req)
                    self.assertEqual(e.exception.code,409)
                req=urllib.request.Request(base+'/api/cloud-library/config',data=b'{}',headers={'Content-Type':'application/json','Origin':'http://untrusted.example'})
                with self.assertRaises(urllib.error.HTTPError) as e:op.open(req)
                self.assertEqual(e.exception.code,403)
            finally:server.shutdown();server.server_close()

if __name__=='__main__':unittest.main()

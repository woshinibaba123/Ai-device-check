import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from devicecheck.automation import automation
from devicecheck.cases import case_runner
from devicecheck.ai import codebuddy_bridge as bridge
from devicecheck.cases import excel_ai
from devicecheck.webview import hybrid_webview
from devicecheck.cases.excel_execution_policy import POLICY,search_operations


class ObservationPolicyTests(unittest.TestCase):
    def test_search_prefers_explicit_text_and_fills_missing_text(self):
        ops=[{'action':'web_input','by':'css','value':'input','text':'wrong'}]
        self.assertEqual(search_operations({'action':'搜索框输入 洲际 点击搜索'},ops)[0]['text'],'洲际')
        self.assertEqual(ops[0]['text'],'wrong')
        missing=[{'action':'web_input','by':'css','value':'input'}]
        a=search_operations({'action':'搜索门店'},missing)[0]['text']
        b=search_operations({'action':'搜索门店'},missing)[0]['text']
        self.assertTrue(a.startswith('qa_search_'));self.assertNotEqual(a,b)
        self.assertEqual(search_operations({'action':'清空搜索框后查看列表'},ops)[0]['text'],'')

    def test_cached_search_repairs_keywords_and_redundant_checks(self):
        from devicecheck.cases.excel_execution_policy import SEARCH_FIELD,repair_saved_search
        def sample(text):
            return [{'action':action,'by':'css','value':SEARCH_FIELD,'text':text}
                    for action in ('web_input','web_assert_input')]
        operations=sample('492KM')+sample('世纪大道')*2+sample('不存在的门店XYZ')*2+sample('')
        plan={'execution_policy':POLICY,'steps':operations}
        original='搜索框输入 洲际 点击搜索\n清空后输入 世纪大道 点击搜索\n清空后输入 不存在的门店XYZ 点击搜索\n清空搜索框后查看列表'
        fixed=repair_saved_search(plan,original)
        self.assertEqual(fixed['steps'],sample('洲际')+sample('世纪大道')+sample('不存在的门店XYZ')+sample(''))
        self.assertEqual(plan['steps'],operations)

    def test_generation_keeps_one_input_and_check_per_explicit_keyword(self):
        from devicecheck.cases.excel_execution_policy import observation_operations
        step={'action':'搜索框输入 洲际 点击搜索'}
        inp={'action':'web_input','by':'css','value':'input','text':'492KM'}
        check={**inp,'action':'web_assert_input'}
        ops,_=observation_operations(step,search_operations(step,[inp,check,inp,check]))
        self.assertEqual([s['action'] for s in ops],['web_input','web_assert_input','web_observe'])
        self.assertEqual([s['text'] for s in ops[:2]],['洲际','洲际'])

    def test_read_only_address_list_reuses_navigation_but_role_check_resets(self):
        from devicecheck.cases.excel_execution_policy import SEARCH_FIELD
        source='<hierarchy>'+''.join(f'<node package="com.example" text="{label}" clickable="true"/>' for label in ('首页','我的','门店地址管理'))+'</hierarchy>'
        e=automation.Explorer(lambda *args:None,'s','Android',lambda _:None,lambda *args:None)
        e.app_package='com.example';e.settled_source=lambda:source;e.tap=Mock()
        titles=['查看门店列表','搜索门店','核验管理员权限']
        cases=[{'id':str(i),'sheet':'s','row':i,'title':title,'group':'手机 App','priority':'P1',
                'precondition':'','steps':'查看门店','expected':'记录页面','mobile':True} for i,title in enumerate(titles,1)]
        nav=[{'action':'tap','value':label} for label in ('我的','门店地址管理')]
        plan={'execution_policy':POLICY,'steps':nav+[{'action':'web_input','by':'css','value':SEARCH_FIELD,'text':'新搜索词'},
                                                  {'action':'web_observe','value':'列表'}]}
        options={'plans':dict.fromkeys((c['id'] for c in cases),plan),'evidence_policy':'assertions'}
        with patch.object(hybrid_webview,'WebView') as factory:
            web=factory.return_value.__enter__.return_value
            web.perform.return_value={}
            web.js.return_value={'list':True,'ready':True,'keyword':''}
            rows=case_runner.run(e,{'cases':cases},options,lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual([[s['status'] for s in row['steps'][:2]] for row in rows],
                         [['pass','pass'],['reused','reused'],['pass','pass']])
        self.assertEqual(web.perform.call_count,6)

    def test_native_duplicates_choose_first_only_when_requested(self):
        nodes=automation.parse_ui('<hierarchy><node text="门店" clickable="true"/><node text="门店" clickable="true"/></hierarchy>')
        step={'action':'tap','value':'门店'}
        with self.assertRaises(case_runner.CaseBlocked):case_runner.find_node(nodes,step)
        self.assertEqual(case_runner.find_node(nodes,step,first_match=True)['path'],next(n['path'] for n in nodes if n['label']=='门店'))

    def test_web_duplicate_tap_and_absent_assertion_are_recorded(self):
        e=Mock();e.base='/session/test';e.excel_observation_mode=True
        web=hybrid_webview.WebView(e);web.collect_diagnostics=Mock()
        web.js=Mock(return_value={'count':2,'element':{automation.ELEMENT:'first'},'label':'门店','secure':False})
        web.perform({'action':'web_tap','by':'css','value':'.card'})
        self.assertTrue(web.js.call_args.args[1][-1])
        self.assertEqual(e.call.call_args.args[1],'/session/test/element/first/click')
        web.js.return_value={'count':0}
        evidence=web.perform({'action':'web_assert','by':'css','value':'.missing'})
        self.assertFalse(evidence['present'])
        e.excel_observation_mode=False
        with self.assertRaises(hybrid_webview.DOMTargetMissing):web.perform({'action':'web_assert','by':'css','value':'.missing'})

    def test_current_account_binding_does_not_require_original_account(self):
        from tests.ai.test_codebuddy_bridge import business_sample,bindings_sample
        document=business_sample();document['cases'][0]['precondition']='账号 app_direct01 已登录'
        result=bridge.apply_bindings(bridge.business_document(document),bindings_sample(),observation_mode=True)
        self.assertEqual(result['cases'][0]['plan']['execution_policy'],POLICY)

    def test_map_flow_passes_with_a_specific_review_after_save(self):
        from tests.cases.test_case_workbook import fixture
        from devicecheck.cases import case_workbook
        source='<hierarchy><node package="com.example" text="首页" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *args:None,'s','Android',lambda _:None,lambda *args:None)
        e.app_package='com.example';e.settled_source=lambda:source;e.tap=Mock()
        plan={'execution_policy':POLICY,'steps':[
            {'action':'web_drag','by':'css','value':'.map','dx':.1,'pick_end':True},
            {'action':'web_save','value':'保存地址','api':{'method':'PUT','path':'/address'}},
            {'action':'web_observe','by':'css','value':'.address'}]}
        options={'case_ids':['手机全量:6'],'plans':{'手机全量:6':plan},'evidence_policy':'assertions'}
        with tempfile.TemporaryDirectory() as tmp, patch.object(hybrid_webview,'WebView') as factory:
            p=Path(tmp)/'cases.xlsx';fixture(p);book=case_workbook.read(p)
            web=factory.return_value.__enter__.return_value
            web.perform.side_effect=[{'picked_end':True},{'clicked_once':True,'api':{'code':0}},
                                     {'status':'observed','texts':['回读地址']}]
            result=case_runner.run(e,book,options,lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)[0]
        self.assertEqual(result['result'],'pass')
        self.assertEqual([step['status'] for step in result['steps']],['pass','pass','review'])
        self.assertEqual(result['review_items'][0]['number'],3)
        self.assertIn('落点及坐标',result['review_items'][0]['reason'])

    def test_absent_button_records_result_then_runs_next_case(self):
        from tests.cases.test_case_workbook import fixture
        from devicecheck.cases import case_workbook
        source='<hierarchy><node class="android.widget.Button" package="com.example" text="首页" clickable="true" selected="true"/><node class="android.widget.Button" package="com.example" text="门店" clickable="true"/><node class="android.widget.Button" package="com.example" text="门店" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *args:None,'s','Android',lambda _:None,lambda *args:None)
        e.app_package='com.example';e.settled_source=lambda:source;e.tap=Mock()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'cases.xlsx';fixture(p);book=case_workbook.read(p)
            plans={
                '手机全量:6':{'execution_policy':POLICY,'steps':[{'action':'assert','value':'不存在的入口'},{'action':'tap','value':'不存在的入口'}]},
                '手机全量:7':{'execution_policy':POLICY,'steps':[{'action':'tap','value':'门店'},{'action':'assert','value':'门店'}]}}
            results=case_runner.run(e,book,{'priority':'P1','plans':plans},lambda _:None,lambda *args:'/proof.png',lambda _:None,lambda:False,lambda _:None)
        self.assertEqual([r['result'] for r in results],['fail','pass'])
        self.assertEqual(results[0]['steps'][1]['status'],'blocked')
        self.assertIn('未找到操作控件',results[0]['steps'][1]['reason'])
        self.assertEqual(results[0]['review_items'][0]['number'],1)
        self.assertEqual(results[1]['steps'][-1]['status'],'pass')
        self.assertFalse(results[0]['steps'][0]['present'])
        self.assertEqual(results[1]['steps'][-1]['match_count'],2)
        self.assertFalse(hasattr(e,'excel_observation_mode'))
        self.assertTrue(any(c.args[0]['label']=='门店' for c in e.tap.call_args_list))


if __name__=='__main__':unittest.main()

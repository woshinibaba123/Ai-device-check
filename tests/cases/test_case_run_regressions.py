import io,json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from devicecheck.automation import automation
from devicecheck.cases import case_runner, case_workbook
from devicecheck.automation import popup_handler

class CaseRunRegressions(unittest.TestCase):
    def test_native_login_switch_reads_once_per_checkpoint(self):
        from unittest.mock import Mock
        from devicecheck.runtime import runtime_metrics
        e=automation.Explorer(Mock(),'s','Android',lambda _:None,Mock())
        e.app_package='com.example'
        e.prepare_test_case=Mock()
        e.wait_for_read=Mock()
        e.tap=Mock()
        checkpoints=[]
        def source():
            checkpoints.append(runtime_metrics.native_step_target.get())
            field='login-verification-code' if e.tap.called else 'login-password'
            return ('<hierarchy><node package="com.example" class="android.widget.EditText" resource-id="login-account"/>'
                    '<node package="com.example" clickable="true" resource-id="login-switch-mode"/>'
                    f'<node package="com.example" class="android.widget.EditText" resource-id="{field}"/></hierarchy>')
        e.source=Mock(side_effect=source)
        plan={'start_state':'login','steps':[{'action':'tap','by':'id','value':'login-switch-mode'},
              {'action':'assert','by':'id','value':'login-verification-code'}]}
        case={'id':'Sheet1:4','sheet':'S','row':4,'title':'登录方式','group':'手机 App','priority':'P0',
              'precondition':'','mobile':True,'steps':'检查切换按钮','expected':'显示验证码','plan_text':json.dumps(plan)}
        row=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,
                            lambda *a:None,lambda _:None,lambda:False,lambda _:None)[0]
        self.assertEqual(row['result'],'pass',row)
        e.tap.assert_called_once()
        self.assertEqual([target[2] for target in checkpoints if target],['tap','expect_new','assert'])
        self.assertIsNone(runtime_metrics.native_step_target.get())

    def test_login_mode_precondition_only(self):
        from unittest.mock import Mock
        password,code='login-password','login-verification-code'
        for target,initial,after,setup,taps,status in [
                (password,code,password,True,1,'pass'),
                (code,password,code,True,1,'pass'),
                (password,password,password,True,0,'pass'),
                (password,code,code,True,1,'前置条件不满足'),
                (password,code,password,False,0,'断言失败')]:
            e=automation.Explorer(Mock(),'s','Android',lambda _:None,Mock())
            e.prepare_test_case=Mock()
            e.tap=Mock()
            def source():
                field=after if e.tap.called else initial
                return ('<hierarchy><node class="android.widget.EditText" resource-id="login-account"/>'
                        '<node clickable="true" resource-id="login-switch-mode"/>'
                        f'<node class="android.widget.EditText" resource-id="{field}"/></hierarchy>')
            e.source=e.settled_source=source
            check={'action':'assert','by':'id','value':target}
            plan={'start_state':'login','requires':[check] if setup else [],'steps':[check]}
            case={'id':'Sheet1:2','sheet':'S','row':2,'title':'登录方式','group':'手机 App','priority':'P0',
                  'precondition':'','mobile':True,'steps':'检查登录方式','expected':'登录方式','plan_text':json.dumps(plan)}
            row=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,
                                lambda *a:None,lambda _:None,lambda:False,lambda _:None)[0]
            self.assertEqual(e.tap.call_count,taps,row)
            self.assertEqual(row['result'] if status=='pass' else row['status'],status,row)

    def test_login_switch_keyboard_retry(self):
        from unittest.mock import Mock
        for action,visible,appears in [('assert',False,True),('tap',False,True),
                                       ('assert',False,False),('tap',True,True)]:
            with self.subTest(action=action,visible=visible,appears=appears):
                driver=Mock()
                explorer=automation.Explorer(driver,'s','Android',lambda _:None,lambda *a:None)
                explorer.prepare_test_case=Mock()
                explorer.tap=Mock()
                def hides():
                    return [args for args in driver.call_args_list if args.args[1].endswith('/hide_keyboard')]
                def source(*args,**kwargs):
                    switch='<node clickable="true" resource-id="login-switch-mode"/>' if visible or (appears and hides()) else ''
                    return '<hierarchy><node class="android.widget.EditText" resource-id="login-account"/>'+switch+'</hierarchy>'
                explorer.settled_source=explorer.source=source
                plan={'start_state':'login','steps':[{'action':action,'by':'id','value':'login-switch-mode'},
                      {'action':'assert','by':'id','value':'login-account'}]}
                case={'id':'Sheet1:4','sheet':'S','row':4,'title':'登录方式','group':'手机 App','priority':'P0',
                      'precondition':'','mobile':True,'steps':'检查切换按钮','expected':'显示账号','plan_text':json.dumps(plan)}
                row=case_runner.run(explorer,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,
                                    lambda *a:None,lambda _:None,lambda:False,lambda _:None)[0]
                self.assertEqual(len(hides()),0 if visible else 1,row)
                self.assertEqual(row['result'],'pass' if appears else 'fail',row)
                self.assertEqual(explorer.tap.call_count,int(action=='tap'))

    def test_password_setup_leaves_post_switch_assertion_intact(self):
        from unittest.mock import Mock
        events=[]
        def source(*args,**kwargs):
            field='login-password' if events and events[-1]=='prepare' else 'login-verification-code'
            return ('<hierarchy><node class="android.widget.EditText" resource-id="login-account"/>'
                    f'<node class="android.widget.EditText" resource-id="{field}"/>'
                    '<node clickable="true" resource-id="login-switch-mode"/></hierarchy>')
        explorer=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        explorer.settled_source=explorer.source=source
        explorer.prepare_test_case=Mock()
        explorer.test_credentials={'account':'example'}
        explorer.find=Mock(return_value='field')
        explorer.type=lambda *args:events.append('input')
        explorer.tap=lambda node:events.append('switch')
        password={'action':'assert','by':'id','value':'login-password'}
        plan={'start_state':'login','steps':[password,
              {'action':'input_local','by':'id','value':'login-account','text':'account'},
              {'action':'tap','by':'id','value':'login-switch-mode'},password]}
        case={'id':'Sheet1:5','sheet':'S','row':5,'title':'验证全院账号登录方式','group':'手机 App',
              'priority':'P0','precondition':'【1】已输入全院账号，当前为密码登录','mobile':True,
              'steps':'点击切换为验证码登录','expected':'保持密码登录','plan_text':json.dumps(plan)}
        with patch.object(case_runner.login_flow,'ensure_password',side_effect=lambda _:events.append('prepare')):
            row=case_runner.run(explorer,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,
                                lambda *a:None,lambda _:None,lambda:False,lambda _:None)[0]
        self.assertEqual(events,['input','prepare','switch'],row)
        self.assertIn('当前为验证码登录',row['reason'])
        self.assertEqual(row['result'],'fail')

    def test_login_restart_is_limited_to_verified_registration_exit(self):
        from unittest.mock import Mock
        from devicecheck.auth.auth_case_setup import LoginPageRecoveryBlocked
        previous={'result':'pass','steps':[{'action':'assert_registration_info','status':'pass'}]}
        error=LoginPageRecoveryBlocked('no login',[])
        prepare=Mock(side_effect=[error,None])
        restart=Mock()
        case_runner.prepare_case_start(prepare,'login','account',previous,restart)
        restart.assert_called_once()
        prepare.invalidate.assert_called_once()
        self.assertEqual(prepare.call_count,2)
        prepare=Mock(side_effect=error)
        with self.assertRaises(LoginPageRecoveryBlocked):
            case_runner.prepare_case_start(prepare,'login',None,{},restart)
        restart.assert_called_once()
        with self.assertRaises(LoginPageRecoveryBlocked):
            case_runner.prepare_case_start(prepare,'login',None,previous,restart)
        self.assertEqual(restart.call_count,2)

    def test_legacy_staff_audit_case_opens_detail_before_checking_hidden_switch(self):
        selector=case_runner.hybrid_webview.STORE_AUDIT_ENTRY
        old_plan={'steps':[{'action':'tap','by':'id','value':'mine-staff-account-manage'},
                           {'action':'web_assert','by':'css','value':selector}]}
        case={'id':'Sheet1:57','sheet':'S','row':57,'title':'验证店员账号管理详情页的开关隐藏',
              'group':'手机 App','priority':'P0','precondition':'已进入店员账号管理详情页','mobile':True,
              'steps':'查看页面是否展示审核开关','expected':'详情页不展示该开关',
              'plan_text':json.dumps(old_plan),'ai_incomplete':'还未绑定详情页'}
        row=case_runner.preview({'cases':[case]}, {})['cases'][0]
        self.assertEqual(row['partial_reason'],'')
        self.assertEqual(row['plan']['steps'][1:],[
            {'action':'web_tap','by':'css','value':selector},
            {'action':'assert','value':'设备管理'},
            {'action':'assert_absent','value':'审核店员登录'},
        ])

    def test_missing_home_entry_is_checked_once_for_cases_in_same_session(self):
        from unittest.mock import Mock
        home=('<hierarchy><node package="com.example" text="首页" clickable="true" '
              'resource-id="home-tab"/></hierarchy>')
        explorer=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        explorer.app_package='com.example'
        explorer.settled_source=Mock(return_value=home)
        explorer.tap=Mock()
        plan={'steps':[{'action':'tap','by':'id','value':'home-advertising'},
                       {'action':'assert','value':'广告宣传'}]}
        cases=[{'id':f'c{i}','sheet':'S','row':i,'title':'广告入口','group':'手机 App','priority':'P0',
                'precondition':'','mobile':True,'steps':'打开广告','expected':'显示广告宣传','plan_text':json.dumps(plan)}
               for i in (1,2)]
        logs=[]
        rows=case_runner.run(explorer,{'cases':cases},{'evidence_policy':'assertions'},logs.append,
                             lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual([row['result'] for row in rows],['blocked','blocked'])
        self.assertIn('同一账号和会话已检查此入口',rows[1]['reason'])
        self.assertEqual(sum('原生控件刷新后仍未找到' in log for log in logs),1)
        self.assertEqual(explorer.tap.call_count,1)

    def test_missing_store_entry_assertion_retries_only_unconfirmed_account(self):
        from unittest.mock import Mock

        for initially_confirmed in (False, True):
            with self.subTest(initially_confirmed=initially_confirmed):
                explorer=automation.Explorer(lambda *a:'com.example' if a[1].endswith('current_package') else {},'s','Android',lambda _:None,lambda *a:None)
                explorer.app_package='com.example'
                explorer.settled_source=Mock(return_value='<hierarchy><node package="com.example" text="首页" clickable="true" resource-id="home-tab"/></hierarchy>')
                explorer.tap=Mock()
                prepare=Mock()
                prepare.account_confirmed.side_effect=lambda account: initially_confirmed or prepare.called
                explorer.prepare_test_case=prepare
                plan={'steps':[{'action':'assert','by':'id','value':'store-address-manage'}]}
                case={'id':'c','sheet':'S','row':1,'title':'门店管理入口','group':'手机 App',
                      'module':'门店管理','priority':'P0','precondition':'','mobile':True,
                      'steps':'查看门店管理入口','expected':'显示入口','plan_text':json.dumps(plan)}
                rows=case_runner.run(explorer,{'cases':[case]},
                                     {'evidence_policy':'assertions','module_accounts':{'门店管理':'bound'}},
                                     lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
                self.assertEqual(prepare.call_count,0 if initially_confirmed else 1,rows)
                self.assertEqual(rows[0]['status'],'断言失败',rows)
                self.assertIn('已确认使用绑定账号',rows[0]['reason'])

    def test_stale_native_locator_refreshes_before_sending_one_click(self):
        from unittest.mock import Mock
        driver=Mock(return_value={'ELEMENT':'fresh'})
        explorer=automation.Explorer(driver,'s','Android',lambda _:None,lambda *a:None)
        explorer.find=Mock(side_effect=[RuntimeError('no such element'),'fresh'])
        explorer.source=Mock(return_value='<hierarchy><node package="com.example" resource-id="my-button" text="我的"/></hierarchy>')
        explorer.tap({'package':'com.example','id':'my-button','label':'我的','path':'/stale'})
        self.assertEqual(explorer.find.call_count,2)
        self.assertNotEqual(explorer.find.call_args.args[0]['value'],'/stale')
        driver.assert_called_once_with('POST',explorer.base+'/element/fresh/click',{})

    def test_registration_confirm_waits_for_transition_without_repeating_click(self):
        from unittest.mock import Mock
        web=Mock()
        web.js.side_effect=['machine','machine','location_permission']
        with patch.object(case_runner.hybrid_webview,'WebView') as factory:
            factory.return_value.__enter__.return_value=web
            result=case_runner.advance_registration_machine(Mock(),5,lambda:False,lambda _:None)
        self.assertEqual(result,'location_permission')
        web.perform.assert_called_once()

    def test_staff_agreement_checks_selected_state_after_one_tap(self):
        from unittest.mock import Mock
        checkbox={'id':'staff-login-agreement','checked':False,'selected':False}
        explorer=Mock()
        case_runner.check_staff_agreement(explorer,[checkbox],lambda:[{**checkbox,'checked':True}])
        explorer.tap.assert_called_once_with(checkbox)

    def test_business_case_attaches_masked_login_evidence_without_tapping_login(self):
        from unittest.mock import Mock
        xml='<hierarchy><node package="com.example" class="android.widget.EditText" password="true"/></hierarchy>'
        explorer=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        explorer.app_package='com.example'
        explorer.settled_source=Mock(return_value=xml)
        explorer.capture_login_page=Mock(return_value='/reports/run/login-failure.jpg')
        explorer.tap=Mock()
        plan={'steps':[{'action':'tap','value':'我的'},{'action':'assert','value':'设置'}]}
        case={'id':'c','sheet':'S','row':1,'title':'设置','group':'手机 App','priority':'P0',
              'precondition':'','mobile':True,'steps':'点击我的','expected':'设置','plan_text':json.dumps(plan)}
        rows=case_runner.run(explorer,{'cases':[case]},{'evidence_policy':'assertions'},
                             lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(rows[0]['result'],'blocked')
        self.assertEqual(rows[0]['screenshots'],['/reports/run/login-failure.jpg'])
        explorer.tap.assert_not_called()

    def test_registration_wait_observes_refill_and_rejects_wrong_robot_number(self):
        empty='<hierarchy><node class="android.widget.EditText" resource-id="register-robot-number"/></hierarchy>'
        filled=empty.replace('/>', ' text="TEST-1234"/>')
        frames=iter(['<hierarchy/>',empty,filled])
        case_runner.wait_robot_number(lambda:next(frames),5,lambda:False,lambda _:None,'TEST-1234')
        with self.assertRaisesRegex(AssertionError,'机编不一致'):
            case_runner.wait_robot_number(lambda:filled,5,lambda:False,lambda _:None,'TEST-5678')

    def test_address_list_recovery_accepts_id_plans_without_search(self):
        from devicecheck.stores import address_case_execution
        plan={'requires':[],'steps':[{'action':'tap','by':'id','value':'mine-tab'},
                                    {'action':'tap','by':'id','value':'store-address-manage'},
                                    {'action':'web_assert','by':'css','value':'[data-testid="store-address-manage"]'}]}
        self.assertTrue(address_case_execution.can_resume_at_address_list(plan))
        self.assertFalse(address_case_execution.can_resume_at_address_list({
            **plan,'steps':plan['steps']+[{'action':'assert_location_prompt','enabled':False}]}))

    def test_location_prompt_is_verified_before_automatic_permission_handling(self):
        page='<hierarchy><node package="com.example" text="修改地址" clickable="true"/></hierarchy>'
        prompt=('<hierarchy><node package="com.android.permissioncontroller" text="允许此应用获取位置信息吗？"/>'
                '<node package="com.android.permissioncontroller" text="使用应用时允许" clickable="true"/></hierarchy>')
        explorer=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        explorer.app_package='com.example'
        current=[page];taps=[]
        def tap(node):
            taps.append(node['label']);current[0]=prompt
        plan={'requires':[{'action':'assert','value':'修改地址'}],'steps':[{'action':'assert_location_prompt','enabled':False},
                       {'action':'tap','value':'修改地址'},
                       {'action':'assert_location_prompt','enabled':True}]}
        case={'id':'c','sheet':'S','row':1,'title':'定位','group':'手机 App','priority':'P0',
              'precondition':'','mobile':True,'steps':'修改地址','expected':'弹出定位申请','plan_text':json.dumps(plan)}
        with patch.object(explorer,'settled_source',side_effect=lambda:current[0]),patch.object(explorer,'tap',side_effect=tap):
            results=case_runner.run(explorer,{'cases':[case]},{'evidence_policy':'assertions','start_from_current':True},
                                    lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(results[0]['result'],'pass',results)
        self.assertEqual(taps,['修改地址'])
        self.assertEqual([s['prompt_present'] for s in results[0]['steps'] if 'prompt_present' in s],[False,True])

    def test_granted_location_request_requires_fresh_evidence(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        page='<hierarchy><node package="com.example" text="修改地址" clickable="true"/></hierarchy>'
        plan={'requires':[{'action':'assert','value':'修改地址'}],
              'steps':[{'action':'tap','value':'修改地址'},
                       {'action':'assert_location_prompt','enabled':True}]}
        case={'id':'c','sheet':'S','row':1,'title':'定位','group':'手机 App','priority':'P0',
              'precondition':'','mobile':True,'steps':'修改地址','expected':'弹出定位申请','plan_text':json.dumps(plan)}
        for sequence,expected in ((2,'pass'),(1,'blocked')):
            with self.subTest(sequence=sequence):
                explorer=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
                explorer.app_package='com.example'
                explorer.route_reader=SimpleNamespace(read=lambda:'',
                    location_permission_request=Mock(side_effect=[('session',1,'granted'),('session',sequence,'granted')]))
                explorer.settled_source=Mock(return_value=page)
                explorer.tap=Mock()
                rows=case_runner.run(explorer,{'cases':[case]},
                    {'evidence_policy':'assertions','start_from_current':True},
                    lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
                self.assertEqual(rows[0]['result'],expected,rows)
                if expected=='pass':
                    self.assertEqual(rows[0]['steps'][-1]['permission_result'],'granted')

    def test_system_location_permission_precedes_app_ownership(self):
        permission='<hierarchy><node class="android.widget.Button" package="com.android.permissioncontroller" resource-id="com.android.permissioncontroller:id/permission_allow_foreground_only_button" text="使用应用时允许" clickable="true"/></hierarchy>'
        home='<hierarchy><node class="android.widget.Button" package="com.example" text="首页" clickable="true"/><node class="android.widget.Button" package="com.example" text="Ready" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None);e.app_package='com.example'
        current=[permission];taps=[]
        def tap(n):taps.append(n['label']);current[0]=home
        case={'id':'c','sheet':'S','row':1,'title':'Ready','group':'手机 App','priority':'P0','precondition':'','mobile':True,'steps':'Ready','expected':'Ready','plan_text':json.dumps({'steps':[{'action':'assert','value':'Ready'}]})}
        with patch.object(e,'settled_source',side_effect=lambda:current[0]),patch.object(e,'tap',side_effect=tap):
            r=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(taps[0],'使用应用时允许');self.assertEqual(r[0]['result'],'pass')

    def test_batch_does_not_repeat_reopen_when_last_reopen_found_no_entry(self):
        from unittest.mock import Mock
        explorer=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        explorer.app_package='com.example'
        explorer.call=Mock()
        explorer.settled_source=Mock(return_value='<hierarchy><node package="com.other" text="桌面"/></hierarchy>')
        plan={'steps':[{'action':'tap','value':'我的'},{'action':'assert','value':'Ready'}]}
        case={'id':'a','sheet':'S','row':1,'title':'入口','group':'手机 App','priority':'P0',
              'precondition':'','mobile':True,'steps':'我的','expected':'Ready','plan_text':json.dumps(plan)}
        rows=case_runner.run(explorer,{'cases':[case,{**case,'id':'b','row':2}]},{'evidence_policy':'assertions'},
                             lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual([r['result'] for r in rows],['blocked','blocked'])
        self.assertEqual(sum(c.args[1].endswith('/terminate_app') for c in explorer.call.call_args_list),1)
        self.assertIn('跳过重复重开',rows[1]['reason'])
    def test_observation_does_not_hide_wrong_foreground_app(self):
        from devicecheck.cases import excel_execution_policy
        xml='<hierarchy><node class="android.widget.Button" package="com.other" text="Ready" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None);e.app_package='com.example'
        plan={'execution_policy':excel_execution_policy.POLICY,'requires':[{'action':'assert','value':'Ready'}],'steps':[{'action':'assert','value':'Ready'}]}
        case={'id':'c','sheet':'S','row':1,'title':'Ready','group':'手机 App','priority':'P0','precondition':'','mobile':True,'steps':'Ready','expected':'Ready','plan_text':json.dumps(plan)}
        with patch.object(e,'settled_source',return_value=xml):
            result=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions','start_from_current':True},lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(result[0]['result'],'blocked');self.assertEqual(result[0]['status'],'执行受阻')

    def test_batch_reopens_app_when_foreground_is_lost(self):
        from unittest.mock import Mock
        foreign='<hierarchy><node package="com.other" text="桌面" clickable="true"/></hierarchy>'
        home='<hierarchy><node package="com.example" text="首页" clickable="true"/><node package="com.example" text="Ready" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        e.app_package='com.example'
        def call(method,path,data):
            if path.endswith('/activate_app'):
                e.settled_source.side_effect=[foreign,foreign,home,home,home,home]
        e.call=Mock(side_effect=call);e.settled_source=Mock(return_value=foreign)
        e.tap=Mock();e.back=Mock()
        case={'id':'c','sheet':'S','row':1,'title':'Ready','group':'手机 App','priority':'P0','precondition':'','mobile':True,'steps':'Ready','expected':'Ready',
              'plan_text':json.dumps({'steps':[{'action':'assert','value':'Ready'}]})}
        rows=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(rows[0]['result'],'pass')
        self.assertEqual([c.args[1].rsplit('/',1)[-1] for c in e.call.call_args_list],['terminate_app','activate_app'])
        e.back.assert_not_called()

    def test_cold_reopen_waits_for_case_entry_without_pressing_back(self):
        from unittest.mock import Mock
        foreign='<hierarchy><node package="com.other" text="桌面" clickable="true"/></hierarchy>'
        loading='<hierarchy><node package="com.example" text="启动中" clickable="true"/></hierarchy>'
        entry='<hierarchy><node package="com.example" text="我的" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        e.app_package='com.example';e.call=Mock();e.tap=Mock();e.back=Mock()
        e.settled_source=Mock(side_effect=[foreign,loading,loading,entry,entry,entry,entry,entry])
        plan={'steps':[{'action':'tap','value':'我的'},{'action':'assert','value':'我的'}]}
        case={'id':'c','sheet':'S','row':1,'title':'入口','group':'手机 App','priority':'P0','precondition':'',
              'mobile':True,'steps':'点击我的','expected':'显示我的','plan_text':json.dumps(plan)}
        rows=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(rows[0]['result'],'pass')
        e.back.assert_not_called()
        self.assertEqual([c.args[0]['label'] for c in e.tap.call_args_list],['我的'])

    def test_blank_case_start_reopens_before_executing_steps(self):
        from unittest.mock import Mock
        blank='<hierarchy><node package="com.example" class="android.view.View"/></hierarchy>'
        home='<hierarchy><node package="com.example" text="首页" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        e.app_package='com.example';e.call=Mock();e.tap=Mock();e.back=Mock()
        e.settled_source=Mock(side_effect=[blank,blank,home,home,home])
        case={'id':'c','sheet':'S','row':1,'title':'入口','group':'手机 App','priority':'P0','precondition':'',
              'mobile':True,'steps':'查看首页','expected':'显示首页',
              'plan_text':json.dumps({'steps':[{'action':'assert','value':'首页'}]})}
        rows=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,
                             lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(rows[0]['result'],'pass')
        self.assertEqual([c.args[1].rsplit('/',1)[-1] for c in e.call.call_args_list],
                         ['terminate_app','activate_app'])
        e.back.assert_not_called()

    def test_native_login_store_picker_uses_case_store_once(self):
        from unittest.mock import Mock
        picker=('<hierarchy><node package="com.example" content-desc="切换门店"/>'
                '<node package="com.example" content-desc="请选择您要登录的门店: "/>'
                '<node package="com.example" content-desc="503km" clickable="true"/>'
                '<node package="com.example" content-desc="492KM" clickable="true"/></hierarchy>')
        home='<hierarchy><node package="com.example" text="我的" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        e.app_package='com.example';e.tap=Mock();e.back=Mock()
        e.settled_source=Mock(side_effect=[picker,picker,home,home,home,home,home])
        e.route_reader=Mock()
        e.route_reader.read.side_effect=lambda: '/login' if e.settled_source.call_count<=2 else '/main'
        plan={'steps':[{'action':'tap','value':'我的'},{'action':'assert','value':'我的'}]}
        case={'id':'c','sheet':'S','row':1,'title':'入口','group':'手机 App','priority':'P0','precondition':'',
              'mobile':True,'steps':'点击我的','expected':'显示我的','test_data':'测试门店：492KM',
              'plan_text':json.dumps(plan)}
        rows=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(rows[0]['result'],'pass')
        self.assertEqual([c.args[0]['label'] for c in e.tap.call_args_list],['492KM','我的'])
        e.back.assert_not_called()

    def test_address_form_tap_reuses_previous_settled_tree_only_in_assertion_mode(self):
        from unittest.mock import Mock
        from devicecheck.webview import hybrid_webview
        source=('<hierarchy><node package="com.example" text="首页" clickable="true"/>'
                '<node package="com.example" class="android.webkit.WebView" text="地址"/></hierarchy>')
        case={'id':'c','sheet':'S','row':1,'title':'地址','group':'手机 App','priority':'P0','precondition':'',
              'mobile':True,'steps':'打开地址选择','expected':'输入框显示','plan_text':json.dumps({'steps':[
                  {'action':'web_assert','by':'css','value':'.store-address-edit'},
                  {'action':'web_tap','by':'css','value':'.store-address-edit__address-choice'}]})}
        counts={}
        for policy in ('assertions','screenshots'):
            e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
            e.app_package='com.example';e.tap=Mock();e.settled_source=Mock(return_value=source)
            with patch.object(hybrid_webview,'WebView') as factory:
                web=factory.return_value.__enter__.return_value
                web.perform.return_value={'matched':True}
                result=case_runner.run(e,{'cases':[case]},{'evidence_policy':policy},lambda _:None,
                                       lambda *a:'screenshot.jpg',lambda _:None,lambda:False,lambda _:None)
                self.assertEqual(result[0]['result'],'pass')
                self.assertEqual(bool(web.perform.call_args.args[0].get('require_address_editor')),policy=='assertions')
            counts[policy]=e.settled_source.call_count
        self.assertEqual(counts['screenshots']-counts['assertions'],1)

    def test_consecutive_h5_input_and_readback_share_a_context(self):
        from unittest.mock import Mock
        from devicecheck.webview import hybrid_webview
        home='<hierarchy><node package="com.example" text="首页" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        e.app_package='com.example';e.tap=Mock();e.settled_source=Mock(return_value=home)
        field={'by':'css','value':'input','text':'浦东'}
        steps=[{'action':'web_input',**field},{'action':'web_assert_input',**field},
               {'action':'assert','value':'首页'}]
        case={'id':'c','sheet':'S','row':1,'title':'输入并读回','group':'手机 App','priority':'P0','precondition':'',
              'mobile':True,'steps':'输入并读回','expected':'输入值一致','plan_text':json.dumps({'steps':steps})}
        capture=Mock(return_value=None)
        with patch.object(hybrid_webview,'WebView') as factory:
            context=factory.return_value
            web=context.__enter__.return_value
            web.form_page.return_value='form'
            web.perform.return_value={'matched':True}
            rows=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,capture,lambda _:None,lambda:False,lambda _:None)
            context.__enter__.assert_called_once()
            context.__exit__.assert_called_once()
            self.assertEqual([call.args[0]['action'] for call in web.perform.call_args_list],['web_input','web_assert_input'])
        self.assertEqual(rows[0]['result'],'pass')
        self.assertEqual(capture.call_count,2)

    def test_readonly_snapshot_is_reused_only_when_page_identity_matches(self):
        from unittest.mock import Mock
        from devicecheck.webview import hybrid_webview
        source=('<hierarchy><node package="com.example" text="首页" clickable="true"/>'
                '<node package="com.example" class="android.webkit.WebView" text="地址"/></hierarchy>')
        step={'action':'web_assert','by':'css','value':'.store-address-edit'}
        case={'id':'c','sheet':'S','row':1,'title':'同页断言','group':'手机 App','priority':'P0',
              'precondition':'','mobile':True,'steps':'检查地址','expected':'显示地址',
              'plan_text':json.dumps({'steps':[step,step]})}
        counts={}
        for next_page in ('form','other'):
            e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
            e.app_package='com.example'
            e.tap=Mock()
            e.source=Mock(return_value=source)
            e.settled_source=Mock(return_value=source)
            with patch.object(hybrid_webview,'WebView') as factory:
                web=factory.return_value.__enter__.return_value
                web.form_page.side_effect=[None,'form',next_page,next_page]
                web.perform.return_value={'matched':True}
                rows=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,
                                     lambda *a:None,lambda _:None,lambda:False,lambda _:None)
                self.assertEqual(rows[0]['result'],'pass',rows[0].get('reason'))
                self.assertEqual(web.perform.call_count,2)
            counts[next_page]=e.settled_source.call_count
        self.assertEqual(counts['other']-counts['form'],1)

    def test_confirmed_empty_store_blocks_next_address_case_without_repeating_search(self):
        from unittest.mock import Mock
        from devicecheck.stores import address_case_execution as address
        from devicecheck.webview import hybrid_webview
        source='<hierarchy><node package="com.example" text="首页" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        e.app_package='com.example'
        e.tap=Mock()
        e.settled_source=Mock(return_value=source)
        monitor=e.diagnostics_monitor=Mock()
        monitor.result={'api_events':[]}
        monitor.enabled.return_value=False
        monitor.sample_settled_source.side_effect=lambda read, **_:read()
        title='验证修改地址后地址与经纬度一并落库'
        plan=address.execution_plan({'title':title},None)
        case={'id':'c','sheet':'S','row':1,'title':title,'priority':'P0','precondition':'',
              'steps':'搜索并修改地址','expected':'地址落库','ready':True,'address_scenario':True,'plan':plan}
        def perform(step):
            if step['action']=='web_input':
                monitor.result['api_events'].append({'method':'POST','url':address.ADDRESS_API,
                    'params':{'body':{'storeName':step['text']}},'response_body':{'code':610000,'data':{'list':[]}}})
                return {'matched':True}
            raise hybrid_webview.DOMTargetMissing('没有门店卡片')
        with patch.object(case_runner,'preview',return_value={'cases':[case,{**case,'id':'d','row':2}]}), patch.object(hybrid_webview,'WebView') as factory:
            web=factory.return_value.__enter__.return_value
            web.perform.side_effect=perform
            rows=case_runner.run(e,{}, {'evidence_policy':'assertions'},lambda _:None,
                                 lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual([row['result'] for row in rows],['blocked','blocked'])
        self.assertIn('复用查询结果',rows[1]['reason'])
        self.assertEqual(sum(call.args[0]['action']=='web_input' for call in web.perform.call_args_list),1)

    def test_only_generated_map_suggestions_are_eligible_for_tap_grouping(self):
        from devicecheck.stores import address_case_execution as address
        plan=address.execution_plan({'title':address.MAP_DRAG_TITLE},{'steps':[
            {'action':'web_input','value':address.SEARCH_FIELD,'text':'测试门店'}]})
        taps=[s for s in plan['steps'] if s['action']=='web_tap']
        self.assertEqual([s for s in taps if case_runner.groupable_h5_step(s,True)],
                         [s for s in taps if 'lp-results' in s.get('value','')])
        self.assertFalse(any(case_runner.groupable_h5_step(s,False) for s in taps))

    def test_address_cases_use_original_named_stores_and_bounded_writes(self):
        from devicecheck.stores import address_case_execution as address
        for title, (store, location) in address.SOURCE_TARGETS.items():
            with self.subTest(title=title):
                row={'title':title,'mobile':True,'steps':'选点确认或查看历史','expected':'页面结果',
                     'ai_pending':'旧计划缺少数据'}
                plan,reason=case_runner.compile_case(row)
                self.assertFalse(reason)
                self.assertTrue(address.starts_at_address_list(plan))
                self.assertEqual(plan['steps'][2]['text'],store)
                self.assertEqual(sum(s['action']=='web_save' for s in plan['steps']),bool(location))
                if location:
                    self.assertIn(location,[s.get('text') for s in plan['steps']])
                else:
                    self.assertEqual(plan['steps'][-1]['value'],'.store-address-page__new-address')

    def test_address_save_variants_keep_scope_and_add_readback(self):
        from devicecheck.stores import address_case_execution as address
        from devicecheck.cases.excel_execution_policy import DISTANCE_DIALOG, POLICY, SEARCH_FIELD
        original={'execution_policy':POLICY,'steps':[{'action':'web_input','by':'css','value':SEARCH_FIELD,'text':'492KM'},
                                                      {'action':'web_observe','value':'旧计划'}]}
        for title in (address.FAR_TITLE,address.NO_COORDS_TITLE,address.SUGGESTION_TITLE):
            with self.subTest(title=title):
                row={'title':title,'mobile':True,'steps':'点确认更新' if title==address.FAR_TITLE else '点保存地址',
                     'expected':DISTANCE_DIALOG,'plan_text':json.dumps(original),'ai_incomplete':'缺少保存'}
                plan,reason=case_runner.compile_case(row)
                self.assertFalse(reason)
                self.assertEqual(plan['steps'][-2]['action'],'web_save')
                self.assertEqual(plan['steps'][-1]['action'],'web_observe')
                self.assertIn('492KM',plan['steps'][-1]['value'])
                if title==address.FAR_TITLE:
                    self.assertEqual(plan['steps'][-3]['required'],True)
                    self.assertIn('苏州市工业园区苏州中心',[s.get('text') for s in plan['steps']])

    def test_empty_store_classification_requires_latest_matching_success(self):
        from devicecheck.stores import address_case_execution as address
        event={'method':'POST','url':address.ADDRESS_API,'failed':False,'params':{'body':{'storeName':'Tokyo Store'}},
               'response_body':{'code':610000,'data':{'list':[]}}}
        self.assertTrue(address.store_query_was_empty([event],'Tokyo Store'))
        self.assertFalse(address.store_query_was_empty([event],'492KM'))
        self.assertFalse(address.store_query_was_empty([event,{**event,'failed':True}],'Tokyo Store'))

    def test_address_cancel_requires_dialog_and_never_saves(self):
        from devicecheck.stores import address_case_execution as address
        from devicecheck.cases.excel_execution_policy import POLICY, SEARCH_FIELD
        plan={'execution_policy':POLICY,'steps':[{'action':'web_input','by':'css','value':SEARCH_FIELD,'text':'测试门店'},
                                                  {'action':'web_observe','value':'计划观察'}]}
        row={'title':address.CANCEL_TITLE,'mobile':True,'steps':'弹窗点取消','expected':'页面结果',
             'plan_text':json.dumps(plan),'ai_incomplete':'旧计划不完整'}
        plan,reason=case_runner.compile_case(row)
        self.assertFalse(reason)
        self.assertFalse(any(s['action']=='web_save' for s in plan['steps']))
        dialog=next(s for s in plan['steps'] if s['action']=='web_address_confirm')
        self.assertEqual(dialog['distance_choice'],'cancel')
        self.assertTrue(dialog['required'])

    def test_webview_business_cancel_and_modal_barrier_are_not_auto_closed(self):
        for label in ('Dismiss','取消','Cancel'):
            xml='<hierarchy><node class="android.webkit.WebView" package="com.example"/><node class="android.view.View" package="com.example" text="'+label+'" clickable="true"/></hierarchy>'
            self.assertIsNone(popup_handler.close_target(automation.parse_ui(xml))[0])
        self.assertIsNone(popup_handler.close_target(automation.parse_ui('<hierarchy><node class="android.view.View" text="Dismiss" clickable="true"/></hierarchy>'))[0])
        xml='<hierarchy><node class="android.webkit.WebView"/><node class="android.app.Dialog"><node text="Dismiss" clickable="true"/></node></hierarchy>'
        self.assertIsNone(popup_handler.close_target(automation.parse_ui(xml))[0])

    def test_permission_ids_require_system_package(self):
        nodes=automation.parse_ui('<hierarchy><node class="android.widget.Button" package="com.example" resource-id="com.example:id/permission_allow_foreground_only_button" text="unknown" clickable="true"/></hierarchy>')
        self.assertIsNone(popup_handler.permission_target(nodes)[0])
        next(n for n in nodes if n['id'])['package']='com.android.permissioncontroller'
        self.assertIsNotNone(popup_handler.permission_target(nodes)[0])
    def test_parsed_suite_exports_all_rows_and_honest_results(self):
        cases=[{'id':str(i),'title':'用例'+str(i),'priority':'P0','steps':'填写地址','expected':'保存成功','precondition':'测试账号'} for i in range(3)]
        book={'ai':True,'content':json.dumps({'cases':cases}).encode(),'cases':cases,'sheets':[]}
        results=[{'id':'0','result':'review','status':'已记录，继续下一用例','reason':'定位权限阻塞','steps':[]},{'id':'1','result':'pass','status':'流程执行成功，有待复核项','reason':'已走完计划步骤',
                  'steps':[{'number':1,'action':'web_drag','status':'pass'},
                           {'number':2,'action':'web_observe','status':'review','review_reason':'核对落点坐标'}],
                  'review_items':[{'number':2,'target':'地图地址','reason':'核对落点坐标'}]}]
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'results.xlsx';case_workbook.export_results(book,results,p)
            with zipfile.ZipFile(p) as z:
                self.assertIsNone(z.testzip());root=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
                vals={c.get('r'):''.join(c.itertext()) for c in root.findall('.//m:c',case_workbook.NS)}
                self.assertEqual(vals['H5'],'待复核');self.assertEqual(vals['H6'],'通过');self.assertEqual(vals['H7'],'未执行');self.assertIn('定位权限',vals['J5'])
                self.assertIn('1 · OK · web_drag',vals['M6'])
                self.assertIn('2 · 待复核 · web_observe',vals['M6'])
                self.assertEqual(vals['N6'],'2 · 地图地址 · 核对落点坐标')
                self.assertEqual(vals['K5'],'0');self.assertEqual(root.find('m:autoFilter',case_workbook.NS).get('ref'),'A4:N7')

if __name__=='__main__':unittest.main()

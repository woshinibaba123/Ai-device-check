import json,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch,Mock
from devicecheck.cases import case_runner as runner
from devicecheck.ai import codebuddy_bridge as bridge
from devicecheck.auth import auth_case_setup
from tests.automation.test_automation import FakeDriver
from devicecheck.automation.automation import Explorer, LoginBlocked

class AuthCasesTests(unittest.TestCase):
    def test_generation_prompt_has_one_auth_policy(self):
        doc={'cases':[{'title':'登录页校验','expected':'仍在登录页','business_steps':[{'action':'输入密码','expected':'仍在登录页'}]}]}
        reply={'bindings':[{'case_id':1,'start_state':'login','steps':[{'business_step':1,'operations':[{'action':'input_local','by':'field','value':'password','text':'password'},{'action':'assert_route','value':'/login'}]}]}]}
        with patch.object(bridge,'ask',return_value=reply) as ask:
            bridge.generate({'outline':'匹配登录测试','binding_only':True,'strict_excel':True,'document':doc})
        prompt=ask.call_args.args[0]
        self.assertNotIn('自动登录另行配置，不生成密码输入',prompt)
        self.assertNotIn('通用操作不直接处理密码',prompt)
        self.assertIn('每条binding必须声明start_state',prompt)
        self.assertIn('input_local',prompt)
        self.assertIn('打开“国家或区域/数据中心/语言”选择器不是已选择值',prompt)

    def test_incomplete_config_is_partial_and_starts_before_login(self):
        from devicecheck.cases import excel_ai
        doc=bridge.business_document({'cases':[{'title':'中国数据中心账号密码登录成功','expected':'登录成功',
            'business_steps':[{'action':'首次启动，国家选择中国、数据中心选择中国、语言选择当前目标语言。','expected':'配置正确'}]}]})
        ops=[{'action':'assert_route','value':'/loginConfig'}]+[{'action':'tap','value':v} for v in ['国家或区域','数据中心','语言','下一步']]
        row=bridge.apply_bindings(doc,{'bindings':[{'case_id':1,'steps':[{'business_step':1,'operations':ops}]}]})['cases'][0]
        self.assertIsNone(row['plan'])
        self.assertEqual(row['business_steps'][0]['automation_status'],'partial')
        self.assertIn('缺少目标选项',row['blocked_reason'])
        self.assertIn('缺少选中值',row['blocked_reason'])
        self.assertEqual(excel_ai.partial_candidate(row)['start_state'],'login_config')

    def test_open_login_page_does_not_complete_login(self):
        step={'action':'启动App，完成中国数据中心与登录。'}
        issues=bridge.binding_coverage_issues(step,[{'action':'assert_route','value':'/login'}])
        self.assertTrue(any('缺少登录提交' in reason for reason in issues))
        self.assertEqual(bridge.infer_start_state({'title':'切换为中文简体','business_steps':[step]}),'login_config')

    def test_leading_auth_assertion_corrects_home_start(self):
        state=bridge.binding_start_state({'title':'配置核验'}, {'start_state':'home','steps':[{'business_step':1,'operations':[{'action':'assert_route','value':'/loginConfig'}]}]})
        self.assertEqual(state,'login_config')

    def test_credentials_require_auth_state_and_valid_slot(self):
        step={'action':'input_local','value':'密码','text':'password'}
        with self.assertRaises(ValueError):runner.validate_plan({'steps':[step]})
        for state in ('login','login_config'):
            self.assertEqual(runner.validate_plan({'start_state':state,'steps':[step,{'action':'assert_route','value':'/login'}]})['start_state'],state)
        with self.assertRaises(ValueError):runner.validate_plan({'start_state':'login','steps':[dict(step,text='token')]})
    def test_auth_input_clear_and_consent_without_exporting_page_or_secret(self):
        exp=Explorer(FakeDriver(),'s','Android',lambda x:None,lambda *x:None);exp.app_package='com.example'
        exp.route_reader=SimpleNamespace(read=lambda:'/login');exp.test_credentials={'password':'local-secret'}
        exp.prepare_test_case=Mock();capture=Mock(side_effect=AssertionError('不应导出登录页面'))
        xml='<hierarchy><node class="android.widget.EditText" package="com.example" text="密码" password="true"/><node package="com.example" text="同意并登录" clickable="true"/></hierarchy>'
        plan={'start_state':'login','steps':[{'action':'input_local','value':'密码','text':'password'},{'action':'clear','value':'密码'},{'action':'tap','value':'同意并登录'},{'action':'assert_route','value':'/login'}]}
        case={'id':'S:1','sheet':'S','row':1,'title':'密码测试','group':'App','priority':'P1','precondition':'','mobile':True,'steps':'明确操作','expected':'明确断言','plan_text':json.dumps(plan)}
        with patch.object(exp,'settled_source',return_value=xml),patch.object(exp,'find',return_value='field'),patch.object(exp,'type') as type_text,patch.object(exp,'call') as call,patch.object(exp,'tap') as tap:
            result=runner.run(exp,{'cases':[case]}, {},lambda x:None,capture,lambda x:None,lambda:False,lambda x:None)[0]
        self.assertEqual(result['result'],'pass',result)
        type_text.assert_called_once();self.assertEqual(type_text.call_args.args[1],'local-secret')
        self.assertTrue(any('/clear' in c.args[1] for c in call.call_args_list));tap.assert_called_once()
        capture.assert_not_called();self.assertNotIn('local-secret',json.dumps(result));self.assertEqual(result['screenshots'],[])
        exp.prepare_test_case.assert_called_once_with('login')
    def test_auth_mapping_retains_start_state(self):
        d=bridge.business_document({'cases':[{'title':'登录校验','expected':'登录页','business_steps':[{'action':'输入密码','expected':'仍为登录页'}]}]})
        r=bridge.apply_bindings(d,{'bindings':[{'case_id':1,'start_state':'login','steps':[{'business_step':1,'operations':[{'action':'input_local','value':'密码','text':'password'},{'action':'assert_route','value':'/login'}]}]}]})
        self.assertEqual(r['cases'][0]['plan']['start_state'],'login')
    def test_prepare_login_does_not_submit_and_home_authenticates_once(self):
        exp=SimpleNamespace(login=Mock(return_value={'status':'confirmed'}),switch_language=Mock());reset=Mock()
        auth_case_setup.install(exp,{'account':'a','password':'p'},reset,lambda x:None,lambda x:None)
        with patch('devicecheck.auth.login_flow.prepare') as prepare,patch('devicecheck.auth.login_flow.wait_post_login'),patch('devicecheck.auth.login_flow.dismiss_onboarding'):
            exp.prepare_test_case('login');reset.assert_called_once();prepare.assert_called_once();exp.login.assert_not_called()
            exp.prepare_test_case('home');exp.prepare_test_case('home');exp.login.assert_called_once()

    def test_installed_job_blocks_only_login_cases_and_preserves_app_data(self):
        import app

        def make_case(number, start_state, target):
            plan={'start_state':start_state,'requires':[{'action':'assert','value':target}],
                  'steps':[{'action':'assert','value':target}]}
            return {'id':f'S:{number}','sheet':'S','row':number,'title':target,
                    'module':'App','group':'App','priority':'P1','precondition':'','mobile':True,
                    'steps':'查看目标页面','expected':'显示目标控件','plan_text':json.dumps(plan)}

        auth=make_case(1,'login_config','首次启动配置')
        home=make_case(2,'home','首页')
        xml='<hierarchy><node class="android.widget.Button" package="com.example" text="首页" clickable="true"/></hierarchy>'
        for include_home in (True,False):
            with self.subTest(include_home=include_home), TemporaryDirectory() as tmp:
                job={'id':'installed-auth','status':'running','logs':[],'screenshots':[]}
                calls=[]

                def request(method,path,data=None):
                    calls.append((method,path))
                    if path=='/session':
                        return {'sessionId':'test','capabilities':{'appPackage':'com.example'}}
                    if path.endswith('/source'):
                        return xml

                book={'cases':[auth,home] if include_home else [auth],'path':'cases.xlsx','content':b'', 'sheets':[]}
                config={'platform':'Android','device':'fake','execution_mode':'installed',
                        'bundle':'com.example','test_mode':'cases','case_book':book,
                        'cases':{'start_from_current':True,'evidence_policy':'assertions'},
                        'login':{'enabled':False}}
                with patch.object(app,'ROOT',Path(tmp)),patch.dict(app.JOBS,{job['id']:job}), \
                     patch.object(app,'command',return_value={'ok':True,'output':''}) as command, \
                     patch.object(app,'request',side_effect=request),patch.object(app,'raw_request'), \
                     patch.object(app.hybrid_webview,'ensure_driver',return_value=None), \
                     patch('devicecheck.runtime.cancellation.Control.sleep'), \
                     patch.object(Explorer,'login',return_value={'status':'not_requested'}) as login:
                    app.run_job(job['id'],config)
                self.assertEqual(job['status'],'blocked',job['logs'])
                results=job['case_results']
                self.assertEqual([row['result'] for row in results],
                                 ['blocked','pass'] if include_home else ['blocked'])
                self.assertEqual(results[0]['steps'],[])
                self.assertEqual(results[0]['reason'],runner.ISOLATED_LOGIN_REQUIRED)
                self.assertEqual(login.call_count,int(include_home))
                self.assertFalse(any('/terminate_app' in url or '/activate_app' in url for _,url in calls))
                self.assertFalse(any('clear' in call.args[0] for call in command.call_args_list))

    def test_installed_job_runs_home_then_logs_out_through_the_app(self):
        import app

        def case(row, state, identifier):
            check={'action':'assert','by':'id','value':identifier}
            return {'id':f'S:{row}','sheet':'S','row':row,'title':identifier,
                    'module':'App','group':'App','priority':'P1','precondition':'','mobile':True,
                    'steps':'查看控件','expected':'控件可见',
                    'plan_text':json.dumps({'start_state':state,'requires':[check],'steps':[check]})}

        def button(identifier, text):
            return f'<node package="com.example" resource-id="{identifier}" text="{text}" clickable="true"/>'

        pages=[
            button('home-tab','首页')+button('mine-tab','我的'),
            button('mine-general-settings','通用设置'),
            button('','账号'),
            button('','退出账号')+button('','注销账号'),
            '<node package="com.example" text="是否退出账号？"/>'+button('','确认'),
            '<node package="com.example" class="android.widget.EditText" resource-id="login-account"/>'+
            button('login-switch-mode','验证码登录'),
        ]
        state={'page':0}
        clicked=[]

        def source(_):
            return '<hierarchy>'+pages[state['page']]+'</hierarchy>'

        def tap(_,node):
            clicked.append(node['id'] or node['label'])
            state['page']+=1

        def request(method,path,data=None):
            if path=='/session':
                return {'sessionId':'test','capabilities':{'appPackage':'com.example'}}
            if 'terminate_app' in path or 'activate_app' in path:
                self.fail('The recognized logout route needs no app restart')

        book={'cases':[case(1,'login','login-account'),case(2,'home','home-tab')],
              'path':'cases.xlsx','content':b'','sheets':[]}
        with TemporaryDirectory() as tmp:
            job={'id':'installed-logout','status':'running','logs':[],'screenshots':[]}
            config={'platform':'Android','device':'fake','execution_mode':'installed',
                    'bundle':'com.example','test_mode':'cases','case_book':book,
                    'cases':{'start_from_current':True,'evidence_policy':'assertions'},
                    'login':{'enabled':False}}
            with patch.object(app,'ROOT',Path(tmp)),patch.dict(app.JOBS,{job['id']:job}), \
                 patch.object(app,'command',return_value={'ok':True,'output':''}) as command, \
                 patch.object(app,'request',side_effect=request),patch.object(app,'raw_request'), \
                 patch.object(app.hybrid_webview,'ensure_driver',return_value=None), \
                 patch('devicecheck.runtime.cancellation.Control.sleep'),patch('devicecheck.auth.login_flow.dismiss_onboarding'), \
                 patch.object(Explorer,'settled_source',autospec=True,side_effect=source), \
                 patch.object(Explorer,'tap',autospec=True,side_effect=tap):
                app.run_job(job['id'],config)
        self.assertEqual(job['status'],'passed',job['logs'])
        self.assertEqual([(row['id'],row['result']) for row in job['case_results']],
                         [('S:2','pass'),('S:1','pass')])
        self.assertEqual(clicked,['mine-tab','mine-general-settings','账号','退出账号','确认'])
        self.assertFalse(any('clear' in call.args[0] for call in command.call_args_list))

    def test_dismiss_data_center_picker_before_config_without_selecting(self):
        picker='<hierarchy><node resource-id="login-data-center-option-2"/></hierarchy>'
        config='<hierarchy><node resource-id="login-config-confirm"/></hierarchy>'
        login=('<hierarchy><node class="android.widget.EditText" resource-id="login-account"/>'
               '<node resource-id="login-switch-mode"/></hierarchy>')
        explorer=SimpleNamespace(app_package='com.example',stopped=lambda:False,tap=Mock(),back=Mock(),
                                 settled_source=Mock(side_effect=[picker,picker,config,login]))
        auth_case_setup.open_login_by_logout(explorer,lambda _:None)
        self.assertEqual(explorer.back.call_count,2)
        explorer.tap.assert_not_called()

    def test_installed_login_page_is_reused_without_touching_session(self):
        explorer=SimpleNamespace(app_package='com.example',stopped=lambda:False,tap=Mock(),call=Mock())
        explorer.settled_source=Mock(return_value=(
            '<hierarchy><node package="com.example" class="android.widget.EditText" resource-id="login-account"/>'
            '<node package="com.example" resource-id="login-switch-mode"/></hierarchy>'))
        auth_case_setup.open_login_by_logout(explorer,lambda _:None)
        explorer.tap.assert_not_called()
        explorer.call.assert_not_called()

    def test_empty_login_surface_reopens_once_then_logs_out(self):
        blank='<hierarchy><node package="com.example" class="android.view.View"/></hierarchy>'
        def page(*ids):
            return '<hierarchy>'+''.join('<node package="com.example" resource-id="'+key+'"/>' for key in ids)+'</hierarchy>'
        login='<hierarchy><node package="com.example" class="android.widget.EditText" resource-id="login-account"/><node package="com.example" resource-id="login-switch-mode"/></hierarchy>'
        e=SimpleNamespace(app_package='com.example',platform='Android',base='/session/test',
                          stopped=lambda:False,call=Mock(),log=Mock(),tap=Mock(),back=Mock())
        e.settled_source=Mock(side_effect=[blank,page('mine-tab'),page('mine-general-settings'),
                              page('settings-account-management'),page('account-logout'),login])
        auth_case_setup.open_login_by_logout(e,lambda _:None)
        self.assertEqual([c.args[1].split('/')[-1] for c in e.call.call_args_list],
                         ['terminate_app','activate_app'])
        self.assertEqual([c.args[0]['id'] for c in e.tap.call_args_list],
                         ['mine-tab','mine-general-settings','settings-account-management','account-logout'])
        e.call.reset_mock()
        e.settled_source=Mock(return_value=blank)
        with self.assertRaises(auth_case_setup.LoginPageRecoveryBlocked):
            auth_case_setup.open_login_by_logout(e,lambda _:None)
        self.assertEqual(e.call.call_count,2)
        self.assertEqual(e.settled_source.call_count,3)

    def test_unrecognized_login_start_reports_page_without_reopening_app(self):
        explorer=SimpleNamespace(app_package='com.example',stopped=lambda:False,
                                 tap=Mock(),back=Mock(),call=Mock())
        explorer.settled_source=Mock(return_value=(
            '<hierarchy><node package="com.example" resource-id="unknown-page"/></hierarchy>'))
        with self.assertRaisesRegex(LoginBlocked,'当前页面控件：unknown-page'):
            auth_case_setup.open_login_by_logout(explorer,lambda _:None)
        explorer.call.assert_not_called()
        explorer.back.assert_not_called()

    def test_report_webview_returns_before_logout(self):
        explorer=SimpleNamespace(app_package='com.example',stopped=lambda:False,
                                 tap=Mock(),back=Mock(),call=Mock())
        explorer.settled_source=Mock(side_effect=[
            '<hierarchy><node package="com.example" class="android.webkit.WebView" resource-id="report"/></hierarchy>',
            '<hierarchy><node package="com.example" resource-id="mine-tab"/></hierarchy>',
            '<hierarchy><node package="com.example" resource-id="account-logout"/></hierarchy>',
            '<hierarchy><node package="com.example" class="android.widget.EditText" resource-id="login-account"/>'
            '<node package="com.example" resource-id="login-switch-mode"/></hierarchy>',
        ])
        auth_case_setup.open_login_by_logout(explorer,lambda _:None)
        explorer.back.assert_called_once()
        self.assertEqual([call.args[0]['id'] for call in explorer.tap.call_args_list],
                         ['mine-tab','account-logout'])
        explorer.call.assert_not_called()

    def test_login_recovery_rechecks_only_when_page_changes(self):
        explorer=SimpleNamespace(app_package='com.example',stopped=lambda:False,
                                 secrets=[],tap=Mock(),back=Mock(),call=Mock())
        explorer.settled_source=Mock(return_value=(
            '<hierarchy><node package="com.example" resource-id="unknown-page"/></hierarchy>'))
        auth_case_setup.install_app_logout(explorer,{},lambda _:None,lambda _:None)
        with self.assertRaises(auth_case_setup.LoginPageRecoveryBlocked):
            explorer.prepare_test_case('login')
        reads=explorer.settled_source.call_count
        with self.assertRaises(auth_case_setup.ModuleLoginAlreadyBlocked):
            explorer.prepare_test_case('login')
        self.assertEqual(explorer.settled_source.call_count,reads+1)
        explorer.settled_source.return_value=(
            '<hierarchy><node package="com.example" class="android.widget.EditText" resource-id="login-account"/>'
            '<node package="com.example" resource-id="login-switch-mode"/></hierarchy>')
        explorer.prepare_test_case('login')
        explorer.call.assert_not_called()

    def test_installed_login_setup_backs_out_of_known_auth_subpage(self):
        explorer=SimpleNamespace(app_package='com.example',stopped=lambda:False,
                                 tap=Mock(),back=Mock(),call=Mock())
        explorer.settled_source=Mock(side_effect=[
            '<hierarchy><node package="com.example" resource-id="staff-login-next"/></hierarchy>',
            '<hierarchy><node package="com.example" class="android.widget.EditText" resource-id="login-account"/>'
            '<node package="com.example" resource-id="login-switch-mode"/></hierarchy>',
        ])
        auth_case_setup.open_login_by_logout(explorer,lambda _:None)
        explorer.back.assert_called_once()
        explorer.call.assert_not_called()

class RuntimeFieldTests(unittest.TestCase):
    def test_ambiguous_fields_are_blocked_and_password_role_requires_secure(self):
        from devicecheck.automation import automation
        nodes=automation.parse_ui('<hierarchy><node class="android.widget.EditText" text="账号"/><node class="android.widget.EditText" text="验证码"/></hierarchy>')
        with self.assertRaises(runner.CaseBlocked):runner.find_node(nodes,{'action':'clear','by':'field','value':'search'})
        with self.assertRaises(runner.CaseBlocked):runner.find_node(nodes,{'action':'input_local','by':'field','value':'password'})
        with self.assertRaises(ValueError):runner.validate_plan({'steps':[{'action':'clear','by':'field','value':'account'},{'action':'assert','value':'账号'}]})
    def test_unique_search_field_can_clear_without_static_xpath(self):
        from devicecheck.automation import automation
        nodes=automation.parse_ui('<hierarchy><node class="android.widget.EditText" text="Search"/></hierarchy>')
        self.assertEqual(runner.find_node(nodes,{'action':'clear','by':'field','value':'search'})['label'],'Search')

class TapMatchingTests(unittest.TestCase):
    def test_tap_matches_merged_row_labels_and_clickable_ancestors(self):
        from devicecheck.automation import automation
        # 合并行标签：parse_ui 把无标签可点击容器的子文字合并为 'A · B'，tap 需按分段匹配。
        merged=automation.parse_ui('<hierarchy><node class="android.widget.LinearLayout" clickable="true"><node class="android.widget.TextView" text="国家或区域"/><node class="android.widget.TextView" text="请选择"/></node></hierarchy>')
        self.assertIsNotNone(runner.find_node(merged,{'action':'tap','value':'国家或区域'}))
        self.assertIsNotNone(runner.find_node(merged,{'action':'tap','value':'请选择'}))
        # 容器已有自身标签时子文字不合并；tap 应回退到最近的可点击祖先。
        split=automation.parse_ui('<hierarchy><node class="android.widget.LinearLayout" clickable="true" content-desc="row_card"><node class="android.widget.TextView" text="国家或区域"/><node class="android.widget.TextView" text="请选择"/></node></hierarchy>')
        self.assertIsNotNone(runner.find_node(split,{'action':'tap','value':'国家或区域'}))
        # 多个候选祖先仍未唯一时必须受阻，不得猜测点击。
        ambiguous=automation.parse_ui('<hierarchy><node class="android.widget.LinearLayout" clickable="true" content-desc="a"><node class="android.widget.TextView" text="请选择"/></node><node class="android.widget.LinearLayout" clickable="true" content-desc="b"><node class="android.widget.TextView" text="请选择"/></node></hierarchy>')
        with self.assertRaises(runner.CaseBlocked):runner.find_node(ambiguous,{'action':'tap','value':'请选择'})
        # 断言匹配不受可点击限制影响。
        self.assertEqual(runner.find_node(split,{'action':'assert','value':'请选择'})['label'],'请选择')

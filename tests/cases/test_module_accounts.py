"""按模块分配测试账号：分配排序、登录钩子切换与配置校验。"""
import unittest
from unittest.mock import Mock,patch

from devicecheck.cases import case_runner
from devicecheck.auth import auth_case_setup
from devicecheck.auth import login_flow
from devicecheck.automation import automation
import app
from devicecheck.auth import login_credential_store


def case(cid,module,start='home'):
    return {'id':cid,'sheet':'S','row':1,'title':cid,'group':'g','priority':'P1','precondition':'',
            'steps':'点击','expected':'可见','module':module,
            'plan':{'start_state':start,'requires':[],'steps':[{'action':'assert','value':'首页'}]},
            'ready':True,'reason':'','partial_reason':'','address_scenario':False,'test_data':''}


class AssignModuleAccountsTests(unittest.TestCase):
    def test_attaches_account_per_module(self):
        cases=[case('a','登录'),case('b','门店信息管理'),case('c','')]
        case_runner.assign_module_accounts(cases,{'登录':'alpha','门店信息管理':'beta'})
        self.assertEqual([c.get('login_account') for c in cases],['alpha','beta',None])

    def test_invalid_mapping_is_ignored(self):
        cases=[case('a','登录')]
        case_runner.assign_module_accounts(cases,'bad')
        self.assertNotIn('login_account',cases[0])
        case_runner.assign_module_accounts(cases,{'登录':123})
        self.assertNotIn('login_account',cases[0])


class ModuleAccountRunOrderTests(unittest.TestCase):
    def test_preview_keeps_module_for_account_mapping(self):
        book={'cases':[dict(case('a','登录'),mobile=True),dict(case('b',''),mobile=True)]}
        rows=case_runner.preview(book,{})['cases']
        self.assertEqual([r['module'] for r in rows],['登录','未分类'])

    def test_runs_modules_in_display_order_even_when_account_reappears(self):
        page='<hierarchy><node package="com.example" text="首页" clickable="true"/><node package="com.example" text="x"/></hierarchy>'
        explorer=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        explorer.app_package='com.example'
        explorer.secrets=[]
        explorer.settled_source=Mock(return_value=page)
        explorer.tap=Mock()
        explorer.prepare_test_case=Mock()
        rows=[case('a1','门店管理'),case('b','店员'),case('a2','门店管理'),case('c','广告')]
        with patch.object(case_runner,'preview',return_value={'cases':rows}):
            results=case_runner.run(explorer,{},{
                'module_accounts':{'门店管理':'alpha','店员':'beta','广告':'alpha'},
                'evidence_policy':'assertions'},lambda _:None,lambda *a:None,
                lambda _:None,lambda:False,lambda _:None)
        self.assertEqual([r['id'] for r in results],['a1','a2','b','c'])
        self.assertTrue(all(item['result']=='pass' for item in results),results)
        explorer.prepare_test_case.assert_not_called()

    def run_entry_case(self, steps, *, signed_out=False):
        def page(labels):
            return '<hierarchy>'+''.join(
                f'<node package="com.example" text="{label}" clickable="true"/>' for label in labels
            )+'</hierarchy>'

        explorer=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
        explorer.app_package='com.example'
        explorer.secrets=[]
        labels=['首页','我的','修改门店名称']
        login_page=('<hierarchy><node package="com.example" class="android.widget.EditText" '
                    'resource-id="login-account"/><node package="com.example" text="登录"/></hierarchy>')
        explorer.tap=Mock()
        explorer.prepare_test_case=Mock(side_effect=lambda *_:labels.append('门店地址管理'))
        explorer.settled_source=Mock(side_effect=lambda:(
            login_page if signed_out and not explorer.prepare_test_case.called else page(labels)))
        row=case('entry','门店管理')
        row['plan']['steps']=steps
        with patch.object(case_runner,'preview',return_value={'cases':[row]}):
            results=case_runner.run(explorer,{},{
                'module_accounts':{'门店管理':'alpha'},'evidence_policy':'assertions'},
                lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        return explorer,results

    def test_missing_entry_checks_current_navigation_before_switching_once(self):
        explorer,results=self.run_entry_case([
            {'action':'tap','value':'我的'},{'action':'tap','value':'门店地址管理'}])
        explorer.prepare_test_case.assert_called_once_with('home','alpha')
        self.assertEqual([item.args[0]['label'] for item in explorer.tap.call_args_list],
                         ['我的','我的','门店地址管理'])
        self.assertEqual([item['result'] for item in results],['pass'])

    def test_signed_out_screen_uses_linked_account_before_business_actions(self):
        explorer,results=self.run_entry_case(
            [{'action':'tap','value':'门店地址管理'}],signed_out=True)
        explorer.prepare_test_case.assert_called_once_with('home','alpha')
        self.assertEqual([item['result'] for item in results],['pass'])

    def test_missing_control_after_business_action_does_not_replay(self):
        explorer,results=self.run_entry_case([
            {'action':'tap','value':'修改门店名称'},{'action':'tap','value':'门店地址管理'}])
        explorer.prepare_test_case.assert_not_called()
        self.assertEqual([item.args[0]['label'] for item in explorer.tap.call_args_list],['首页','修改门店名称'])
        self.assertEqual([item['result'] for item in results],['fail'])


class AppLogoutAccountSwitchTests(unittest.TestCase):
    def setUp(self):
        wait=patch.object(login_flow,'wait_post_login',Mock())
        dismiss=patch.object(login_flow,'dismiss_onboarding',Mock())
        logout=patch.object(auth_case_setup,'open_login_by_logout',Mock())
        for item in (wait,dismiss,logout):item.start();self.addCleanup(item.stop)

    def explorer(self):
        explorer=Mock()
        explorer.app_package='com.example'
        explorer.secrets=[]
        explorer.stopped.return_value=False
        explorer.source.return_value='<hierarchy><node package="com.example" text="首页"/></hierarchy>'
        return explorer

    def test_first_home_case_logs_in_with_assigned_account(self):
        explorer=self.explorer()
        login={'account':'default','password':'p0'}
        accounts={'alpha':{'account':'alpha','password':'p1'}}
        explorer.login.side_effect=lambda cfg:{'status':'confirmed','account':cfg['account']}
        auth_case_setup.install_app_logout(explorer,login,lambda _:None,lambda *_:None,None,accounts)
        explorer.prepare_test_case('home','alpha')
        self.assertEqual(explorer.login.call_args.args[0]['account'],'alpha')
        self.assertEqual(explorer.test_credentials['account'],'alpha')

    def test_switching_account_logs_out_via_app_first(self):
        explorer=self.explorer()
        login={'account':'default','password':'p0'}
        accounts={'alpha':{'account':'alpha','password':'p1'},'beta':{'account':'beta','password':'p2'}}
        explorer.login.side_effect=lambda cfg:{'status':'confirmed','account':cfg['account']}
        auth_case_setup.install_app_logout(explorer,login,lambda _:None,lambda *_:None,None,accounts)
        prepare=explorer.prepare_test_case
        self.assertFalse(prepare.account_confirmed('alpha'))
        prepare('home','alpha')
        self.assertTrue(prepare.account_confirmed('alpha'))
        self.assertFalse(prepare.account_confirmed('beta'))
        prepare('home','alpha')          # 同账号：不再登录
        self.assertEqual(explorer.login.call_count,1)
        prepare('home','beta')           # 换账号：退出登录 + 重新登录
        self.assertEqual(explorer.login.call_count,2)
        self.assertEqual(explorer.login.call_args.args[0]['account'],'beta')
        self.assertEqual(auth_case_setup.open_login_by_logout.call_count,2)
        self.assertTrue(prepare.account_confirmed('beta'))
        prepare.invalidate()
        self.assertFalse(prepare.account_confirmed('beta'))

    def test_existing_session_is_not_accepted_as_selected_account(self):
        explorer=self.explorer()
        login={'account':'default','password':'p0'}
        explorer.login.return_value={'status':'confirmed','confirmation':'existing_session_ui'}
        auth_case_setup.install_app_logout(explorer,login,lambda _:None,lambda *_:None,
                                           accounts={'alpha':{'account':'alpha','password':'p1'}})
        with self.assertRaisesRegex(automation.LoginBlocked,'未确认模块账号'):
            explorer.prepare_test_case('home','alpha')

    def test_switching_back_to_default_logs_out_and_uses_default_credentials(self):
        explorer=self.explorer()
        login={'account':'default','password':'p0'}
        explorer.login.return_value={'status':'confirmed'}
        auth_case_setup.install_app_logout(explorer,login,lambda _:None,lambda *_:None,
                                           accounts={'alpha':{'account':'alpha','password':'p1'}})
        explorer.prepare_test_case('home','alpha')
        explorer.prepare_test_case('home')
        self.assertEqual([c.args[0]['account'] for c in explorer.login.call_args_list],['alpha','default'])
        self.assertEqual(auth_case_setup.open_login_by_logout.call_count,2)

    def test_unmapped_account_keeps_single_login_behavior(self):
        explorer=self.explorer()
        login={'account':'default','password':'p0'}
        explorer.login.return_value={'status':'confirmed'}
        auth_case_setup.install_app_logout(explorer,login,lambda _:None,lambda *_:None,None,None)
        explorer.prepare_test_case('home')
        explorer.prepare_test_case('home')
        self.assertEqual(explorer.login.call_count,1)

    def test_failed_account_is_attempted_once_and_other_account_can_continue(self):
        explorer=self.explorer()
        explorer.secrets=[]
        explorer.login.side_effect=[automation.LoginBlocked('没有找到账号输入框'),{'status':'confirmed'}]
        configs={account:{'account':account,'password':'test'} for account in ('alpha','beta')}
        auth_case_setup.install_app_logout(explorer,configs['alpha'],lambda _:None,lambda *_:None,accounts=configs)
        with self.assertRaises(automation.LoginBlocked):
            explorer.prepare_test_case('home','alpha')
        with self.assertRaises(auth_case_setup.ModuleLoginAlreadyBlocked):
            explorer.prepare_test_case('home','alpha')
        explorer.prepare_test_case('home','beta')
        self.assertEqual([c.args[0]['account'] for c in explorer.login.call_args_list],['alpha','beta'])

    def test_source_install_switches_account_through_app_without_reset(self):
        explorer=self.explorer()
        login={'account':'default','password':'p0'}
        accounts={'alpha':{'account':'alpha','password':'p1'}}
        explorer.login.return_value={'status':'confirmed'}
        reset=Mock()
        auth_case_setup.install(explorer,login,reset,lambda _:None,lambda *_:None,None,accounts)
        explorer.prepare_test_case('home')      # 默认账号先登录
        self.assertEqual(explorer.login.call_args.args[0]['account'],'default')
        explorer.prepare_test_case('home','alpha')
        reset.assert_not_called()
        self.assertEqual(auth_case_setup.open_login_by_logout.call_count,2)
        self.assertEqual(explorer.login.call_args.args[0]['account'],'alpha')


class ResolveModuleAccountsTests(unittest.TestCase):
    def login(self):
        return {'enabled':True,'account':'default','password':'p0','flow':'keenon_china'}

    def test_requires_login_enabled(self):
        with self.assertRaises(ValueError) as caught:
            app.resolve_module_accounts({'enabled':False},{'登录':'alpha'})
        self.assertIn('启用自动登录',str(caught.exception))

    def test_rejects_invalid_mapping(self):
        with self.assertRaises(ValueError):
            app.resolve_module_accounts(self.login(),{'登录':' '})
        with self.assertRaises(ValueError):
            app.resolve_module_accounts(self.login(),{123:'alpha'})

    def test_selected_default_account_is_still_verified(self):
        self.assertEqual(app.resolve_module_accounts(self.login(),{'登录':'default'}),{'default':self.login()})

    def test_missing_keychain_password_fails_loudly(self):
        with patch.object(login_credential_store,'read',return_value=''):
            with self.assertRaises(ValueError) as caught:
                app.resolve_module_accounts(self.login(),{'登录':'alpha'})
        self.assertIn('尚未保存密码',str(caught.exception))

    def test_resolves_password_from_keychain_without_leaking_default(self):
        with patch.object(login_credential_store,'read',return_value='p1') as read:
            accounts=app.resolve_module_accounts(self.login(),{'登录':'alpha'})
        read.assert_called_once_with('alpha')
        self.assertEqual(accounts['alpha']['account'],'alpha')
        self.assertEqual(accounts['alpha']['password'],'p1')
        self.assertEqual(accounts['alpha']['flow'],'keenon_china')


if __name__=='__main__':unittest.main()

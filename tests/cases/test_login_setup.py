import json
import unittest
from unittest.mock import Mock
from devicecheck.automation import automation
from devicecheck.cases import case_runner
from devicecheck.cases.login_setup import prepare_plan, EMPTY_ACCOUNT


class LoginSetup(unittest.TestCase):
    def test_initial_mode_only(self):
        code=dict(action='assert',by='id',value='login-verification-code')
        account=dict(action='assert',by='id',value='login-account')
        tap=dict(action='tap',by='id',value='login-switch-mode')
        case=dict(precondition='【1】存在全院账号\n【2】APP 处于验证码登录模式',steps='输入全院账号')
        plan=dict(start_state='login',requires=[],steps=[account,code,tap,code])
        prepared=prepare_plan(plan,case)
        self.assertEqual(prepared['requires'],[code])
        self.assertEqual(prepared['steps'],plan['steps'])
        self.assertEqual(prepare_plan(prepared,case),prepared)
        self.assertEqual(prepare_plan(dict(plan,steps=[tap,code]),case)['requires'],[])
        self.assertEqual(prepare_plan(plan,dict(case,precondition='已输入全院账号，当前为验证码登录'))['requires'],[])

    def test_account_clear_is_verified_and_never_repairs_business_results(self):
        for instruction,works,calls,status in [
                ('【1】不输入账号\n【2】点击登录方式切换',True,1,'pass'),
                ('不输入账号',False,1,'前置条件不满足'),
                ('检查账号是否自动清空',True,0,'断言失败')]:
            e=automation.Explorer(Mock(),'s','Android',lambda _:None,Mock())
            e.prepare_test_case=Mock()
            e.find=Mock(return_value='account')
            e.call=Mock()
            def source():
                value='' if works and e.call.called else 'saved'
                return f'<hierarchy><node class="android.widget.EditText" resource-id="login-account" text="{value}"/></hierarchy>'
            e.source=e.settled_source=source
            plan=dict(start_state='login',steps=[EMPTY_ACCOUNT])
            case=dict(id='S:2',sheet='S',row=2,title='登录',group='手机 App',priority='P0',
                      precondition='',mobile=True,steps=instruction,expected='账号为空',plan_text=json.dumps(plan))
            row=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,
                                lambda *a:None,lambda _:None,lambda:False,lambda _:None)[0]
            self.assertEqual(e.call.call_count,calls,row)
            self.assertEqual(row['result'] if status=='pass' else row['status'],status,row)

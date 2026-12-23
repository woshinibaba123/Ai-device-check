import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

import app
from devicecheck.auth import auth_case_setup
from devicecheck.automation import automation
from devicecheck.cases import case_runner
from devicecheck.cases import case_outcomes
from devicecheck.cases import case_workbook
from devicecheck.auth import login_flow


def record(identifier,plan):
    return dict(id=identifier,sheet='S',row=1,title='测试',group='App',priority='P1',
                precondition='',mobile=True,steps='执行',expected='核对',plan_text=json.dumps(plan))


class RecoveryTests(unittest.TestCase):
    def test_stalled_login_not_polled_twelve_times(self):
        explorer=SimpleNamespace(app_package='app',stopped=lambda:False,
            settled_source=Mock(return_value='<hierarchy><node package="app"/></hierarchy>'))
        with self.assertRaises(auth_case_setup.LoginPageRecoveryBlocked):
            auth_case_setup.open_login_by_logout(explorer,lambda _:None)
        self.assertEqual(explorer.settled_source.call_count,3)

    def test_login_error_must_be_new_and_from_login(self):
        command=Mock(side_effect=[dict(ok=True,output=x) for x in
            ('321','1000.010','1000.009 login 用户名或密码错误','1000.020 unrelated 账号不存在',
             '1000.033 login 用户名或密码错误 secret')])
        read=login_flow.login_rejection_reader(SimpleNamespace(platform='Android',adb='adb',
            device='phone',bundle='com.example',command=command))
        self.assertIsNone(read())
        self.assertIsNone(read())
        self.assertEqual(read(),'用户名或密码错误')
        self.assertIn('--pid=321',command.call_args.args[0])

    def test_registration_reopens_once_and_next_case_runs(self):
        e=automation.Explorer(Mock(),'s','Android',Mock(),Mock())
        e.app_package='com.example'
        e.prepare_test_case=Mock()
        e.settled_source=Mock(return_value='<hierarchy><node package="com.example" text="登录"/></hierarchy>')
        cases=[record('first',dict(start_state='login',steps=[dict(action='advance_registration_machine')])),
               record('second',dict(start_state='login',steps=[dict(action='assert',value='登录')]))]
        progress=[]
        with patch.object(case_runner.hybrid_webview,'WebView') as factory:
            web=factory.return_value.__enter__.return_value
            web.js.side_effect=['machine','feedback:该机器人尚未分配归属']
            rows=case_runner.run(e,{'cases':cases},{'evidence_policy':'assertions'},Mock(),Mock(),
                                 lambda rows:progress.append(len(rows)),lambda:False,Mock())
            web.perform.assert_called_once()
        self.assertEqual([r['status'] for r in rows],['数据不足','已执行'],rows)
        self.assertEqual(progress,[1,2])
        self.assertEqual([x.args[1].split('/')[-1] for x in e.call.call_args_list],
                         ['terminate_app','activate_app'])

    def test_no_plan_progress_per_row(self):
        cases=[dict(record(str(i),{}),plan_text='',ai_pending='请在云端用例库配置本机目标门店/设备后再运行') for i in range(4)]
        counts=[]
        rows=case_runner.run(None,{'cases':cases},{},Mock(),Mock(),
                             lambda rows:counts.append(len(rows)),lambda:False,Mock())
        self.assertEqual(counts,[1,2,3,4])
        self.assertEqual([r['status'] for r in rows],['数据不足']*4)

    def test_categories_are_exclusive(self):
        rows=[dict(result='fail',status=status,reason=reason) for status,reason in [
            ('执行受阻','请在测试数据中填写唯一的机器人生产编号'),
            ('执行受阻',case_outcomes.PARTIAL+'：需要观察'),
            ('断言失败','未找到预期文字：账号不存在')]]
        for row in rows:case_outcomes.classify(row)
        counts=app.job_summary({'case_results':rows})['case_counts']
        self.assertEqual([counts[k] for k in ('data_missing','incomplete','assertions','blocked')],[1,1,1,0])
        self.assertEqual([case_workbook.result_label(r) for r in rows],['数据不足','步骤不完整','断言失败'])
        self.assertEqual([r['result'] for r in rows],['blocked','blocked','fail'])

    def test_account_order_checked_on_same_snapshot(self):
        keys=['settings-account-management','account-logout','account-change-password','account-delete']
        plan={'requires':[{'action':'assert','value':'首页'}],
              'steps':[dict(action='tap' if not i else 'assert',by='id',value=k) for i,k in enumerate(keys)]}
        case=record('account',plan)
        case.update(title='验证退出登录移至账号管理页面且注销账号在修改密码下面',ai_incomplete='仍需核对上下位置')
        for y,expected in [(80,'pass'),(10,'fail')]:
            e=automation.Explorer(Mock(),'s','Android',Mock(),Mock())
            e.app_package='com.example'
            e.tap=Mock()
            xml=''.join(f'<node package="com.example" clickable="true" resource-id="{k}" bounds="[0,{t}][30,{t+8}]"/>' for k,t in zip(keys,[0,20,40,y]))
            e.settled_source=Mock(return_value='<hierarchy><node package="com.example" text="首页"/>'+xml+'</hierarchy>')
            rows=case_runner.run(e,{'cases':[case]},{'start_from_current':True,'evidence_policy':'assertions'},
                                 Mock(),Mock(),Mock(),lambda:False,Mock())
            self.assertEqual(rows[0]['result'],expected,rows)
            if expected=='fail':self.assertEqual(rows[0]['status'],'断言失败')

    def test_static_unusable_tree_fast_exit_only_during_recovery(self):
        from devicecheck.runtime import runtime_metrics
        e=automation.Explorer(Mock(),'s','Android',Mock(),Mock())
        e.wait_for_read=Mock()
        blank='<hierarchy><node package="com.example" text="注册"/></hierarchy>'
        ready='<hierarchy><node package="com.example" text="首页" clickable="true"/></hierarchy>'
        for phase,expected in [('case_start_recovery',blank),('before_step',ready)]:
            token=runtime_metrics.settled_source_reason.set(phase)
            try:
                e.source=Mock(side_effect=[blank]*5+[ready]*3)
                self.assertEqual(e.settled_source(),expected)
                self.assertEqual(e.source.call_count,5 if expected==blank else 8)
            finally:runtime_metrics.settled_source_reason.reset(token)

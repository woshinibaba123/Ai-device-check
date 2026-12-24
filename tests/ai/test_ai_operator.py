import json
import unittest
from unittest.mock import patch
from devicecheck.ai import ai_operator as op
from devicecheck.runtime import cancellation


def node(label='消息', path='/root/button[1]', **kwargs):
    return dict(dict(path=path, enabled=True, kind='Button', label=label, hint='', id='', editable=False, secure=False, clickable=True, scrollable=False, package='app.test', bounds='', value='', checked=False, selected=False), **kwargs)


class Device:
    platform='Android'
    app_package='app.test'
    base='/session/test'
    secrets=['credential-secret']
    def __init__(self):
        self.calls=[]
        self.captures=[]
        self.logs=[]
        self.nodes=[node()]
        self.stop=False
    def source(self):return '<root/>'
    def stopped(self):return self.stop
    def capture(self,*args):self.captures.append(args)
    def log(self,text):self.logs.append(text)
    def find(self,selector):self.calls.append(('find',selector));return 'element'
    def call(self,*args):self.calls.append(args)
    def back(self,nodes):self.calls.append(('back',))
    def scroll(self):self.calls.append(('scroll',))


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.e=Device()
        self.cfg=dict(goal='进入消息',checkpoints=['消息'],share_page=True,max_actions=5,seconds=30,data={'搜索':'local-only-value'},fast_mode=False)
        self.parser=patch.object(op.automation,'parse_ui',side_effect=lambda s:self.e.nodes)
        self.parser.start()
        self.sleeper=patch.object(op.cancellation.Control,'sleep')
        self.sleeper.start()
    def tearDown(self):self.parser.stop();self.sleeper.stop()
    def run_with(self,decisions):
        responses=iter(decisions)
        return op.run(self.e,self.cfg,ask=lambda *a,**kw:next(responses))
    def test_real_target_click_then_completion_is_review(self):
        result=self.run_with([{'action':'tap','target':'n0'},{'action':'done'}])
        self.assertEqual(result['status'],'review')
        self.assertEqual(result['termination'],'goal_checked')
        self.assertEqual(sum(c[0]=='POST' for c in self.e.calls),1)
    def test_missing_checkpoint_cannot_complete(self):
        self.cfg['checkpoints']=['不存在的页面']
        self.assertEqual(self.run_with([{'action':'done'}])['termination'],'needs_review')
    def test_legacy_action_limit_keeps_final_observation(self):
        self.cfg.update(max_actions=1,checkpoints=['目标页面'])
        def call(*args):
            self.e.calls.append(args)
            self.e.nodes=[node('目标页面')]
        self.e.call=call
        result=self.run_with([{'action':'tap','target':'n0'},{'action':'done'}])
        self.assertTrue(result['checkpoints'][0]['observed'])
        self.assertTrue(result['steps'][0]['page_changed'])
    def test_invalid_target_never_clicks(self):
        with self.assertRaises(ValueError):self.run_with([{'action':'tap','target':'guessed'}])
        self.assertEqual(self.e.calls,[])
    def test_destructive_target_blocked(self):
        self.e.nodes=[node('删除')]
        with self.assertRaises(ValueError):self.run_with([{'action':'tap','target':'n0'}])
        self.assertEqual(self.e.calls,[])
    def test_no_arbitrary_model_input(self):
        with self.assertRaises(ValueError):self.run_with([{'action':'input','target':'n0','text':'invented','data_key':'unknown'}])
        self.assertEqual(self.e.calls,[])
    def test_page_changes_during_decision_no_click(self):
        self.cfg['max_actions']=1
        attempts=[0]
        def ask(*a,**kw):
            attempts[0]+=1
            if attempts[0]>1:return {'action':'done'}
            self.e.nodes=[node('另一页')]
            return {'action':'tap','target':'n0'}
        result=op.run(self.e,self.cfg,ask=ask)
        self.assertEqual(self.e.calls,[])
        self.assertEqual(result['steps'][0]['result'],'page_changed_not_executed')
    def test_path_change_invalidates_decision(self):
        self.cfg['max_actions']=1
        attempts=[0]
        def ask(*a,**kw):
            attempts[0]+=1
            if attempts[0]>1:return {'action':'done'}
            self.e.nodes=[node(path='/root/button[2]')]
            return {'action':'tap','target':'n0'}
        op.run(self.e,self.cfg,ask=ask)
        self.assertEqual(self.e.calls,[])
    def test_text_planner_persists_coverage_observations(self):
        self.cfg['goal']='1. 查看消息。'
        result=self.run_with([
            {'action':'assert','target':'n0','observations':[{'id':'step_1','status':'observed','evidence':'当前页面实际显示消息入口，已核对消息文字'}]},
            {'action':'done'}])
        self.assertEqual(result['coverage'][0]['status'],'observed')
        self.assertEqual(result['coverage'][0]['round'],1)

    def test_done_cannot_certify_missing_numbered_checks(self):
        self.cfg['goal']='1. 查看消息。'
        result=self.run_with([{'action':'done','observations':[{'id':'step_1','status':'observed','evidence':'当前页面实际显示消息入口，已核对消息文字'}]}]*3)
        self.assertEqual(result['termination'],'incomplete_workflow')
        self.assertEqual(result['coverage'][0]['status'],'pending')

    def test_stalled_home_continues_unvisited_entry_only(self):
        labels=['今日','昨日','七日','机器人名称','清洁记录','清洁模式','任务报告设置','详情']
        page={'controls':[{'id':str(i),'text':label} for i,label in enumerate(labels)]}
        history=[{'action':'tap','label':label,'result':'executed'} for label in ('清洁记录','清洁模式')]
        goal='单项受阻后继续独立检查清洁记录、清洁模式、任务报告设置和详情'
        decision=op.local_independent_step(goal,page,history,[],stalled=True)
        self.assertEqual(decision['target'],'6')
        history.append({'action':'tap','label':'任务报告设置','result':'executed'})
        self.assertEqual(op.local_independent_step(goal,page,history,[],stalled=True)['target'],'7')
        page['controls'][7]['blocked']=True
        self.assertIsNone(op.local_independent_step(goal,page,history,[],stalled=True))
        self.assertIsNone(op.local_independent_step(goal,page,history,[]))

    def test_unique_test_email_is_scoped_and_preserves_supplied_value(self):
        self.assertNotIn('test_email',op.goal_input_data('查看任务报告',{}))
        first=op.goal_input_data('填写本次唯一测试邮箱 {{test_email}}',{})['test_email']
        second=op.goal_input_data('填写 {{test_email}}',{})['test_email']
        self.assertNotEqual(first,second)
        self.assertTrue(first.endswith('@example.com'))
        self.assertEqual(op.goal_input_data('填写 {{test_email}}',{'test_email':'provided@example.com'})['test_email'],'provided@example.com')

    def test_partial_and_legacy_entity_evidence_cannot_complete(self):
        from devicecheck.automation import workflow_coverage
        rows=workflow_coverage.requirements('1. 新增排班并核对。\n2. 新增接收人并保存核对。')
        updates=[{'id':'step_1','status':'observed','evidence':'排班列表中的旧名称test_20261113已核对一致'},
                 {'id':'step_2','status':'observed','evidence':'新增弹窗已打开，尚需填写账号并保存'}]
        op.record_live_coverage(rows,updates,1,{'schedule_name':'test_current_unique','test_email':'unique@example.com'})
        self.assertTrue(all(r['status']=='pending' for r in rows))
        workflow_coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'返航点已确认，随后将在排班表单点击保存'}],2)
        self.assertEqual(rows[0]['status'],'pending')

    def test_password_preview_exception_is_scoped_and_blocks_reset(self):
        self.e._password_preview_authorized=True
        self.e._password_entry_on_home=True
        self.assertFalse(op.blocked('安卓屏APP重置密码',self.e))
        self.assertTrue(op.blocked('立即重置密码',self.e))
        self.e._password_entry_on_home=False
        self.assertTrue(op.blocked('安卓屏APP重置密码',self.e))
        self.e._password_preview_active=True
        self.e.flow_save_authorized=True
        for label in ('确认','保存','重置','安卓屏APP重置密码'):
            self.assertTrue(op.blocked(label,self.e))
        self.assertFalse(op.blocked('取消',self.e))
        with self.assertRaises(ValueError):
            op.execute(self.e,{'action':'tap','target':'w0'},{'w0':('web',{'text':'确认'})},{})
        self.assertEqual(self.e.calls,[])

    def test_failed_rename_does_not_prevent_final_return(self):
        from devicecheck.automation import workflow_coverage
        goal='1. 查看排班列表、清洁记录、清洁模式、任务报告设置和详情。\n2. 查看「安卓屏APP重置密码」说明，不执行重置。最后返回当前门店机器人列表，确认改名。'
        rows=workflow_coverage.requirements(goal)
        rows[0].update(status='blocked',evidence='改名失败，其他模块已分别查看')
        labels=('今日','昨日','七日','机器人名称','清洁记录')
        page={'controls':[{'id':str(i),'text':label} for i,label in enumerate(labels)]}
        history=[{'action':'tap','label':label,'result':'executed'} for label in ('排班列表','清洁记录','清洁模式','任务报告设置','详情')]
        self.assertIsNone(op.local_final_return(goal,page,history,rows))
        history.append({'action':'tap','label':'安卓屏APP重置密码','result':'executed'})
        result=op.local_final_return(goal,page,history,rows)
        self.assertEqual(result['action'],'back')
        self.assertTrue(result['h5_complete'])
        self.assertEqual(rows[-1]['status'],'pending')

    def test_repeat_limit(self):
        result=self.run_with([{'action':'tap','target':'n0'}]*3)
        self.assertEqual(result['termination'],'repeated_action')
        self.assertEqual(len(result['steps']),1)
        self.assertEqual(sum(call[0]=='POST' for call in self.e.calls),1)
    def test_secure_page_not_sent(self):
        self.e.nodes[0]['secure']=True
        with self.assertRaises(RuntimeError):self.run_with([])
        self.assertEqual(self.e.captures,[])
    def test_outside_app_not_sent(self):
        self.e.nodes[0]['package']='another.app'
        with self.assertRaises(RuntimeError):self.run_with([])
    def test_credentials_and_data_values_not_in_prompt(self):
        self.e.nodes=[node('credential-secret local-only-value')]
        def ask(prompt,*a,**kw):
            self.assertNotIn('credential-secret',prompt)
            self.assertNotIn('local-only-value',prompt)
            self.assertIn('搜索',prompt)
            return {'action':'done'}
        op.run(self.e,self.cfg,ask=ask)
    def test_stop_after_model_prevents_action(self):
        def ask(*a,**kw):
            self.e.stop=True
            return {'action':'tap','target':'n0'}
        with self.assertRaises(cancellation.Cancelled):op.run(self.e,self.cfg,ask=ask)
        self.assertEqual(self.e.calls,[])
    def test_legacy_whole_run_seconds_do_not_replace_request_deadlines(self):
        import math
        now=[0];attempts=[0]
        def ask(*a,**kw):
            self.assertTrue(math.isfinite(kw['timeout']))
            self.assertLessEqual(kw['timeout'],180)
            now[0]=31;attempts[0]+=1
            return {'action':'tap','target':'n0'} if attempts[0]==1 else {'action':'done'}
        result=op.run(self.e,self.cfg,ask=ask,clock=lambda:now[0])
        self.assertEqual(result['termination'],'goal_checked')
        self.assertEqual(sum(c[0]=='POST' for c in self.e.calls),1)
    def test_h5_driver_failure_never_native_fallback(self):
        self.e.nodes=[node('web',kind='WebView')]
        with patch.object(op.hybrid_webview,'WebView',side_effect=RuntimeError('driver missing')):
            with self.assertRaises(RuntimeError):self.run_with([])
    def test_page_share_checkbox_does_not_block_validation(self):
        cfg=dict(self.cfg)
        cfg.pop('share_page',None)
        op.validate(cfg)
        op.validate(dict(cfg,share_page=False))

    def test_valid_checkpoints_required(self):
        with self.assertRaises(ValueError):op.validate(dict(self.cfg,checkpoints=['']))

    def test_saved_legacy_round_limits_are_ignored(self):
        import math
        cfg=op.validate(dict(self.cfg,max_actions=0,seconds=0))
        self.assertNotIn('max_actions',cfg)
        self.assertTrue(math.isinf(cfg['seconds']))

    def test_no_manual_checks_uses_grounded_verification(self):
        self.cfg.pop('checkpoints')
        result=self.run_with([{'action':'done'},{'satisfied':True,'evidence':['消息']}])
        self.assertEqual(result['termination'],'ai_goal_supported')
        self.assertEqual(result['status'],'review')
        self.assertTrue(result['automatic_verification']['supported'])

    def test_invented_completion_evidence_rejected(self):
        self.cfg['checkpoints']=[]
        result=self.run_with([{'action':'done'},{'satisfied':True,'evidence':['不存在的法语页面']}])
        self.assertEqual(result['termination'],'needs_review')

    def test_verifier_uncertainty_not_completed(self):
        self.cfg['checkpoints']=[]
        result=self.run_with([{'action':'done'},{'satisfied':False,'evidence':['消息']}])
        self.assertEqual(result['termination'],'needs_review')


if __name__=='__main__':unittest.main()

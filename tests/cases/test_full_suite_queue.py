import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('full_suite',Path(__file__).resolve().parents[2]/'scripts/run_all_presets.py')
suite=importlib.util.module_from_spec(spec);spec.loader.exec_module(suite)

class SuiteQueueTests(unittest.TestCase):
    def test_resuming_unfinished_branch_requires_a_fresh_final_return(self):
        previous={'coverage':[{'id':'step_1','requirement':'提交本次表单','status':'observed','evidence':'已成功提交'},
                              {'id':'step_2','requirement':'另一个独立检查','status':'pending'},
                              {'id':'step_3','requirement':'恢复中文简体并返回首页','status':'observed','evidence':'上轮已回首页'}]}
        rows=suite.resumed_coverage(previous)
        self.assertEqual(rows[0],previous['coverage'][0]);self.assertEqual(rows[-1]['status'],'pending')
        self.assertNotIn('evidence',rows[-1]);self.assertEqual(previous['coverage'][-1]['status'],'observed')
        previous['coverage'][1]['status']='blocked'
        self.assertEqual(suite.resumed_coverage(previous)[-1]['status'],'observed')

    def test_file_controls_do_not_authorize_new_business_forms(self):
        flow={'id':'files','name':'附件测试','no_form_submit':True,'parameters':[],'steps':['打开报修附件上传测试文件，不提交工单']}
        with tempfile.TemporaryDirectory() as tmp,patch.object(suite,'OUT',Path(tmp)):
            cfg=suite.payload(flow)['ai_live']
        self.assertFalse(cfg['form_submit']);self.assertTrue(cfg['scope_no_business_submit']);self.assertFalse(cfg['scope_readonly'])

    def test_readonly_goal_has_no_general_form_write_authorization(self):
        flow={'id':'map','name':'地图预览','readonly':True,'parameters':[],'steps':['检查地图预览']}
        with tempfile.TemporaryDirectory() as tmp,patch.object(suite,'OUT',Path(tmp)):
            cfg=suite.payload(flow)['ai_live']
        self.assertTrue(cfg['scope_readonly']);self.assertFalse(cfg['form_submit'])
        self.assertIn('地图预览（map）',cfg['goal']);self.assertNotIn('表单数据可自动生成并填写保存',cfg['goal'])
    def test_first_launch_refreshes_planned_data_but_retry_keeps_it(self):
        flow={'id':'sample','name':'测试','parameters':[],'steps':['填写并提交']}
        with tempfile.TemporaryDirectory() as tmp,patch.object(suite,'OUT',Path(tmp)):
            planned=suite.payload(flow)
            with patch.object(suite.time,'strftime',return_value='NEW_LAUNCH_TIME'):
                launched=suite.payload(flow,fresh=True)
            self.assertNotEqual(planned['ai_live']['data']['test_time'],launched['ai_live']['data']['test_time'])
            self.assertEqual(suite.payload(flow)['ai_live']['data'],launched['ai_live']['data'])

    def test_long_workflow_only_times_out_when_progress_stops(self):
        item={'launched':0}
        self.assertFalse(suite.stalled(item,{'ai_operator':{'steps':[{}]}},2000))
        self.assertFalse(suite.stalled(item,{'ai_operator':{'steps':[{},{}]}},3400))
        self.assertFalse(suite.stalled(item,{'ai_operator':{'steps':[{},{}]}},4800))
        self.assertTrue(suite.stalled(item,{'ai_operator':{'steps':[{},{}]}},5000))

    def test_extended_clean_flow_allows_its_saved_forms(self):
        with patch.object(suite,'api',return_value=[{'id':'clean-robot','readonly':True,'steps':[]} ]):
            flow=suite.flows()[0]
        self.assertFalse(flow['readonly'])
        self.assertIn('排班',flow['steps'][0])

    def test_generated_data_is_stable_on_resume(self):
        flow={'id':'sample','name':'测试','parameters':[{'key':'occurred_at','default':''}],'steps':['填写 {{occurred_at}} 后保存']}
        with tempfile.TemporaryDirectory() as tmp,patch.object(suite,'OUT',Path(tmp)),patch('devicecheck.ai.ai_operator.goal_input_data',side_effect=lambda goal,data:dict(data,schedule_name='本次唯一名称')):
            first=suite.payload(flow)
            with patch.object(suite.time,'strftime',return_value='DIFFERENT_TIME'):
                second=suite.payload(flow)
            self.assertEqual(first['ai_live']['data'],second['ai_live']['data'])
            self.assertEqual(first['ai_live']['goal'],second['ai_live']['goal'])
            self.assertEqual(second['ai_live']['midscene_model'],'glm-5.3-flash')
    def test_multiline_goal_does_not_duplicate_step_numbers(self):
        from devicecheck.automation import workflow_coverage
        flow={'id':'multiline','name':'测试','parameters':[],'steps':['前置：已登录\n1. 检查首页\n2. 返回首页']}
        with tempfile.TemporaryDirectory() as tmp,patch.object(suite,'OUT',Path(tmp)):
            rows=workflow_coverage.requirements(suite.payload(flow)['ai_live']['goal'])
        self.assertEqual([r['id'] for r in rows],['step_1','step_2'])

    def test_nonquota_review_preserves_completed_submissions_for_resume(self):
        import json
        flow={'id':'sample','name':'test','steps':[]}
        result={'termination':'incomplete_workflow','termination_detail':'missing independent branch',
                'steps':[{'action':'tap','result':'executed'}],
                'coverage':[{'id':'step_1','requirement':'Submit form','status':'observed','evidence':'HTTP200 once'}]}
        job={'id':'job','batch':'batch','status':'review','logs':[],'ai_operator':result}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);out=root/'suite';out.mkdir();state=out/'progress.json'
            state.write_text(json.dumps({'items':[{'id':'sample','state':'running','batch':'batch','launched':1}]}))
            report=root/'reports/job/report.json';report.parent.mkdir(parents=True);report.write_text('{}')
            with patch.object(suite,'ROOT',root),patch.object(suite,'OUT',out),patch.object(suite,'STATE',state),patch.object(suite,'flows',return_value=[flow]),patch.object(suite,'api',return_value={'jobs':[job]}),patch.object(suite.subprocess,'run'),patch.object(suite.time,'sleep'):
                suite.main()
            self.assertEqual(json.loads((out/'sample/resume.json').read_text()),result)
            self.assertEqual(json.loads(state.read_text())['status'],'needs_agent_review')

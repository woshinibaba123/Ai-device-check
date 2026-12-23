import io
import unittest
from unittest.mock import Mock, patch
from PIL import Image
from devicecheck.vision import visual_flow


class VisualFlowTests(unittest.TestCase):
    def test_domestic_attachment_upload_waits_for_real_robot_selection(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        explorer._repair_selection={'store_id':'C00000162','store_label':'华住三期测试酒店','robot_count':7,'robot_selected':False,'internal_upload':True}
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'附件上传控件','center_normalized':[.7,.8]}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'报修附件测试','preset_id':'entry-30','data':{'store':'华住三期测试酒店'}},[],60)
        self.assertEqual(result['action'],'wait');cls.return_value.tap.assert_not_called()
    def test_file_test_cannot_submit_business_form(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'底部提交按钮','center_normalized':[.7,.8]}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            with self.assertRaisesRegex(ValueError,'文件控件预设禁止'):
                visual_flow._step(explorer,{'goal':'附件测试','scope_no_business_submit':True,'data':{}},[],60)
            cls.return_value.tap.assert_not_called()

    def test_language_switch_waits_for_actual_current_navigation(self):
        cfg={'preset_id':'entry-06','workflow_coverage':[{'id':'step_5','status':'pending','requirement':'English：每种语言分别执行完整导航链'}]}
        self.assertEqual(visual_flow.pending_language_switch(cfg,{'action':'tap','label':'日本語'}),'English')
        self.assertIsNone(visual_flow.pending_language_switch(cfg,{'action':'tap','label':'English'}))
        complete={'id':'step_5','status':'observed','evidence':'English选中，根导航Home/Stores/Messages/My已核对；功能入口Common setting及Language核对，已回语言页'}
        self.assertIsNone(visual_flow.pending_language_switch(cfg,{'action':'tap','label':'日本語','observations':[complete]}))
        complete['evidence']='English根导航需在下一步核对，历史返回记录为准暂记；功能入口Language'
        self.assertEqual(visual_flow.pending_language_switch(cfg,{'action':'tap','label':'日本語','observations':[complete]}),'English')

    def test_language_back_then_immediate_reentry_returns_to_root_first(self):
        cfg={'preset_id':'entry-06','workflow_coverage':[{'id':'step_11','status':'pending','requirement':'Tiếng Việt：每种语言分别执行完整导航链'}]}
        value={'action':'tap','label':'Ngôn ngữ'}
        self.assertTrue(visual_flow.needs_language_root_return(cfg,value,[{'action':'tap','label':'Ngôn ngữ页左上角返回箭头'}]))
        self.assertFalse(visual_flow.needs_language_root_return(cfg,value,[{'action':'tap','label':'Cài đặt chung'}]))
        cfg['workflow_coverage'][0]['status']='observed'
        self.assertFalse(visual_flow.needs_language_root_return(cfg,value,[{'action':'tap','label':'Ngôn ngữ页左上角返回箭头'}]))

    def test_map_back_geometry_is_not_the_native_header_position(self):
        from devicecheck.stores import map_targets
        state={'route':'/portalReport/report.html#/storeMap','width':360,'height':772,'rect':{'x':38.4,'y':40.3,'width':21,'height':21}}
        point=map_targets.choose_back(state,(1080,2400))
        self.assertAlmostEqual(point['center'][0],146.7);self.assertAlmostEqual(point['center'][1],236.4)
        self.assertIsNone(map_targets.choose_back(dict(state,height=500),(1080,2400)))
        self.assertIsNone(map_targets.choose_back(dict(state,route='/report.html#/repairForm'),(1080,2400)))
        self.assertIsNone(map_targets.choose_back(None,(1080,2400)))

    def test_readonly_scope_never_taps_business_submit(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'底部提交按钮','center_normalized':[.7,.8]}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            with self.assertRaisesRegex(ValueError,'预设只读'):
                visual_flow._step(explorer,{'goal':'地图预览','scope_readonly':True,'data':{}},[],60)
            cls.return_value.tap.assert_not_called()

    def test_survey_formal_submit_waits_for_field_checks_but_not_its_own_result(self):
        cfg={'preset_id':'entry-25','workflow_coverage':[{'id':'survey_floors','status':'pending'},{'id':'survey_submit','status':'pending'},{'id':'survey_readback','status':'pending'}]}
        self.assertEqual(visual_flow.pending_survey_submission(cfg,{'action':'tap','label':'底部提交按钮'}),['survey_floors'])
        self.assertEqual(visual_flow.pending_survey_submission(cfg,{'action':'tap','label':'底部草稿按钮'}),[])
        cfg['workflow_coverage'][0]['status']='observed'
        self.assertEqual(visual_flow.pending_survey_submission(cfg,{'action':'tap','label':'底部提交按钮'}),[])

    def test_survey_robot_focus_does_not_confuse_total_and_model(self):
        self.assertFalse(visual_flow.survey_focus_matches('robot_total',{'robot':True,'label':'T系列（平层送餐）'}))
        self.assertTrue(visual_flow.survey_focus_matches('robot_total',{'robot':True,'label':'数量'}))
        self.assertFalse(visual_flow.survey_focus_matches('robot_s',{'robot':True,'label':'S100'}))
        self.assertTrue(visual_flow.survey_focus_matches('robot_s100',{'robot':True,'label':'S100'}))

    def test_two_unchanged_scrolls_stop_third_scroll(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        history=[{'action':'scroll','scene':'unchanged','result':'executed'} for _ in range(2)]
        with patch.object(visual_flow,'navigation_key',return_value='unchanged'),patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'scroll','scroll_direction':'up'}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            with self.assertRaisesRegex(ValueError,'第三次无进展滚动'):
                visual_flow._step(explorer,{'goal':'检查楼层字段','data':{}},history,60)
            cls.return_value.run.assert_not_called()

    def test_auth_failure_scoped_to_current_route_and_latest_business_result(self):
        from types import SimpleNamespace
        event={'route':'survey/edit','code':610401,'epoch_ms':visual_flow.time.time()*1000}
        monitor=SimpleNamespace(last={'route':'survey/edit'},result={'api_events':[event]})
        self.assertTrue(visual_flow.current_auth_failure(monitor))
        monitor.last={'route':'survey/list'}
        self.assertFalse(visual_flow.current_auth_failure(monitor))
        monitor.last={'route':'survey/edit'}
        monitor.result['api_events'].append(dict(event,code=610000))
        self.assertFalse(visual_flow.current_auth_failure(monitor))

    def test_committed_gray_region_is_not_reopened_as_empty(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        explorer._survey_selection={'store_id':'S00874368','lookup_code':610000,'region_names':['上海市','上海城区','静安区']}
        cfg={'goal':'创建勘察','data':{'store_id':'S00874368','area_province':'上海市','area_city':'上海城区','area_district':'静安区'}}
        decision={'action':'tap','label':'区域右侧请选择','reason':'区域仍为灰色占位，未实际回填','center_normalized':[.5,.7],'observations':[{'id':'step_4','status':'blocked','evidence':'灰色占位仍未实际回填区域，无法发起'}]}
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,cfg,[],60)
        self.assertEqual(result['action'],'wait');self.assertEqual(result['observations'],[])
        cls.return_value.tap.assert_not_called()

    def test_survey_picker_uses_actual_order_and_one_row_for_adjacent_target(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        state={'store_id':'S00874368','lookup_code':610000,'area_picker':{'loading':False,'indices':[1,0,0],'columns':[['辽宁省','黑龙江省','上海市'],['哈尔滨市'],['道里区']],'row_height':44,'viewport_width':360}}
        explorer._survey_selection=state
        cfg={'goal':'选择区域','data':{'store_id':'S00874368','area_province':'上海市','area_city':'上海城区','area_district':'静安区'}}
        decision={'action':'scroll','label':'区域选择器第一列省市滚轮','center_normalized':[.16,.8],'scroll_direction':'down'}
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':dict(decision)}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,cfg,[],60)
        self.assertEqual(result['scroll_direction'],'up')
        command=cls.return_value.run.call_args.args[0]
        self.assertEqual(int(command[4])-int(command[6]),132)
        state['area_picker']['indices'][0]=2
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':dict(decision)}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,cfg,[],60)
        self.assertEqual(result['action'],'wait');cls.return_value.run.assert_not_called()

    def test_survey_region_must_match_test_address_before_submit(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        explorer._survey_selection={'store_id':'S00874368','lookup_code':610000,'region_names':['北京市','北京城区','东城区']}
        cfg={'goal':'创建勘察','data':{'store_id':'S00874368','area_province':'上海市','area_city':'上海城区','area_district':'静安区'}}
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'发起勘察','center_normalized':[.5,.8]}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,cfg,[],60)
        self.assertEqual(result['action'],'wait');cls.return_value.tap.assert_not_called()
        explorer._survey_selection['region_names']=['上海市','上海城区','静安区']
        self.assertTrue(visual_flow.survey_selection_observation(explorer,cfg)['region_target_committed'])

    def test_survey_cannot_submit_generated_number_as_configured_store(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False;explorer._survey_selection={'store_id':'1'}
        decision={'action':'tap','label':'发起勘察','center_normalized':[.5,.8],'observations':[{'id':'step_4','status':'observed','evidence':'表单完整，商家编号已输入数字1'}]}
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'创建测试门店勘察','data':{'store_id':'C00000162'}},[],60)
        self.assertEqual(result['action'],'wait');self.assertEqual(result['observations'],[])
        cls.return_value.tap.assert_not_called()
        explorer._survey_selection={'store_id':'C00000162','lookup_code':610000}
        self.assertTrue(visual_flow.survey_selection_observation(explorer,{'data':{'store_id':'c00000162'}})['store_target_committed'])
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'发起勘察','center_normalized':[.5,.8]}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'创建测试门店勘察','data':{'store_id':'C00000162'}},[],60)
        self.assertEqual(result['action'],'tap')
        cls.return_value.tap.assert_called_once_with(540,1920)
        for state in ({'lookup_code':610602,'existing_survey':True},{'lookup_code':610000,'already_created':True}):
            explorer._survey_selection={'store_id':'C00000162',**state}
            with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'发起勘察','center_normalized':[.5,.8]}}):
                cls.return_value.screenshot.return_value=output.getvalue()
                result=visual_flow._step(explorer,{'goal':'创建测试门店勘察','data':{'store_id':'C00000162'}},[],60)
            self.assertEqual(result['action'],'blocked')
            cls.return_value.tap.assert_not_called()

    def test_repeating_old_blocker_does_not_wait_forever(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        rows=[{'id':'registration','status':'blocked'},{'id':'return_home','status':'pending'}]
        decision={'action':'blocked','observations':[{'id':'registration','status':'blocked','evidence':'之前已确认当前没有添加机器人入口'}]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'注册后返回首页','workflow_coverage':rows},[],60)
        self.assertEqual(result['action'],'blocked')

    def test_changed_footer_still_requires_semantic_recheck(self):
        a=io.BytesIO();b=io.BytesIO()
        Image.new('RGB',(1080,2400),'white').save(a,format='PNG')
        changed=Image.new('RGB',(1080,2400),'white')
        from PIL import ImageDraw
        ImageDraw.Draw(changed).rectangle((0,2160,1079,2399),fill='black');changed.save(b,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        decision={'action':'tap','label':'底部导航「门店」Tab','center_normalized':[.375,.95]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',side_effect=[{'value':decision},{'value':{'safe':False}}]) as query,patch('devicecheck.vision.local_ocr.locate_bottom_tab',return_value={'center':[405,2280]}):
            cls.return_value.screenshot.side_effect=[a.getvalue(),a.getvalue(),b.getvalue()]
            result=visual_flow._step(explorer,{'goal':'进入门店'},[],60)
        self.assertEqual(query.call_count,2)
        self.assertEqual(result['action'],'reobserve')
        cls.return_value.tap.assert_not_called()

    def test_banner_animation_does_not_requery_verified_native_footer(self):
        a=io.BytesIO();b=io.BytesIO()
        Image.new('RGB',(1080,2400),'white').save(a,format='PNG')
        changed=Image.new('RGB',(1080,2400),'white')
        from PIL import ImageDraw
        ImageDraw.Draw(changed).rectangle((0,200,1079,1200),fill='blue');changed.save(b,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        decision={'action':'tap','label':'底部导航「门店」Tab','center_normalized':[.375,.95]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}) as query,patch('devicecheck.vision.local_ocr.locate_bottom_tab',return_value={'center':[405,2280]}):
            cls.return_value.screenshot.side_effect=[a.getvalue(),b.getvalue(),a.getvalue()]
            visual_flow._step(explorer,{'goal':'进入门店'},[],60)
        query.assert_called_once()
        cls.return_value.tap.assert_called_once_with(405,2280)

    def test_three_back_arrows_across_distinct_pages_are_not_a_loop(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        history=[{'action':'tap','label':'左上角返回箭头','scene':s,'result':'executed'} for s in ('video','course')]
        decision={'action':'tap','label':'左上角返回箭头','center_normalized':[.1,.1]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'逐层返回首页'},history,60)
        self.assertEqual(result['action'],'tap')
        cls.return_value.tap.assert_called_once()

    def test_compact_header_back_is_allowed_below_status_bar(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        decision={'action':'tap','label':'左上角返回箭头','center_normalized':[.04,.055]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            visual_flow._step(explorer,{'goal':'返回课程目录'},[],60)
        cls.return_value.tap.assert_called_once_with(43,132)

    def test_resume_can_leave_old_loop_without_replaying_it(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        history=[{'action':'tap','label':label,'result':'executed'} for label in ('返回','语言','返回','语言')]
        decision={'action':'tap','label':'返回','center_normalized':[.1,.1],'reason':'离开语言页后检查通知'}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'检查通知','_resume_history':history},history,60)
        self.assertEqual(result['action'],'tap')

    def test_returning_to_menu_does_not_replay_visited_branch(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',side_effect=[{'value':{'action':'tap','label':'语言','center_normalized':[.5,.4]}},{'value':{'action':'tap','label':'消息通知','center_normalized':[.5,.6]}}]) as query:
            cls.return_value.screenshot.return_value=output.getvalue()
            visual_flow._step(explorer,{'goal':'依次检查语言和消息通知'},[],60)
            result=visual_flow._step(explorer,{'goal':'依次检查语言和消息通知'},[{'action':'tap','label':'语言','result':'executed'},{'action':'tap','label':'左上角返回箭头','result':'executed'}],60)
        self.assertEqual(query.call_count,2)
        self.assertEqual(result['label'],'消息通知')

    def test_incomplete_done_without_new_evidence_reaches_bounded_guard(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        decision={'action':'done','observations':[{'id':'last','status':'observed','evidence':'首页底部导航已选中且页面完成加载'}]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'核对入口并返回首页','workflow_coverage':[{'id':'entry','status':'pending'},{'id':'last','status':'observed'}]},[],60)
        self.assertEqual(result['action'],'done')
        self.assertIn('entry',result['reason'])
        self.assertIn('observations',result['reason'])

    def test_blocked_branch_does_not_end_unvisited_independent_checks(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        rows=[{'id':'registration','status':'pending'},{'id':'return_home','status':'pending'}]
        decision={'action':'blocked','reason':'当前无添加机器人入口', 'observations':[{'id':'registration','status':'blocked','evidence':'当前门店详情仅显示报修，没有添加机器人入口'}]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'注册后返回首页','workflow_coverage':rows},[],60)
        self.assertEqual(result['action'],'wait')
        self.assertEqual(result['observations'][0]['status'],'blocked')
        cls.return_value.tap.assert_not_called()

    def test_typed_store_does_not_authorize_wrong_store_submit(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        explorer._repair_selection={'store_id':'OLD','store_label':'旧门店','store_query':'目标门店','robot_count':0}
        cfg={'goal':'提交目标门店报修','preset_id':'repair-full','data':{'store':'目标门店'}}
        decision={'action':'tap','label':'提交','center_normalized':[.5,.8],'observations':[{'id':'step_5','status':'observed','evidence':'搜索框文字已是目标门店所以已选择'}]}
        with patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':decision}):
            cls.return_value.screenshot.return_value=output.getvalue()
            value=visual_flow._step(explorer,cfg,[],60)
            self.assertEqual(value['action'],'wait');self.assertEqual(value['observations'],[])
            cls.return_value.tap.assert_not_called()

    def test_committed_store_and_robot_have_separate_proof(self):
        explorer=Mock();explorer._repair_selection={'store_id':'TARGET','store_label':'目标门店','store_query':'','robot_count':0,'robot_selected':False}
        observed=visual_flow.repair_selection_observation(explorer,{'preset_id':'repair-full','data':{'store':'目标门店'}})
        self.assertTrue(observed['store_target_committed'])
        self.assertFalse(observed['search_text_matches_target'])
        self.assertFalse(observed['robot_selected'])

    def test_scroll_down_without_center_returns_to_upper_content(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'scroll','scroll_direction':'down'}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            visual_flow._step(explorer,{'goal':'返回首页顶部'},[],60)
            cls.return_value.run.assert_called_once_with(['shell','input','swipe','540','720','540','1800','600'])
            cls.return_value.scroll.assert_not_called()

    def test_debug_target_rejected_before_click(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'vConsole底部Hide按钮'}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            with self.assertRaisesRegex(ValueError,'调试浮层'):visual_flow._step(explorer,{'goal':'查看地图'},[],60)
            cls.return_value.tap.assert_not_called()

    def test_done_with_new_evidence_records_before_completion(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        observation={'id':'step_1','status':'observed','evidence':'当前首页可见报修、附近门店和学习中心'}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'done','observations':[observation]}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            value=visual_flow._step(explorer,{'goal':'核对首页','workflow_coverage':[{'id':'step_1','status':'pending'}]},[],60)
            self.assertEqual(value['action'],'wait')
            self.assertEqual(value['observations'],[observation])
            cls.return_value.tap.assert_not_called()

    def test_page_arrow_back_uses_tap(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        value={'action':'back','label':'左上角返回箭头','center_normalized':[.1,.1]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':value}):
            cls.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'返回原入口'},[],60)
            cls.return_value.tap.assert_called_once()
            self.assertEqual(result['action'],'tap')
            cls.return_value.run.assert_not_called()

    def test_third_identical_tap_is_blocked_before_dispatch(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        history=[{'action':'tap','label':'目标门店卡片'},{'action':'tap','label':'目标门店卡片'}]
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'目标门店卡片'}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            with self.assertRaisesRegex(ValueError,'第三次'):visual_flow._step(explorer,{'goal':'进入门店列表'},history,60)
            cls.return_value.tap.assert_not_called()

    def test_coverage_is_required_before_action_and_requested_as_schema(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        config={'goal':'检查语言','workflow_coverage':[{'id':'step_1','status':'pending'}]}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'语言','center_normalized':[.5,.4]}}) as query:
            cls.return_value.screenshot.return_value=output.getvalue()
            with self.assertRaisesRegex(ValueError,'observations'):visual_flow._step(explorer,config,[],60)
            self.assertIn('observations',query.call_args.args[1])
            cls.return_value.tap.assert_not_called()

    def test_structured_observations_reach_ledger(self):
        from devicecheck.automation import workflow_coverage
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        rows=workflow_coverage.requirements('1. 检查根导航')
        observation={'id':'step_1','status':'observed','evidence':'截图根导航显示ホーム、店舗、ニュース、設定'}
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'wait','observations':[observation]}}):
            cls.return_value.screenshot.return_value=output.getvalue()
            value=visual_flow._step(explorer,{'goal':'检查语言','workflow_coverage':rows},[],60)
            workflow_coverage.record(rows,value['observations'],1)
        self.assertEqual(rows[0]['status'],'observed')

    def test_changed_scene_combines_verification_and_location(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow,'frame_matches',side_effect=[True,False]),patch.object(visual_flow.midscene_bridge,'query',side_effect=[{'value':{'action':'tap','label':'English','center_normalized':[.5,.4]}},{'value':{'safe':True,'center_normalized':[.3,.5]}}]) as query:
            cls.return_value.screenshot.return_value=output.getvalue()
            visual_flow._step(explorer,{'goal':'切换英语'},[],60)
            self.assertEqual(query.call_count,2)
            cls.return_value.tap.assert_called_once_with(324,1200)

    def test_known_navigation_reuses_exact_scene_without_model(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'通用设置','center_normalized':[.5,.4]}}) as query:
            cls.return_value.screenshot.return_value=output.getvalue()
            visual_flow._step(explorer,{'goal':'切换语言'},[],60)
            visual_flow._step(explorer,{'goal':'切换语言'},[{'label':'返回'}],60)
            query.assert_called_once()
            self.assertEqual(cls.return_value.tap.call_count,2)
            visual_flow._step(explorer,{'goal':'切换语言'},[{'label':'通用设置'}],60)
            self.assertEqual(query.call_count,2)

    def test_business_and_language_changes_are_never_cached(self):
        for label in ('保存','日本語','退出登录','启动任务'):
            self.assertFalse(visual_flow.reusable_navigation({'action':'tap','label':label}))

    def test_safe_claim_without_coordinates_never_clicks(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow,'frame_matches',side_effect=[True,False]),patch.object(visual_flow.midscene_bridge,'query',side_effect=[{'value':{'action':'tap','label':'English','center_normalized':[.5,.4]}},{'value':{'safe':True}}]):
            cls.return_value.screenshot.return_value=output.getvalue()
            self.assertEqual(visual_flow._step(explorer,{'goal':'切换英语'},[],60)['action'],'reobserve')
            cls.return_value.tap.assert_not_called()

    def test_navigation_cache_invalidated_by_scene_or_coverage_change(self):
        a=io.BytesIO();b=io.BytesIO()
        Image.new('RGB',(1080,2400),'black').save(a,format='PNG')
        Image.new('RGB',(1080,2400),'white').save(b,format='PNG')
        config={'goal':'切换语言','workflow_coverage':[{'id':'日语','status':'pending'}]}
        original=visual_flow.navigation_key(a.getvalue(),config)
        self.assertNotEqual(original,visual_flow.navigation_key(b.getvalue(),config))
        self.assertNotEqual(original,visual_flow.navigation_key(a.getvalue(),{**config,'workflow_coverage':[{'id':'日语','status':'observed'}]}))

    def test_navigation_cache_tolerates_small_rendering_noise(self):
        from PIL import ImageDraw
        a=io.BytesIO();b=io.BytesIO();image=Image.new('RGB',(1080,2400),'black')
        image.save(a,format='PNG');ImageDraw.Draw(image).rectangle((20,200,25,205),fill='white');image.save(b,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'通用设置','center_normalized':[.5,.4]}}) as query:
            cls.return_value.screenshot.return_value=a.getvalue()
            visual_flow._step(explorer,{'goal':'切换语言'},[],60)
            cls.return_value.screenshot.return_value=b.getvalue()
            visual_flow._step(explorer,{'goal':'切换语言'},[{'action':'back'}],60)
            query.assert_called_once()

    def test_stable_decision_coordinates_need_only_one_model_call(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls, patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'tap','label':'English','center_normalized':[.5,.4]}}) as query:
            cls.return_value.screenshot.return_value=output.getvalue()
            visual_flow._step(explorer,{'goal':'切换英语'},[],60)
            query.assert_called_once()
            cls.return_value.tap.assert_called_once_with(540,960)

    def test_changed_decision_frame_requires_fresh_location(self):
        output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as cls, patch.object(visual_flow,'frame_matches',side_effect=[False,True]), patch.object(visual_flow.midscene_bridge,'query',side_effect=[{'value':{'action':'tap','label':'English','center_normalized':[.5,.4]}},{'value':{'center':[200,800]}}]) as query:
            cls.return_value.screenshot.return_value=output.getvalue()
            visual_flow._step(explorer,{'goal':'切换英语'},[],60)
            self.assertEqual(query.call_count,2)
            cls.return_value.tap.assert_called_once_with(200,800)

    def test_changed_frame_redecides_without_replaying_click(self):
        explorer = Mock()
        with patch.object(visual_flow, '_step', side_effect=[{'action': 'reobserve'}, {'action': 'tap', 'label': '任务'}]) as decide:
            result = visual_flow.step(explorer, {'goal': '继续'}, [], 60)
        self.assertEqual(result['label'], '任务')
        self.assertEqual(decide.call_count, 2)

    def test_continuously_changing_frame_has_bounded_retries(self):
        with patch.object(visual_flow, '_step', return_value={'action': 'reobserve'}) as decide:
            with self.assertRaisesRegex(ValueError, '三次'):
                visual_flow.step(Mock(), {'goal': '继续'}, [], 60)
        self.assertEqual(decide.call_count, 3)

    def test_stale_coordinates_never_reach_transport(self):
        output = io.BytesIO()
        Image.new('RGB', (1080, 2400)).save(output, format='PNG')
        explorer = Mock()
        explorer.stopped.return_value = False
        with patch.object(visual_flow, 'AndroidVisual') as cls, patch.object(visual_flow, 'frame_matches', return_value=False), patch.object(visual_flow.midscene_bridge, 'query', side_effect=[{'value': {'action': 'tap', 'label': '任务'}}, {'value': {'center': [500, 2300]}}, {'value': {'safe': False}}]):
            cls.return_value.screenshot.return_value = output.getvalue()
            result = visual_flow._step(explorer, {'goal': '点击任务'}, [], 60)
            cls.return_value.tap.assert_not_called()
        self.assertEqual(result['action'], 'reobserve')

class CoordinateRecoveryTests(unittest.TestCase):
    def test_parse_failure_reobserves_without_replaying_action(self):
        with patch.object(visual_flow, '_step', side_effect=[ValueError('诊断=sdk_coordinate_parse'), {'action': 'wait'}]) as decide:
            self.assertEqual(visual_flow.step(Mock(), {'goal': '继续'}, [], 60)['action'], 'wait')
            self.assertEqual(decide.call_count, 2)

    def test_unrelated_failure_is_not_retried(self):
        with patch.object(visual_flow, '_step', side_effect=ValueError('提交结果不明')) as decide:
            with self.assertRaisesRegex(ValueError, '提交结果不明'):
                visual_flow.step(Mock(), {'goal': '继续'}, [], 60)
            self.assertEqual(decide.call_count, 1)

class MissingTargetRecoveryTests(unittest.TestCase):
    def test_read_only_not_found_reobserves_without_replaying_mutation(self):
        explorer=Mock()
        with patch.object(visual_flow,'_step',side_effect=[ValueError('Midscene 未找到目标；诊断=sdk_error'),{'action':'wait'}]) as query:
            result=visual_flow.step(explorer,{'goal':'查看页面'},[],60)
        self.assertEqual(result['action'],'wait')
        self.assertEqual(query.call_count,2)

class BlockedSubstepNavigationTests(unittest.TestCase):
    def test_failed_header_back_uses_system_back_once(self):
        explorer=Mock();explorer.stopped.return_value=False
        with patch.object(visual_flow,'AndroidVisual') as transport,patch.object(visual_flow.midscene_bridge,'query',return_value={'value':{'action':'blocked','reason':'多次返回未生效，无法退出该页'}}):
            output=io.BytesIO();Image.new('RGB',(1080,2400)).save(output,format='PNG')
            transport.return_value.screenshot.return_value=output.getvalue()
            result=visual_flow._step(explorer,{'goal':'继续后续步骤'},[],60)
            transport.return_value.run.assert_called_once_with(['shell','input','keyevent','4'])
        self.assertEqual(result['action'],'back')

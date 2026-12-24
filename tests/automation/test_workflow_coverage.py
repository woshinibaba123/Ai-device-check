import unittest
from unittest.mock import Mock,patch
from devicecheck.automation import workflow_coverage as coverage
from devicecheck.devices import uia_health
from devicecheck.automation.automation import Explorer


class CoverageTests(unittest.TestCase):
    def test_paging_alone_does_not_complete_store_list_checks(self):
        rows=coverage.requirements('1. 检查完整名称、长名称显示与清空搜索\n2. 门店配置入口保存到本地SharedPreferences\n3. 返回首页')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'分页子项部分记录为observed，整体仍待长名称核对'},
                              {'id':'store_pagination','status':'observed','evidence':'列表加载更多后追加第二页条目，页序及新名称已核对'}],1)
        self.assertEqual(rows[0]['status'],'pending')
        self.assertEqual(next(r for r in rows if r['id']=='store_long_name')['status'],'pending')

    def test_resume_resets_real_cleanup_not_an_appended_language_ledger(self):
        from devicecheck.ai import ai_operator
        from devicecheck.runtime import cancellation
        import copy
        from tests.ai.test_ai_operator import Device
        goal='1. H5检查日、韩、法、泰、繁体\n2. 恢复中文简体并返回首页'
        previous=coverage.requirements(goal)
        for row in previous:row.update(status='observed',evidence='此前真机已逐项核对')
        e=Device();snapshots=[]
        def progress(result):snapshots.append(copy.deepcopy(result));e.stop=True
        with self.assertRaises(cancellation.Cancelled):
            ai_operator.run(e,{'goal':goal,'share_page':True,'fast_mode':False,'data':{},'_resume_history':[{'action':'tap','result':'executed','label':'old return'}],'_resume_coverage':previous},progress=progress)
        rows=snapshots[0]['coverage']
        self.assertEqual(next(r for r in rows if r['id']=='step_2')['status'],'pending')
        self.assertEqual(next(r for r in rows if r['id']=='h5_language_zht')['status'],'observed')
        self.assertTrue(snapshots[0]['steps'][0]['prior_attempt'])
        self.assertIsNone(coverage.final_return_check([{'id':'step_1','requirement':'正式提交并核对接口返回'}]))

    def test_final_language_restore_cannot_precede_remaining_checks(self):
        rows=coverage.requirements('1. 检查独立H5分支\n2. 恢复中文简体并返回首页')
        coverage.record(rows,[{'id':'step_2','status':'observed','evidence':'当前简体首页与根导航已实际核对'}],1)
        self.assertEqual(rows[-1]['status'],'pending')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'已实际进入H5核对并返回'},
                              {'id':'step_2','status':'observed','evidence':'当前简体首页与根导航已实际核对'}],2)
        self.assertEqual(rows[-1]['status'],'observed')

    def test_one_h5_language_does_not_certify_all_requested_locales(self):
        rows=coverage.requirements('1. H5检查日、韩、法、泰、繁体')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'H5日语标题与筛选已看到，locale=ja'},
                              {'id':'h5_language_ja','status':'observed','evidence':'日本語H5附近门店标题及筛选已核对，实际运行时locale=ja'}],1)
        self.assertEqual(rows[0]['status'],'pending')
        self.assertEqual(next(r for r in rows if r['id']=='h5_language_ko')['status'],'pending')
        coverage.record(rows,[{'id':'h5_language_fr','status':'observed','evidence':'Français原生页标题已核对，仅传参lang=fr，未进入H5'}],2)
        self.assertEqual(next(r for r in rows if r['id']=='h5_language_fr')['status'],'pending')

    def test_runtime_locale_evidence_keeps_only_short_locale_codes(self):
        from devicecheck.language import language_state
        result=language_state.clean({'route':'/map#/nearby?token=PRIVATE','codes':{'i18n':['ja','PRIVATE_TOKEN_1234567890','ja'],'app_query':['fr'],'password':['secret']}})
        self.assertEqual(result['codes']['i18n'],['ja']);self.assertEqual(result['codes']['app_query'],['fr'])
        self.assertNotIn('PRIVATE',str(result));self.assertNotIn('password',str(result))
    def test_transfer_partial_or_ambiguous_results_do_not_pass(self):
        rows=coverage.requirements('1. 附件上传类型、数量、大小和回调逐项核验')
        coverage.record(rows,[
            {'id':'transfer_limits','status':'observed','evidence':'三张图片后第四张未增加，数量上限生效'},
            {'id':'transfer_failure','status':'observed','evidence':'视频未成功上传且无任何可见错误反馈'},
            {'id':'transfer_progress','status':'observed','evidence':'无进行中进度条也无失败标记，成功回显610000佐证'}],1)
        self.assertTrue(all(r['status']=='pending' for r in rows))
        coverage.record(rows,[{'id':'transfer_download','status':'observed','evidence':'DOCX文件已下载，内容一致性核对受阻于文件管理器不响应打开'}],2)
        self.assertTrue(all(r['status']=='pending' for r in rows))

    def test_file_failure_does_not_certify_success_and_limits(self):
        rows=coverage.requirements('1. 附件上传类型、数量、大小和回调逐项核验\n2. 文件选取取消、失败、超限、进度、成功回调及重复点击分别验证\n3. 返回首页')
        coverage.record(rows,[{'id':'step_2','status':'observed','evidence':'连续两次选择图片均上传失败并删除，失败分支已核对'},
                              {'id':'transfer_failure','status':'observed','evidence':'未选择必需机器人时显示上传失败且无请求，前置校验反馈明确'}],1)
        self.assertEqual(rows[1]['status'],'pending')
        self.assertEqual(next(r for r in rows if r['id']=='transfer_success')['status'],'pending')
    def test_one_document_does_not_complete_six_document_requirement(self):
        rows=coverage.requirements('1. 更多中逐一打开隐私摘要、隐私政策、用户协议、个人信息收集清单、第三方信息共享清单和应用权限说明\n2. 返回首页')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'用户协议正文已打开且标题已核对'},
                              {'id':'document_policy','status':'observed','evidence':'隐私政策摘要已核对标题和正文'}],1)
        self.assertEqual(rows[0]['status'],'pending')
        self.assertEqual(next(r for r in rows if r['id']=='document_policy')['status'],'pending')
        coverage.record(rows,[{'id':'document_'+key,'status':'observed','evidence':name+'已实际打开并核对标题、正文滚动及返回'} for key,name in coverage.PRIVACY_DOCUMENT_CHECKS],2)
        self.assertEqual(rows[0]['status'],'observed')

    def test_log_upload_waiting_for_verification_is_not_observed(self):
        rows=coverage.requirements('1. 检查版本及日志上报')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'版本与备案已核对，日志上报接口结果待独立验证'}],1)
        self.assertEqual(rows[0]['status'],'pending')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'已点击首页标签，下一张截图即将核对根导航及账号上下文'}],2)
        self.assertEqual(rows[0]['status'],'pending')

    def test_partial_survey_editor_does_not_pass_all_field_types(self):
        rows=coverage.requirements('1. 新版编辑器按配置逐项填写文本、数字、单/多选、机器人需求、楼层范围、电梯品牌、货架尺寸、坡道和图片。\n2. 覆盖字段联动、条件显隐与取消\n3. 返回首页')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'安装场景工厂、总量1及T系列1已回填'},{'id':'step_2','status':'observed','evidence':'需求开关已从否切到是，已核对联动'}],1)
        self.assertEqual(rows[0]['status'],'pending');self.assertEqual(rows[1]['status'],'pending');self.assertEqual(rows[-1]['id'],'step_3')
        updates=[{'id':'survey_'+key,'status':'observed','evidence':'本次已实际填写并核对对应字段结果；最小/最大/到达楼层、添加及删除楼栋、货架尺寸、媒体取消均已验证'} for key,_ in coverage.SURVEY_EDITOR_CHECKS+coverage.SURVEY_COMPLETION_CHECKS]
        next(r for r in updates if r['id']=='survey_media').update(status='blocked',evidence='当前场景没有图片字段，保留未覆盖及场景证据')
        coverage.record(rows,updates,2)
        self.assertEqual(rows[0]['status'],'blocked')
        self.assertEqual(rows[1]['status'],'blocked')

    def test_draft_does_not_certify_formal_submission(self):
        rows=coverage.requirements('1. 分别保存草稿及正式提交，核对接口及重新打开的数据')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'草稿保存已确认，POST edit返回610000成功'}],1)
        self.assertEqual(rows[0]['status'],'pending')

    def test_survey_cabinet_and_visible_building_button_are_not_shelf_and_floor_proof(self):
        rows=coverage.requirements('1. 新版编辑器按配置逐项填写全部字段')
        coverage.record(rows,[{'id':'survey_shelves','status':'observed','evidence':'擎朗货柜是选中，数量回填1'},
                              {'id':'survey_floors','status':'observed','evidence':'最大楼层1，到达楼层1，添加楼栋按钮可见'}],1)
        self.assertTrue(all(r['status']=='pending' for r in rows))

    def test_in_progress_filling_is_not_completed_evidence(self):
        rows=coverage.requirements('1. 完成全部表单字段')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'前几个字段已填写，正在逐项填写剩余内容'}],1)
        self.assertEqual(rows[0]['status'],'pending')

    def test_repeated_old_observations_do_not_create_unlimited_wait(self):
        import io
        from PIL import Image
        from devicecheck.ai import ai_operator
        from devicecheck.vision import visual_flow
        from tests.ai.test_ai_operator import Device
        out=io.BytesIO();Image.new('RGB',(1080,2400)).save(out,format='PNG')
        def answer(*args,**kwargs):return {'value':{'action':'done','observations':[{'id':'step_2','status':'observed','evidence':'首页导航已选中且首页已完成加载'}]}}
        with patch.object(ai_operator,'observe',side_effect=TimeoutError('source timeout')),patch.object(visual_flow,'suppress_debug_overlay'),patch.object(visual_flow,'AndroidVisual') as transport,patch.object(visual_flow.midscene_bridge,'query',side_effect=answer) as query,patch.object(ai_operator.cancellation.Control,'sleep'):
            transport.return_value.screenshot.return_value=out.getvalue()
            result=ai_operator.run(Device(),{'goal':'1. 检查模块入口\n2. 返回首页','share_page':True})
        self.assertEqual(result['termination'],'incomplete_workflow')
        self.assertEqual(query.call_count,4)
        self.assertEqual(len(result['steps']),1)

    def test_missing_pagination_evidence_cannot_pass_composite(self):
        rows=coverage.requirements('1. 检查刷新、分页和到底状态')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'重置筛选和滚动正常，加载到底未证实，仍需末尾标识'}],1)
        self.assertEqual(rows[0]['status'],'pending')

    def test_in_progress_survey_branch_is_not_complete(self):
        for evidence in ('字段联动进行中：题7已切换为是，正在查看展开的条件字段',
                         '本次测试图片上传回显成功；题8待继续用测试素材验证'):
            rows=coverage.requirements('1. 覆盖字段联动和图片限制')
            coverage.record(rows,[{'id':'step_1','status':'observed','evidence':evidence}],1)
            self.assertEqual(rows[0]['status'],'pending')

    def test_language_title_alone_does_not_verify_navigation(self):
        rows=[{'id':'language_日语','status':'pending','requirement':'日语选中项、根导航和功能入口'}]
        coverage.record(rows,[{'id':'language_日语','status':'observed','evidence':'日本語右侧对勾，标题言語，提示文案切换成功'}],1)
        self.assertEqual(rows[0]['status'],'pending')
        coverage.record(rows,[{'id':'language_日语','status':'observed','evidence':'日本語已选中，根导航显示ホーム、店舗，功能入口一般設定标题已核对'}],2)
        self.assertEqual(rows[0]['status'],'pending')
        coverage.record(rows,[{'id':'language_日语','status':'observed','evidence':'日本語已选中，根导航显示ホーム、店舗、メッセージ、マイページ；功能入口一般設定标题已核对'}],3)
        self.assertEqual(rows[0]['status'],'observed')
        rows=coverage.requirements('1. Español：每种语言分别执行完整导航链，核对根导航和功能入口')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'Español右侧对勾，标题Idioma，提示文案切换成功'}],1)
        self.assertEqual(rows[0]['status'],'pending')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'Español选中；根导航Inicio/Tienda/Mensaje/Mío实际显示；功能入口通用设置及标题Idioma核对并返回语言页'}],2)
        self.assertEqual(rows[0]['status'],'observed')
        rows[0]['status']='pending'
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'根导航需在下一步核对，历史返回记录为准暂记；功能入口标题Idioma'}],3)
        self.assertEqual(rows[0]['status'],'pending')
        coverage.record(rows,[{'id':'step_1','status':'blocked','evidence':'闭环进行中：根导航已核对，但尚未回语言页，闭环未完成'}],4)
        self.assertEqual(rows[0]['status'],'pending')

    def test_explicit_partial_blocker_cannot_be_reported_as_passed(self):
        rows=coverage.requirements('1. 检查无权限门店及返回')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'返回列表正常；无权限门店缺测试数据，无权限部分仍blocked，整体维持blocked记录'}],1)
        self.assertEqual(rows[0]['status'],'blocked')

    def test_report_periods_do_not_substitute_for_date_control(self):
        rows=coverage.requirements('1. /reportRecord 日期、报告类型或设备筛选\n2. 逐一切换当前页面实际提供的日报、周报、月报、年报\n3. 返回首页')
        coverage.record(rows,[{'id':'report_'+k,'status':'observed','evidence':'实际核对当前周期选中状态与统计内容'} for k in ('week','month','year')],1)
        self.assertEqual(rows[1]['status'],'observed')
        self.assertEqual(rows[0]['status'],'pending')
        coverage.record(rows,[{'id':'report_business','status':'observed','evidence':'实际选择送餐报告并恢复全部'}],2)
        self.assertEqual(rows[0]['status'],'pending')
        coverage.record(rows,[{'id':'report_date','status':'observed','evidence':'实际选择上一周并核对后恢复原日期'}],3)
        self.assertEqual(rows[0]['status'],'observed')
        self.assertEqual(rows[-1]['id'],'step_3')

    def test_each_nearby_filter_needs_separate_evidence(self):
        rows=coverage.requirements('1. 检查距离、机型、区域、任务数筛选\n2. 返回首页')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'距离与行政区选择并恢复原条件均成功'}],1)
        self.assertEqual([r['id'] for r in coverage.pending(rows)],['step_1','filter_distance','filter_model','filter_region','filter_task','step_2'])
        self.assertEqual(rows[-1]['id'],'step_2')
        coverage.record(rows,[{'id':'filter_'+key,'status':'observed','evidence':'实际选择、确认结果并恢复原筛选条件'} for key in ('distance','model','region','task')],2)
        self.assertEqual(rows[0]['status'],'observed')
        self.assertEqual(rows[0]['provenance'],'aggregated_explicit_filter_observations')

    def test_provisional_evidence_does_not_pass(self):
        rows=coverage.requirements('1. 核对设备归属')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':'设备编号非空，门店归属待后续核对'}],1)
        self.assertEqual(rows[0]['status'],'pending')
        coverage.record(rows,[{'id':'step_1','status':'blocked','evidence':'缺少可用设备，无法核对门店归属'}],2)
        self.assertEqual(rows[0]['status'],'blocked')

    def test_text_timeout_falls_back_without_replaying_action(self):
        from devicecheck.ai import ai_operator
        from devicecheck.vision import visual_flow
        from tests.ai.test_ai_operator import Device
        config={'goal':'检查呼叫任务页面','checkpoints':[],'share_page':True,'max_actions':3,'seconds':90,'data':{}}
        page=({'text':'测试页面','controls':[]},{},'<root/>','fingerprint')
        with patch.object(ai_operator,'observe',return_value=page),patch.object(visual_flow,'step',return_value={'action':'blocked','reason':'无可用机器人'}):
            device=Device()
            device.device_id='test-android'
            result=ai_operator.run(device,config,ask=Mock(side_effect=ValueError('AI 请求超时')))
        self.assertTrue(any(r['action']=='decision_timeout_to_visual' for r in result['recoveries']))
        self.assertEqual(result['steps'],[])

    def test_repeated_done_claim_cannot_complete_unobserved_workflow(self):
        from devicecheck.ai import ai_operator
        from devicecheck.vision import visual_flow
        from tests.ai.test_ai_operator import Device
        cfg={'goal':'1. 每种源码语言切换\n2. H5检查日、韩、法、泰、繁体','checkpoints':[],'share_page':True,'max_actions':5,'seconds':90,'data':{}}
        with patch.object(ai_operator,'observe',side_effect=TimeoutError('source timeout')),patch.object(visual_flow,'step',return_value={'action':'done','reason':'日语已核对','observations':[{'id':'step_1','status':'observed','evidence':'模型在done时自报通过不能作为证据'}]}),patch.object(ai_operator.cancellation.Control,'sleep'):
            result=ai_operator.run(Device(),cfg)
        self.assertEqual(result['termination'],'incomplete_workflow')
        self.assertTrue(all(r['status']=='pending' for r in result['coverage']))

    def test_japanese_does_not_complete_other_languages_or_h5(self):
        rows=coverage.requirements('1. 每种源码语言切换并检查\n2. H5检查日、韩、法、泰、繁体')
        coverage.record(rows,[{'id':'language_日语','status':'observed','evidence':'日本語已选中；根导航ホーム/店舗/ニュース/設定；功能入口共通設定已核对'}],2)
        self.assertEqual(len(coverage.pending(rows)),11)
        self.assertEqual(rows[2]['provenance'],'visual_model_observation')

    def test_no_evidence_does_not_count(self):
        rows=coverage.requirements('1. 检查登录\n2. 检查H5')
        coverage.record(rows,[{'id':'step_1','status':'observed','evidence':''}],1)
        self.assertEqual(len(coverage.pending(rows)),2)

class HealthTests(unittest.TestCase):
    def test_persistent_d_state_detected_without_appium(self):
        with patch.object(uia_health.subprocess,'run',return_value=Mock(returncode=0,stdout='STAT NAME\nD io.appium.uiautomator2.server\n')) as run,patch.object(uia_health.time,'sleep'):
            self.assertTrue(uia_health.blocked('adb','device'))
            self.assertEqual(run.call_count,2)

    def test_transient_d_state_not_treated_as_blocked(self):
        with patch.object(uia_health.subprocess,'run',side_effect=[Mock(returncode=0,stdout='D io.appium.uiautomator2.server'),Mock(returncode=0,stdout='S io.appium.uiautomator2.server')]),patch.object(uia_health.time,'sleep'):
            self.assertFalse(uia_health.blocked('adb','device'))

    def test_blocked_server_never_receives_source_request(self):
        call=Mock();e=Explorer(call,'sid','Android',Mock(),Mock())
        e.visual_source_fallback=True;e.native_health_probe=lambda:True
        with self.assertRaises(TimeoutError):e.source()
        call.assert_not_called()

class VideoBoundaryCoverageTests(unittest.TestCase):
    def test_blocked_image_limit_does_not_hide_pending_video_retry(self):
        from devicecheck.automation import workflow_coverage
        rows=workflow_coverage.requirements('1. 视频小文件、200MiB上下边界逐项核验\n2. 返回首页')
        for row in rows:
            if row['id'] in ('media_video_small','media_video_over'):row.update(status='observed',evidence='actual result')
            if row['id']=='step_1':row.update(status='blocked',evidence='some other boundary blocked')
        workflow_coverage.reconcile(rows)
        self.assertEqual(next(r for r in rows if r['id']=='step_1')['status'],'pending')
        self.assertEqual(next(r for r in rows if r['id']=='media_video_under_retry')['status'],'pending')

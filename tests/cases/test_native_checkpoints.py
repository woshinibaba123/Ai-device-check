import unittest
from unittest.mock import Mock, patch
from devicecheck.automation.automation import Explorer, parse_ui
from devicecheck.cases import case_runner as runner
from devicecheck.runtime import runtime_metrics as metrics


def page(body):
    return '<hierarchy>'+body+'</hierarchy>'


class NativeCheckpoints(unittest.TestCase):
    def test_recovery_and_field_check_require_matching_snapshots(self):
        account='<node package="com.example" class="android.widget.EditText" resource-id="login-account" text="{}"/>'
        before=page(account.format(''))
        after=page(account.format('updated'))
        target=('login-account',True,'field_value',lambda field:runner.input_matches(field,'updated'))
        for phase,expected,trees in [
            ('login_recovery',None,[after,after]),
            ('case_start_recovery',None,[before,after,after]),
            ('case_navigation',target,[before,after,after]),
            ('case_navigation',target,[before,before,before,before]),
        ]:
            with self.subTest(phase=phase,count=len(trees)):
                explorer=Explorer(Mock(),'s','Android',Mock(),Mock())
                explorer.app_package='com.example'
                explorer.source=Mock(side_effect=trees)
                clock=[0.]
                explorer.wait_for_read=lambda seconds:clock.__setitem__(0,clock[0]+seconds)
                reason=metrics.settled_source_reason.set(phase)
                token=metrics.native_step_target.set(expected)
                try:
                    with patch('time.monotonic',lambda:clock[0]):
                        self.assertEqual(explorer.settled_source(),trees[-1])
                finally:
                    metrics.native_step_target.reset(token)
                    metrics.settled_source_reason.reset(reason)
                self.assertEqual(explorer.source.call_count,len(trees))
                self.assertGreaterEqual(clock[0],.45)

    def test_prediction_metrics_and_fallback_after_loading(self):
        button='<node package="com.example" clickable="true" text="详情"/>'
        login='<node package="com.example" class="android.widget.EditText" resource-id="login-account"/>'
        web='<node package="com.example" class="android.webkit.WebView"/>'
        loading=page('<node class="android.widget.ProgressBar"/>')
        for target,body,channel,hit in [
            (('详情',False,'next_label_tap'),button,'native',True),
            (('详情',True,'next_label_assert'),login+button,'login',True),
            (('',False,'next_web'),web+button,'webview',True),
            (('详情',False,'next_label_tap'),button*2,'native',False),
            (('详情',True,'next_label_assert'),login.replace('/>',' password="true"/>')+button,'login',False),
        ]:
            with self.subTest(target=target,hit=hit):
                clock=[0.]
                def advance(seconds):
                    clock[0]+=seconds
                explorer=Explorer(Mock(),'s','Android',Mock(),Mock())
                explorer.app_package='com.example'
                explorer.wait_for_read=advance
                explorer.source=Mock(side_effect=[loading]+[page(body)]*3)
                recorder=Mock()
                recorder.call.side_effect=lambda operation,callback:callback()
                token=metrics.native_step_target.set(target)
                phase=metrics.settled_source_reason.set('case_navigation')
                record=metrics.recorder.set(recorder)
                try:
                    with patch('time.monotonic',lambda:clock[0]):
                        self.assertEqual(explorer.settled_source(),page(body))
                finally:
                    metrics.recorder.reset(record)
                    metrics.settled_source_reason.reset(phase)
                    metrics.native_step_target.reset(token)
                event=recorder.emit.call_args.kwargs
                self.assertEqual(event['channel'],channel)
                self.assertEqual(event['prediction_hit'],hit)
                self.assertEqual(event['reads'],3 if hit else 4)
                self.assertEqual(bool(event['fallback']),not hit)
                self.assertNotIn('详情',str(event))

    def test_navigation_rechecks_predicted_target_before_tapping(self):
        import json
        for disappears in (False,True):
            with self.subTest(disappears=disappears):
                clock=[0.]
                taps=[]
                reads=[]
                def advance(seconds):
                    clock[0]+=seconds

                def source():
                    advance(.209)
                    reads.append(metrics.native_step_target.get())
                    key='first'
                    if taps:
                        key='second'
                        if disappears and reads[-1]!=('second',False,'next_tap'):
                            key='other'
                    return page(f'<node package="com.example" clickable="true" resource-id="{key}" text="{key}"/>')

                explorer=Explorer(Mock(),'s','Android',Mock(),Mock())
                explorer.app_package='com.example'
                explorer.prepare_test_case=Mock()
                explorer.source=source
                explorer.wait_for_read=advance
                explorer.tap=lambda node:taps.append(node['id'])
                plan={'requires':[{'action':'assert','by':'id','value':'first'}],
                      'steps':[{'action':'tap','by':'id','value':'first'},
                               {'action':'tap','by':'id','value':'second'},
                               {'action':'assert','by':'id','value':'second'}]}
                case={'id':'Sheet1:4','sheet':'S','row':4,'title':'导航','group':'手机 App',
                      'priority':'P0','precondition':'','mobile':True,'steps':'导航',
                      'expected':'第二页','plan_text':json.dumps(plan)}
                with patch('time.monotonic',lambda:clock[0]):
                    row=runner.run(explorer,{'cases':[case]},
                                   {'start_from_current':True,'evidence_policy':'assertions'},
                                   Mock(),Mock(return_value=None),Mock(),lambda:False,advance)[0]
                self.assertEqual(reads.count(('second',False,'next_tap')),2,row)
                self.assertIn(('second',False,'tap'),reads)
                self.assertEqual(taps,['first'] if disappears else ['first','second'])
                self.assertEqual(row['result']=='pass',not disappears,row)

    def test_empty_value_is_not_a_fallback(self):
        for text,empty in [('历史昵称',False),('',True),('请输入昵称',True)]:
            node=parse_ui(page(f'<node class="android.widget.EditText" text="{text}" hint="请输入昵称"/>'))[-1]
            self.assertEqual(runner.input_matches(node,''),empty)

    def test_store_search_ignores_query_and_uses_child_bounds(self):
        search='<node class="android.widget.EditText" hint="搜索门店" bounds="[0,0][80,30]" text="{}"/>'
        row='<node clickable="true" bounds="[0,40][80,300]"><node text="目标" bounds="[0,40][80,60]"/></node>'
        e=Mock(platform='Android',device_id='')
        empty=parse_ui(page(search.format('目标')))
        results=parse_ui(page(search.format('目标')+row))
        observe=Mock(side_effect=[('',empty),('',results)])
        with patch.object(runner.login_flow,'dismiss_keyboard'):
            selected=runner.locate_store(e,parse_ui(page(search.format(''))),'目标',observe,Mock(),lambda:False)
        self.assertEqual(selected['bounds'],'[0,40][80,60]')
        e.type.assert_called_once()
        with self.assertRaises(runner.CaseEntryMissing):
            runner.store_row(parse_ui(page(row+row)),'目标')
        self.assertFalse(runner.store_opened(results,'目标'))

    def test_store_detail_requires_matching_title(self):
        tree=page('<node resource-id="robots-tab"/><node content-desc="其他"/>')
        self.assertFalse(runner.store_opened(parse_ui(tree),'目标'))
        self.assertTrue(runner.store_opened(parse_ui(tree.replace('其他','目标')),'目标'))

    def test_machine_number_and_merged_address(self):
        body=''.join(f'<node resource-id="staff-machine-{k}"/>' for k in ['model','image','store','status'])
        xml=page(body+'<node text="机器123"/><node content-desc="门店地址&#10;测试路"/>')
        runner.assert_staff_machine_info(lambda:xml,2,lambda:False,Mock(),expected_number='机器123')
        with patch.object(runner.time,'monotonic',side_effect=[0,0,3]):
            with self.assertRaisesRegex(runner.CaseBlocked,'staff-machine-number'):
                runner.assert_staff_machine_info(lambda:xml,2,lambda:False,Mock(),expected_number='另一台')

    def test_changed_bounds_require_new_observation(self):
        e=Explorer(Mock(),'s','Android',Mock(),Mock())
        e.app_package='app'
        xml=page('<node package="app" text="A" clickable="true" bounds="[0,0][80,30]"/>')
        e.wait_for_read=Mock()
        reason=metrics.settled_source_reason.set('before_step')
        token=metrics.native_step_target.set(('',False,'native_checkpoint'))
        try:
            for source,count in [(xml,3),(xml,1),(xml.replace('80','90'),3)]:
                e.source=Mock(return_value=source)
                e.settled_source()
                self.assertEqual(e.source.call_count,count)
        finally:
            metrics.native_step_target.reset(token)
            metrics.settled_source_reason.reset(reason)

    def test_stale_account_uses_one_fresh_lookup_before_write(self):
        xml=page('<node class="android.widget.EditText" resource-id="login-account" bounds="[1,1][2,2]"/>')
        e=Explorer(Mock(),'s','Android',Mock(),Mock())
        e.tap=Mock()
        e.source=e.wait_ui=Mock(return_value=xml)
        e.find=Mock(side_effect=[RuntimeError('no such element'),'new'])
        with patch('devicecheck.automation.automation.time.sleep'):
            e.type(None,'test',parse_ui(xml)[-1])
        self.assertIn('@resource-id',e.find.call_args.args[0]['value'])
        e.call.assert_called_once()
        self.assertEqual(e.call.call_args.args[2]['args'][0]['elementId'],'new')

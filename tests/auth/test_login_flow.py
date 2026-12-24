import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from devicecheck.automation.automation import Explorer, LoginBlocked, parse_ui
from devicecheck.auth import login_flow
from devicecheck.auth import login_probe

class Driver:
    def __init__(self, language='zh'):
        self.state='agreement';self.clicked=[];self.typed=[];self.checked=False;self.language=language
    def source(self):
        values={'agreement':[('button','同意并继续')], 'config':[('text','国家或区域'),('button','请选择'),('text','数据中心'),('button','请选择'),('button','下一步')], 'countries':[('edit','search'),('button','中国')], 'selected':[('text','国家或区域'),('button','中国'),('text','数据中心'),('text','中国数据中心'),('button','下一步')], 'verify':[('edit','账号'),('edit','验证码'),('button','账号密码登录')], 'password':[('edit','账号'),('password','密码'),('check',''),('button','登录')], 'done':[('button','首页')]}
        nodes=[]
        for kind,label in values[self.state]:
            cls={'button':'android.widget.Button','text':'android.widget.TextView','edit':'android.widget.EditText','password':'android.widget.EditText','check':'android.widget.CheckBox'}[kind]
            nodes.append(f'<node class="{cls}" text="{label}" clickable="{str(kind in ("button","check")).lower()}" password="{str(kind=="password").lower()}" checked="{str(self.checked).lower()}"/>')
        return '<hierarchy>'+''.join(nodes)+'</hierarchy>'
    def tap(self,node):
        label=node['label'];self.clicked.append(label)
        self.state={'同意并继续':'config','请选择':'countries','中国':'selected','下一步':'verify','账号密码登录':'password','登录':'done'}.get(label,self.state)
        if 'CheckBox' in node['kind']:self.checked=True
    def wait_ui(self):return self.source()
    def stopped(self):return False
    def log(self,*args):pass

class LoginFlowTests(unittest.TestCase):
    def test_keyboard_hide_skips_only_confirmed_hidden_ime(self):
        from unittest.mock import Mock
        for state,count in [(False,1),(True,2),(None,2),(RuntimeError('unavailable'),2)]:
            e=Explorer(Mock(side_effect=[state,None]),'test','Android',Mock(),Mock())
            e.device_id='test'
            login_flow.dismiss_keyboard(e)
            self.assertEqual(e.call.call_count,count)
            if count==2:self.assertTrue(e.call.call_args.args[1].endswith('/hide_keyboard'))


    def test_flutter_tab_suffix_confirms_existing_home(self):
        from unittest.mock import Mock
        e=Mock()
        e.source.return_value='<hierarchy><node class="android.widget.ImageView" content-desc="我的&#10;Tab 4 of 4" clickable="true"/></hierarchy>'
        self.assertIsNotNone(login_flow.ui_confirmation(e,{'by':'accessibility id','value':'我的'}))
        e.source.return_value='<hierarchy><node class="android.widget.EditText" password="true"/><node text="我的&#10;Tab 4 of 4"/></hierarchy>'
        self.assertIsNone(login_flow.ui_confirmation(e,{'by':'accessibility id','value':'我的'}))

    def test_semantics_button_and_text_child_are_one_mode_switch(self):
        source='<hierarchy><node class="android.widget.Button" clickable="true"><node class="android.view.View" resource-id="flutter.shared.text"><node class="android.widget.TextView" text="账号密码登录"/></node></node></hierarchy>'
        nodes=parse_ui(source)
        raw=[n for n in nodes if login_flow.normalized(n['label']) in login_flow.PASSWORD]
        self.assertEqual(len(raw),2)
        matches=login_flow.matching(nodes,login_flow.PASSWORD)
        self.assertEqual(len(matches),1);self.assertTrue(matches[0]['clickable'])

    def test_separate_mode_buttons_remain_ambiguous(self):
        source='<hierarchy><node class="android.widget.Button" clickable="true" text="账号密码登录"/><node class="android.widget.Button" clickable="true" text="账号密码登录"/></hierarchy>'
        self.assertEqual(len(login_flow.matching(parse_ui(source),login_flow.PASSWORD)),2)

    def test_success_probe_precedes_unavailable_post_submit_ui(self):
        from tests.automation.test_automation import FakeDriver
        from unittest.mock import Mock
        d=FakeDriver(login=True)
        exp=Explorer(d,'s','Android',lambda *a:None,lambda *a:self.fail('login capture'))
        exp.login_probe=Mock();exp.login_probe.read.side_effect=lambda:d.state=='A'
        with patch('devicecheck.auth.login_flow.fill_account',side_effect=lambda exp,account,sel:exp.type(exp.find({'by':'xpath','value':parse_ui(exp.source())[1]['path']}),account)),patch('devicecheck.auth.login_flow.prepare'),patch('devicecheck.auth.login_flow.agree_checkbox'),patch('devicecheck.auth.login_flow.agree_dialog',side_effect=RuntimeError('AccessibilityNodeInfo unavailable')):
            result=exp.login({'enabled':True,'flow':'keenon_china','account':'test','password':'secret'})
        self.assertEqual(result['confirmation'],'login_api_success_callback')

    def test_all_prelogin_pages_and_skip_data_center(self):
        d=Driver()
        with patch('devicecheck.auth.login_flow.time.sleep'):login_flow.prepare(d)
        self.assertEqual(d.clicked,['同意并继续','请选择','中国','下一步'])
        self.assertEqual(d.state,'verify')
        d.state='password'
        login_flow.agree_checkbox(d)
        self.assertTrue(d.checked)
        login_flow.agree_checkbox(d)
        self.assertEqual(d.clicked.count(''),1)
    def test_login_agreement_tap_must_change_checked_state(self):
        driver=Driver()
        driver.state='password'
        with patch.object(driver,'tap') as tap, patch('devicecheck.auth.login_flow.time.sleep'):
            with self.assertRaisesRegex(LoginBlocked,'未确认勾选状态'):
                login_flow.agree_checkbox(driver)
        tap.assert_called_once()

    def test_existing_password_screen_does_not_repeat_steps(self):
        d=Driver();d.state='password';login_flow.prepare(d);self.assertFalse(d.clicked)

    def test_merged_login_page_with_password_switch_below_keyboard(self):
        d=Driver()
        d.source=lambda: ('<hierarchy><node resource-id="login-settings" text="中国"/>'
                          '<node resource-id="login-account" class="android.widget.EditText"/>'
                          '<node resource-id="login-verification-code" class="android.widget.EditText"/>'
                          '</hierarchy>')
        self.assertTrue(login_flow.is_login_page(parse_ui(d.source())))
        login_flow.prepare(d)
        self.assertEqual(d.clicked,[])

    def test_login_settings_waits_for_bottom_sheet_before_returning_source(self):
        from unittest.mock import Mock
        opened='<hierarchy><node resource-id="login-config-country" text="中国"/></hierarchy>'
        login=('<hierarchy><node resource-id="login-settings" text="中国" '
               'clickable="true" bounds="[58,125][913,173]"/></hierarchy>')
        e=Mock()
        e.platform='Android';e.base='/session/test';e.stopped.return_value=False
        e.wait_ui.return_value=login
        e.source.side_effect=[login,opened]
        sleep=Mock()
        login_flow.open_login_settings(e)
        self.assertEqual(login_flow.wait_login_settings(e,sleep),opened)
        self.assertEqual([call[0] for call in e.method_calls[:3]],['call','wait_ui','tap'])
        self.assertEqual(e.tap.call_args.args[0]['bounds'],'[58,125][106,173]')
        sleep.assert_called_once()
    def test_unknown_screen_stops(self):
        d=Driver();d.state='done'
        with self.assertRaises(LoginBlocked):login_flow.prepare(d)
    def test_probe_does_not_store_credentials_or_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);file=root/login_probe.REPOSITORY;file.parent.mkdir(parents=True)
            file.write_text("success?.call(ResultBean.event(true));\nsuccess?.call(ResultBean.event(true));\n  /// 医疗账号登录后校验\nother")
            name=login_probe.instrument(root)
            self.assertIn(name,file.read_text());self.assertEqual(file.read_text().count('writeAsStringSync'),2)
            self.assertNotIn('accessToken',file.read_text());self.assertNotIn('password',file.read_text())
    def test_changed_source_blocks_instrumentation(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):login_probe.validate(Path(tmp))
    def test_stale_event_reset_and_business_success(self):
        calls=[]
        def command(args):
            calls.append(args)
            return {'ok':True,'output':'{"success":true}' if 'cat' in args else ''}
        p=login_probe.Probe('Android','emulator-1','com.example','devicecheck-login-'+'a'*32+'.json',command,'adb')
        p.reset();self.assertIn('rm',calls[0]);self.assertTrue(p.read())

    def test_interface_callback_confirms_without_page_marker(self):
        from tests.automation.test_automation import FakeDriver
        from unittest.mock import Mock
        d=FakeDriver(login=True)
        exp=Explorer(d,'s','Android',lambda *a:None,lambda *a:self.fail('login capture'))
        exp.login_probe=Mock();exp.login_probe.read.return_value=True
        with patch('devicecheck.auth.login_flow.fill_account',side_effect=lambda exp,account,sel:exp.type(exp.find({'by':'xpath','value':parse_ui(exp.source())[1]['path']}),account)),patch('devicecheck.auth.login_flow.prepare'),patch('devicecheck.auth.login_flow.agree_checkbox'),patch('devicecheck.auth.login_flow.agree_dialog'):
            result=exp.login({'enabled':True,'flow':'keenon_china','account':'test','password':'secret'})
        self.assertEqual(result['confirmation'],'login_api_success_callback')
        exp.login_probe.reset.assert_called_once()

    def test_interface_callback_required_even_if_home_visible(self):
        from tests.automation.test_automation import FakeDriver
        from unittest.mock import Mock
        d=FakeDriver(login=True)
        exp=Explorer(d,'s','Android',lambda *a:None,lambda *a:None)
        exp.login_probe=Mock();exp.login_probe.read.return_value=False
        import itertools
        clock=itertools.count(0,31)
        with patch('devicecheck.auth.login_flow.fill_account',side_effect=lambda exp,account,sel:exp.type(exp.find({'by':'xpath','value':parse_ui(exp.source())[1]['path']}),account)),patch('devicecheck.auth.login_flow.prepare'),patch('devicecheck.auth.login_flow.agree_checkbox'),patch('devicecheck.auth.login_flow.agree_dialog'),patch('devicecheck.automation.automation.time.monotonic',side_effect=lambda:next(clock)),patch('devicecheck.automation.automation.time.sleep'):
            with self.assertRaises(LoginBlocked):exp.login({'enabled':True,'flow':'keenon_china','account':'test','password':'secret','success':{'value':'首页'}})

    def test_password_switch_hides_keyboard_before_click(self):
        import itertools
        d=Driver();d.state='verify';d.platform='Android';d.base='/session/s';events=[]
        d.call=lambda *args:events.append('hide_keyboard')
        original=d.tap
        def tap(node):
            self.assertIn('hide_keyboard',events)
            events.append('tap');original(node)
        d.tap=tap
        ticks=itertools.count()
        with patch('devicecheck.auth.login_flow.time.sleep'),patch('devicecheck.auth.login_flow.time.monotonic',side_effect=lambda:next(ticks)*.5):
            login_flow.ensure_password(d)
        self.assertEqual(d.state,'password');self.assertEqual(events.count('tap'),1)

    def test_app_account_query_error_is_reported(self):
        d=Driver();d.platform='Android';d.base='/session/s';d.call=lambda *a:None
        d.source=lambda:'<hierarchy><node class="android.widget.TextView" text="Unable to check account. Please retry"/></hierarchy>'
        with self.assertRaisesRegex(LoginBlocked,'账号信息获取失败'):
            login_flow.ensure_password(d)

    def test_plain_verification_field_is_never_used_as_password(self):
        from devicecheck.automation.automation import parse_ui
        d=Driver();d.state='verify'
        self.assertIsNone(login_flow.password_field(parse_ui(d.source())))

    def test_visible_password_is_detected_before_any_mode_switch(self):
        d=Driver();d.state='password';d.platform='Android'
        account='<node class="android.widget.EditText" resource-id="login-account"/>'
        edit='<node class="android.widget.EditText" bounds="[10,10][100,60]" text="fixture-value"'
        for controls in (
            '<node resource-id="login-password">'+edit+'/></node>',
            edit+' hint="请输入密码"/>',
            edit+'/><node class="android.widget.Button" text="验证码登录"/>',
        ):
            with self.subTest(controls=controls):
                d.source=lambda:'<hierarchy>'+account+controls+'</hierarchy>'
                field=login_flow.ensure_password(d)
                self.assertEqual(field['label'],'fixture-value')
                self.assertFalse(field['secure'])
                self.assertEqual(d.clicked,[])

    def test_account_value_is_confirmed_before_continuing(self):
        from unittest.mock import Mock
        exp=Mock();exp.base='/session/s';exp.stopped.return_value=False
        exp.find.return_value='account';exp.call.return_value='test-account'
        with patch('devicecheck.auth.login_flow.time.sleep'):
            login_flow.fill_account(exp,'test-account',{'by':'id','value':'account'})
        exp.type.assert_called_once_with('account','test-account',None)
        self.assertGreaterEqual(exp.call.call_count,2)
        exp.tap.assert_not_called()
        self.assertNotIn('test-account',str(exp.log.call_args_list))

    def test_empty_account_field_blocks_mode_switch(self):
        from unittest.mock import Mock
        import itertools
        exp=Mock();exp.base='/session/s';exp.stopped.return_value=False
        exp.find.return_value='account';exp.call.return_value=''
        ticks=itertools.count()
        with patch('devicecheck.auth.login_flow.time.sleep'),patch('devicecheck.auth.login_flow.time.monotonic',side_effect=lambda:next(ticks)*.5):
            with self.assertRaisesRegex(LoginBlocked,'账号输入内容未能确认'):
                login_flow.fill_account(exp,'test-account',{'by':'id','value':'account'})
        exp.tap.assert_not_called()
        self.assertLessEqual(exp.type.call_count,2)

class FreshAccountReadTests(unittest.TestCase):
    def test_stale_lookup_does_not_repeat_account_write(self):
        from unittest.mock import Mock
        exp=Mock()
        exp.base='/session/test'
        exp.stopped.return_value=False
        exp.source.return_value='<hierarchy><node resource-id="login-account" class="android.widget.EditText"/></hierarchy>'
        exp.find.side_effect=[RuntimeError('no such element'),'fresh','fresh']
        exp.call.return_value='example'
        with patch('devicecheck.auth.login_flow.time.sleep'):
            login_flow.fill_account(exp,'example')
        exp.type.assert_called_once()
        self.assertEqual(exp.find.call_count,3)

    def test_focus_rebuild_uses_current_account_xpath(self):
        from unittest.mock import Mock
        from devicecheck.automation.automation import ELEMENT
        driver=Mock(return_value={ELEMENT:'fresh'})
        explorer=Explorer(driver,'s','Android',lambda _:None,lambda *args:None)
        explorer.wait_ui=Mock(return_value=(
            '<hierarchy><node/><node resource-id="login-account">'
            '<node class="android.widget.EditText"/></node></hierarchy>'))
        node={'path':'/hierarchy[1]/node[1]','bounds':'[0,0][100,100]',
              'id':'login-account'}
        with patch('devicecheck.automation.automation.time.sleep'):
            explorer.type('stale','test-value',node)
        driver.assert_any_call('POST','/session/s/element',{
            'using':'xpath','value':'/hierarchy[1]/node[2]/node[1]'})

    def test_prefilled_other_account_resolves_by_flutter_id_before_text_guessing(self):
        xml='<hierarchy><node resource-id="login-account"><node class="android.widget.EditText" text="previous@example.test"/></node><node class="android.widget.EditText" hint="账号"/></hierarchy>'
        chosen=login_flow.account_field(parse_ui(xml),'current@example.test')
        self.assertEqual(chosen['path'],'/hierarchy[1]/node[1]/node[1]')

    def test_slow_native_typing_still_allows_two_confirmed_reads(self):
        from unittest.mock import Mock,patch
        from devicecheck.auth import login_flow
        exp=Mock();exp.base='/session/s';exp.stopped.return_value=False
        exp.find.return_value='account';exp.call.return_value='test-account'
        with patch('devicecheck.auth.login_flow.time.sleep'),patch('devicecheck.auth.login_flow.time.monotonic',side_effect=[0,0,0,25,26]):
            login_flow.fill_account(exp,'test-account',{'by':'id','value':'account'})
        exp.type.assert_called_once()
        self.assertEqual(exp.call.call_count,2)

    def test_rebuilt_flutter_element_uses_fresh_field_value(self):
        from unittest.mock import Mock,patch
        from devicecheck.auth import login_flow
        exp=Mock();exp.stopped.return_value=False;exp.find.return_value='stale'
        exp.source.return_value='<hierarchy><node class="android.widget.EditText" text="test-account"/></hierarchy>'
        exp.call.return_value=''
        with patch('devicecheck.auth.login_flow.time.sleep'):
            login_flow.fill_account(exp,'test-account')
        exp.type.assert_called_once()
        self.assertNotIn('test-account',str(exp.log.call_args_list))

class PostLoginReadinessTests(unittest.TestCase):
    def test_ui_login_enters_store_before_confirming_home(self):
        from tests.automation.test_automation import FakeDriver
        for preferred,selected in (('', '第一门店'),('第二门店','第二门店'),('未显示的门店','第一门店')):
            with self.subTest(preferred=preferred):
                d=FakeDriver(login=True)
                source=d.source
                notice=('<node content-desc="发版公告&#10;通知" clickable="true">'
                        '<node class="android.widget.Button" content-desc="Close" clickable="true"/></node>')
                picker=('<hierarchy><node text="切換門店"/>'
                        '<node text="請選擇您要登錄的門店:"/>'
                        '<node text="取消" clickable="true"/>'
                        '<node text="第一门店" bounds="[25,300][500,389]"/>'
                        '<node text="第二门店" bounds="[25,389][500,477]"/></hierarchy>')
                d.source=lambda:picker if d.state=='picker' else (
                    picker.replace('<hierarchy>','<hierarchy>'+notice) if d.state=='notice' else source())
                exp=Explorer(d,'s','Android',lambda *a:None,lambda *a:None)
                exp.login_store_options=(preferred,'')

                def tap(node):
                    label=node['label']
                    d.clicked.append(label)
                    if label=='登录':d.state='notice'
                    elif label=='Close':d.state='picker'
                    elif label==selected:d.state='A'

                exp.tap=tap
                with patch('devicecheck.automation.automation.time.sleep'),patch('devicecheck.auth.login_flow.prepare'),patch(
                        'devicecheck.auth.login_flow.fill_account'),patch('devicecheck.auth.login_flow.dismiss_keyboard'):
                    result=exp.login({'enabled':True,'flow':'keenon_china','account':'test',
                                      'password':'secret','verification':'ui',
                                      'success':{'by':'label','value':'首页'}})
                self.assertEqual(result['status'],'confirmed')
                self.assertEqual(d.clicked.count(selected),1)
                self.assertNotIn('取消',d.clicked)
                self.assertLess(d.clicked.index('Close'),d.clicked.index(selected))

    def test_post_login_waits_for_store_picker_to_close(self):
        from unittest.mock import Mock
        picker=('<hierarchy><node text="切换门店"/><node text="请选择您要登录的门店"/>'
                '<node text="测试门店" clickable="true"/></hierarchy>')
        exp=Mock()
        exp.stopped.return_value=False
        exp.app_package=''
        exp.login_store_options=()
        exp.route_reader=None
        exp.source.side_effect=[picker,picker,'<hierarchy><node text="首页" clickable="true"/></hierarchy>']
        login_flow.wait_post_login(exp,Mock())
        exp.tap.assert_called_once()
        self.assertEqual(exp.tap.call_args.args[0]['label'],'测试门店')

    def test_clickable_loading_surface_is_not_ready(self):
        from unittest.mock import Mock
        from devicecheck.auth import login_flow
        from tests.automation.test_automation import A
        exp=Mock();exp.stopped.return_value=False
        exp.source.side_effect=['<hierarchy><node class="android.view.View" clickable="true"/></hierarchy>',A]
        exp.route_reader.read.side_effect=['/login','/main']
        sleep=Mock();login_flow.wait_post_login(exp,sleep)
        sleep.assert_called_once()
        self.assertEqual(exp.source.call_count,2)

class CountryLoadingTests(unittest.TestCase):
    def test_waits_for_country_picker_to_finish_opening(self):
        class Delayed(Driver):
            def __init__(self):super().__init__();self.loading=0
            def tap(self,node):
                super().tap(node)
                if node['label']=='请选择':self.loading=2
            def source(self):
                if self.loading:
                    self.loading-=1
                    return '<hierarchy><node class="android.widget.Button" text="Next" clickable="true"/></hierarchy>'
                return super().source()
        d=Delayed()
        with patch('devicecheck.auth.login_flow.time.sleep'):login_flow.prepare(d)
        self.assertEqual(d.state,'verify');self.assertIn('中国',d.clicked)

class AsyncModeSwitchTests(unittest.TestCase):
    def test_slow_click_keeps_a_response_window(self):
        now=[0.0]
        d=Driver();d.state='verify';d.platform='Android';d.base='/session/s';d.call=lambda *args:None
        original=d.tap
        def tap(node):
            now[0]+=60
            original(node)
        d.tap=tap
        with patch('devicecheck.auth.login_flow.time.monotonic',side_effect=lambda:now[0]),patch('devicecheck.auth.login_flow.time.sleep',side_effect=lambda seconds:now.__setitem__(0,now[0]+seconds)):
            login_flow.ensure_password(d)
        self.assertEqual(d.state,'password')
        self.assertEqual(d.clicked,['账号密码登录'])

    def test_does_not_cancel_slow_account_query_by_clicking_twice(self):
        now=[0.0];pending=[None]
        d=Driver();d.state='verify';d.platform='Android';d.base='/session/s';d.call=lambda *args:None
        source=d.source
        def read():
            if pending[0] is not None and now[0]>=pending[0]+10:d.state='password'
            return source()
        def tap(node):
            d.clicked.append(node['label'])
            if node['label']=='账号密码登录':pending[0]=now[0]
        d.source=read;d.tap=tap
        with patch('devicecheck.auth.login_flow.time.monotonic',side_effect=lambda:now[0]),patch('devicecheck.auth.login_flow.time.sleep',side_effect=lambda seconds:now.__setitem__(0,now[0]+seconds)):
            login_flow.ensure_password(d)
        self.assertEqual(d.clicked,['账号密码登录'])
        self.assertEqual(d.state,'password')

class AccountFocusOrderTests(unittest.TestCase):
    def test_account_blurs_before_password_switch(self):
        d=Driver();d.state='verify';d.platform='Android';d.base='/session/s'
        d.call=lambda *a:None
        original_source=d.source
        d.source=lambda:original_source().replace('class="android.widget.EditText"', 'bounds="[10,10][100,60]" class="android.widget.EditText"')
        original_tap=d.tap;events=[]
        def tap(node):
            events.append(node['label'])
            if node['label']=='账号密码登录':self.assertIn('验证码',events)
            original_tap(node)
        d.tap=tap
        with patch('devicecheck.auth.login_flow.time.sleep'):
            login_flow.ensure_password(d)
        self.assertEqual(events[:2],['验证码','账号密码登录'])
        self.assertEqual(d.state,'password')

class LoginFailureEvidenceTests(unittest.TestCase):
    def test_failure_code_is_reported_without_response_body(self):
        def command(args):return {'ok':True,'output':'{"success":false,"code":610123}'}
        probe=login_probe.Probe('Android','emulator-1','com.example','devicecheck-login-'+'a'*32+'.json',command,'adb')
        with self.assertRaisesRegex(LoginBlocked,'610123'):
            probe.read()

class CachedProbeIntegrityTests(unittest.TestCase):
    def test_old_apk_cannot_be_reused_with_new_marker(self):
        import tempfile, zipfile
        from devicecheck.auth import login_probe
        from pathlib import Path
        marker='devicecheck-login-'+'a'*32+'.json'
        with tempfile.TemporaryDirectory() as folder:
            apk=Path(folder)/'app-debug.apk'
            with zipfile.ZipFile(apk,'w') as archive:archive.writestr('assets/flutter_assets/kernel_blob.bin',b'old app without observer')
            with self.assertRaisesRegex(ValueError,'与登录观察器不一致'):login_probe.verify_apk_probe(apk,marker)
            with zipfile.ZipFile(apk,'w') as archive:archive.writestr('assets/flutter_assets/kernel_blob.bin',b'kernel '+marker.encode())
            self.assertTrue(login_probe.verify_apk_probe(apk,marker))

class OnboardingVerificationTests(unittest.TestCase):
    def test_two_home_layers_are_removed_before_success(self):
        from unittest.mock import Mock,patch
        from devicecheck.auth import login_flow
        e=Mock();e.stopped.return_value=False
        e.source.side_effect=[
            '<hierarchy><node text="skip" clickable="true"/><node text="Click here to view the information"/><node text="Next" clickable="true"/></hierarchy>',
            '<hierarchy><node text="skip" clickable="true"/></hierarchy>',
            '<hierarchy><node text="Home"/></hierarchy>',
            '<hierarchy><node text="Home"/></hierarchy>']
        with patch('devicecheck.auth.login_flow.time.sleep'):login_flow.dismiss_onboarding(e)
        self.assertEqual([c.args[0]['label'] for c in e.tap.call_args_list],['skip','skip'])

    def test_stuck_guide_cannot_be_reported_cleared(self):
        from unittest.mock import Mock,patch
        from devicecheck.auth import login_flow
        import itertools
        from devicecheck.automation.automation import LoginBlocked
        e=Mock();e.stopped.return_value=False
        e.source.return_value='<hierarchy><node text="Click here to view the information"/><node text="Next" clickable="true"/></hierarchy>'
        ticks=itertools.count()
        with patch('devicecheck.auth.login_flow.time.sleep'),patch('devicecheck.auth.login_flow.time.monotonic',side_effect=lambda:next(ticks)):
            with self.assertRaisesRegex(LoginBlocked,'引导弹层仍未关闭'):login_flow.dismiss_onboarding(e)
        self.assertFalse(any('已清理完毕' in str(c) for c in e.log.call_args_list))

class SemanticLoginRegressionTests(unittest.TestCase):
    def test_generated_xpath_keeps_input_node_for_native_replacement(self):
        from unittest.mock import Mock
        exp=Mock();exp.base='/session/s';exp.stopped.return_value=False
        exp.source.return_value='<hierarchy><node class="android.widget.EditText" hint="Enter account" bounds="[10,20][200,60]"/></hierarchy>'
        exp.find.return_value='account';exp.call.return_value='test-account'
        with patch('devicecheck.auth.login_flow.time.sleep'):
            login_flow.fill_account(exp,'test-account',{'by':'xpath','value':'/hierarchy[1]/node[1]'})
        node=exp.type.call_args.args[2]
        self.assertTrue(node['editable']);self.assertEqual(node['bounds'],'[10,20][200,60]')

    def test_mode_switch_resolves_after_keyboard_dismissal_and_clicks_element(self):
        from unittest.mock import Mock
        exp=Mock();exp.platform='Android';exp.base='/session/s';exp.stopped.return_value=False
        exp._account_focus_settled=True
        verify='<hierarchy><node class="android.widget.EditText"/><node class="android.widget.EditText"/><node class="android.widget.Button" clickable="true" text="login by pwd" bounds="[10,100][200,150]"/></hierarchy>'
        password='<hierarchy><node class="android.widget.EditText" password="true"/></hierarchy>'
        state={'clicked':False};exp.source.side_effect=lambda:password if state['clicked'] else verify
        exp.find.return_value='fresh-switch'
        def call(method,path,data):
            if path.endswith('/fresh-switch/click'):state['clicked']=True
        exp.call.side_effect=call
        now=[0.0]
        with patch('devicecheck.auth.login_flow.time.monotonic',side_effect=lambda:now[0]),patch('devicecheck.auth.login_flow.time.sleep',side_effect=lambda seconds:now.__setitem__(0,now[0]+seconds)):
            login_flow.ensure_password(exp)
        self.assertTrue(state['clicked']);exp.tap.assert_not_called()
        exp.find.assert_called_with({'by':'xpath','value':'/hierarchy[1]/node[3]'})

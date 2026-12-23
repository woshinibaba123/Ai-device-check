import unittest,itertools
from unittest.mock import Mock,patch
from devicecheck.auth import login_flow
from devicecheck.automation.automation import LoginBlocked
EMPTY='<hierarchy/>'
PASS='<hierarchy><node class="android.widget.EditText"/><node class="android.widget.EditText" password="true"/></hierarchy>'
VERIFY='<hierarchy><node class="android.widget.EditText"/><node class="android.widget.EditText"/><node class="android.widget.Button" text="账号密码登录"/></hierarchy>'
class LoginRefreshTests(unittest.TestCase):
 def explorer(self):
  e=Mock();e.stopped.return_value=False;e.base='/session/s';return e
 def test_empty_frame_then_password_does_not_trigger_rewrite(self):
  e=self.explorer();e.source.side_effect=[EMPTY,EMPTY,PASS]
  with patch('devicecheck.auth.login_flow.time.sleep'):nodes=login_flow.wait_login_snapshot(e)
  self.assertIsNotNone(login_flow.password_field(nodes));e.type.assert_not_called()
 def test_actual_verify_mode_is_recognized(self):
  e=self.explorer();e.source.return_value=VERIFY
  self.assertIsNone(login_flow.password_field(login_flow.wait_login_snapshot(e)))
 def test_persistent_empty_frame_blocks_without_input(self):
  e=self.explorer();e.source.return_value=EMPTY;ticks=itertools.count()
  with patch('devicecheck.auth.login_flow.time.sleep'),patch('devicecheck.auth.login_flow.time.monotonic',side_effect=lambda:next(ticks)):
   with self.assertRaisesRegex(LoginBlocked,'未将其判为验证码模式'):login_flow.wait_login_snapshot(e,2)
  e.type.assert_not_called()
 def test_account_locator_waits_for_refreshed_tree(self):
  e=self.explorer();e.source.side_effect=[EMPTY,'<hierarchy><node class="android.widget.EditText"/></hierarchy>','<hierarchy><node class="android.widget.EditText"/></hierarchy>'];e.find.return_value='account';e.call.return_value='synthetic-account'
  with patch('devicecheck.auth.login_flow.time.sleep'):login_flow.fill_account(e,'synthetic-account')
  e.type.assert_called_once()
class TargetedAccountRetryTests(unittest.TestCase):
 def test_failed_ime_input_retries_field_then_requires_readback(self):
  import itertools
  e=Mock();e.stopped.return_value=False;e.base='/session/s';e.find.return_value='field';state={'value':''}
  def call(method,path,data=None):
   if method=='POST' and path.endswith('/value'):state['value']=data['text']
   return state['value']
  e.call.side_effect=call;ticks=itertools.count()
  with patch('devicecheck.auth.login_flow.time.sleep'),patch('devicecheck.auth.login_flow.time.monotonic',side_effect=lambda:next(ticks)):
   login_flow.fill_account(e,'synthetic-account',{'by':'id','value':'account'})
  e.type.assert_called_once();self.assertEqual(state['value'],'synthetic-account')
  self.assertNotIn('synthetic-account',str(e.log.call_args_list))
class SharedSessionGateTests(unittest.TestCase):
 def test_login_at_start_recovers_before_returning_page(self):
  e=Mock();e.app_package='';e.source=Mock(side_effect=[VERIFY,'<hierarchy><node text="门店"/></hierarchy>']);original=e.source;events=[]
  with patch('devicecheck.auth.login_flow.recover_saved_session',return_value={'status':'confirmed'}) as recover:
   login_flow.install_session_recovery(e,{'account':'original'},Mock(),events.append)
   self.assertIn('门店',e.source())
  self.assertEqual(original.call_count,2);recover.assert_called_once()
  self.assertEqual(events,[{'status':'confirmed','attempt':1}])
 def test_business_form_is_not_treated_as_login(self):
  e=Mock();e.app_package='';xml='<hierarchy><node class="android.widget.EditText"/><node text="保存"/></hierarchy>';e.source=Mock(return_value=xml)
  with patch('devicecheck.auth.login_flow.recover_saved_session') as recover:
   login_flow.install_session_recovery(e,{},Mock())
   self.assertEqual(e.source(),xml)
  recover.assert_not_called()
 def test_internal_login_reads_do_not_reenter_and_attempts_are_bounded(self):
  e=Mock();e.app_package='';e.source=Mock(return_value=VERIFY)
  calls=[]
  def recover(*args):
   calls.append(e.source());return {'status':'confirmed'}
  with patch('devicecheck.auth.login_flow.recover_saved_session',side_effect=recover):
   login_flow.install_session_recovery(e,{'account':'original'},Mock())
   for _ in range(2):e.recover_login()
   with self.assertRaises(LoginBlocked):e.recover_login()
  self.assertEqual(calls,[VERIFY,VERIFY])
 def test_missing_account_stops_recovery_without_spending_attempts(self):
  e=Mock();e.app_package='';e.source=Mock(return_value=VERIFY)
  with patch('devicecheck.auth.login_flow.recover_saved_session') as recover:
   login_flow.install_session_recovery(e,{},Mock())
   with self.assertRaisesRegex(LoginBlocked,'缺少原测试账号'):e.source()
   with self.assertRaisesRegex(LoginBlocked,'缺少原测试账号'):e.recover_login()
  recover.assert_not_called()
  self.assertIn('缺少原测试账号',e.login_recovery_terminal)
 def test_foreign_login_and_password_settings_are_not_login_surfaces(self):
  self.assertFalse(login_flow.is_login_page([{'package':'other','label':'登录','editable':True}],'tested'))
  self.assertFalse(login_flow.is_login_page([{'label':'重置密码','editable':True}]))

class SavedSessionRecoveryTests(unittest.TestCase):
 def test_installed_app_falls_back_to_builtin_ui_confirmation(self):
  e=Mock();e.secrets=[];e.login_probe=None;e.login.return_value={'status':'confirmed'}
  cfg={'account':'test','password':'password','flow':'keenon_china','verification':'observer'}
  with patch('devicecheck.auth.login_flow.wait_post_login'):
   login_flow.recover_saved_session(e,cfg,Mock())
  selected=e.login.call_args.args[0]
  self.assertEqual(selected['verification'],'ui')
  self.assertEqual(selected['success']['by'],'builtin_home')
  self.assertEqual(cfg['verification'],'observer')
 def test_available_observer_and_custom_ui_marker_are_preserved(self):
  e=Mock();e.secrets=[];e.login.return_value={'status':'confirmed'}
  cfg={'account':'test','password':'password','verification':'observer','success':{'value':'指定首页'}}
  with patch('devicecheck.auth.login_flow.wait_post_login'):
   login_flow.recover_saved_session(e,cfg,Mock())
  self.assertEqual(e.login.call_args.args[0]['verification'],'observer')
  e.login_probe=None
  with patch('devicecheck.auth.login_flow.wait_post_login'):
   login_flow.recover_saved_session(e,cfg,Mock())
  self.assertEqual(e.login.call_args.args[0]['success'],cfg['success'])
 def test_builtin_confirmation_accepts_business_controls_without_fixed_navigation(self):
  e=Mock();e.app_package='com.example';selector={'by':'builtin_home','value':'keenon_root_navigation'}
  def screen(*controls):
   return '<hierarchy>'+''.join('<node package="com.example" '+c+'/>' for c in controls)+'</hierarchy>'
  entry='text="门店信息管理" clickable="true"'
  field='class="android.widget.EditText"'
  e.source.return_value=screen(entry,field)
  confirmed=login_flow.ui_confirmation(e,selector)
  self.assertIsNotNone(confirmed)
  e.source.return_value=screen('text="Store settings" clickable="true"',field)
  self.assertEqual(login_flow.ui_confirmation(e,selector),confirmed)
  for pending in (
   screen('clickable="true"'),
   screen('text="KEENON" clickable="true"'),
   screen(field,'text="登录" clickable="true"'),
   screen('text="请选择您要登录的门店"',entry),
   '<hierarchy><node package="com.android.launcher" text="Apps" clickable="true"/></hierarchy>',
  ):
   with self.subTest(pending=pending):
    e.source.return_value=pending
    self.assertIsNone(login_flow.ui_confirmation(e,selector))

 def test_reuses_config_and_preserves_verification(self):
  e=Mock();e.secrets=[];e.login.return_value={'status':'confirmed','confirmation':'existing_session_ui'}
  cfg={'enabled':False,'account':'test-account','password':'test-password','flow':'keenon_china','success':{'value':'首页'}}
  with patch('devicecheck.auth.login_flow.wait_post_login') as wait:
   result=login_flow.recover_saved_session(e,cfg,Mock())
  self.assertEqual(result['status'],'confirmed')
  self.assertTrue(e.login.call_args.args[0]['enabled'])
  self.assertFalse(cfg['enabled'])
  self.assertEqual(e.login.call_args.args[0]['success'],cfg['success'])
  self.assertIn('test-password',e.secrets)
  self.assertNotIn('test-password',str(e.log.call_args_list))
  wait.assert_called_once()
 def test_reads_only_original_account_saved_password(self):
  e=Mock();e.secrets=[];e.login.return_value={'status':'confirmed'}
  with patch('devicecheck.auth.login_credential_store.read',return_value='saved-password') as read,patch('devicecheck.auth.login_flow.wait_post_login'):
   login_flow.recover_saved_session(e,{'account':'original-account'},Mock())
  read.assert_called_once_with('original-account')
  self.assertEqual(e.login.call_args.args[0]['password'],'saved-password')
 def test_missing_account_or_failed_login_does_not_resume(self):
  e=Mock();e.secrets=[]
  with self.assertRaises(LoginBlocked):login_flow.recover_saved_session(e,{},Mock())
  e.login.assert_not_called()
  e.login.return_value={'status':'not_requested'}
  with patch('devicecheck.auth.login_flow.wait_post_login') as wait:
   with self.assertRaises(LoginBlocked):login_flow.recover_saved_session(e,{'account':'test','password':'password'},Mock())
  wait.assert_not_called()

if __name__=='__main__':unittest.main()

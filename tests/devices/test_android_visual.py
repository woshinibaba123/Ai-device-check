import subprocess
import unittest
from unittest.mock import patch
from devicecheck.devices.android_visual import AndroidVisual
from tests.ai.test_ai_operator import Device
from devicecheck.vision.vision_probe import test_image
from devicecheck.vision import visual_navigation

class ADBTests(unittest.TestCase):
    def test_document_save_requires_create_intent_and_owned_result(self):
        e=Device();e.device_id='serial'
        component='com.android.documentsui/.picker.PickActivity'
        dump='topResumedActivity=ActivityRecord{ '+component+' }\n * Hist #1: ActivityRecord{ '+component+' }\n launchedFromPackage=app.test launchedFromFeature=null\n Intent { act=android.intent.action.CREATE_DOCUMENT cmp='+component+' }\n resultTo=ActivityRecord{ app.test/.Main }'
        v=AndroidVisual(e)
        self.assertTrue(v.owned_document_save(dump))
        for other in (dump.replace('CREATE_DOCUMENT','OPEN_DOCUMENT'),dump.replace('launchedFromPackage=app.test','launchedFromPackage=other.app'),dump.replace('resultTo=ActivityRecord{ app.test/','resultTo=ActivityRecord{ other.app/')):
            self.assertFalse(v.owned_document_save(other))
        with patch.object(AndroidVisual,'run',side_effect=['mCurrentFocus=Window{ '+component+' }',dump]):v.foreground()

    def test_open_document_picker_must_return_to_tested_app(self):
        explorer=Device();explorer.device_id='serial'
        component='com.google.android.documentsui/.picker.PickActivity'
        dump=(f'topResumedActivity=ActivityRecord{{ {component} }}\n'
              f' * Hist #1: ActivityRecord{{ {component} }}\n'
              ' launchedFromPackage=app.test launchedFromFeature=null\n'
              f' Intent {{ act=android.intent.action.OPEN_DOCUMENT cmp={component} }}\n'
              ' resultTo=ActivityRecord{ app.test/.Main }')
        for intent in ('OPEN_DOCUMENT','GET_CONTENT'):
            activities=dump.replace('OPEN_DOCUMENT',intent)
            with patch.object(AndroidVisual,'run',side_effect=['mCurrentFocus='+component,activities]):
                AndroidVisual(explorer).foreground()
        with patch.object(AndroidVisual,'run',side_effect=[
                'mCurrentFocus='+component,dump.replace('resultTo=ActivityRecord{ app.test/','resultTo=ActivityRecord{ other.app/')]):
            with self.assertRaises(ValueError):
                AndroidVisual(explorer).foreground()

    def test_owned_get_content_photo_picker_is_a_valid_foreground(self):
        explorer=Device();explorer.device_id='serial'
        component='com.android.providers.media.module/com.android.providers.media.photopicker.PhotoPickerGetContentActivity'
        dump=(f'topResumedActivity=ActivityRecord{{abc u0 {component} t42}}\n'
              f' * Hist #1: ActivityRecord{{abc u0 {component} t42}}\n'
              ' launchedFromPackage=app.test launchedFromFeature=null\n'
              ' resultTo=ActivityRecord{def u0 app.test/.Main t42}')
        with patch.object(AndroidVisual,'run',side_effect=['mCurrentFocus='+component,dump]):
            AndroidVisual(explorer).foreground()
        with patch.object(AndroidVisual,'run',side_effect=[
                'mCurrentFocus='+component,dump.replace('app.test/.Main','other.app/.Main')]):
            with self.assertRaises(ValueError):
                AndroidVisual(explorer).foreground()

    def test_upload_callback_is_current_and_does_not_expose_log_body(self):
        import time
        e=Device();e.device_id='serial';now=time.time()
        line=str(now)+' 123 123 I flutter: 提交日志 sucdess PRIVATE_BODY'
        with patch.object(AndroidVisual,'run',side_effect=['123',line]):
            result=AndroidVisual(e).log_upload_callback(now-1)
        self.assertTrue(result['success']);self.assertNotIn('PRIVATE_BODY',str(result))
        with patch.object(AndroidVisual,'run',side_effect=['123',line.replace(str(now),str(now-100)),'']):
            self.assertIsNone(AndroidVisual(e).log_upload_callback(now-1))

    def test_upload_response_from_app_file_uses_response_code_not_params(self):
        import datetime,time
        e=Device();e.device_id='serial';now=datetime.datetime.now(datetime.timezone.utc)
        clock=now.strftime('%Y-%m-%d')+'_+0000'
        line='['+now.strftime('%Y-%m-%d %H:%M:%S')+'] HTTP服务请求 /api/merchant/mobile/log/v1/save 参数 => SECRET code:123 返回 => {code:610000}'
        with patch.object(AndroidVisual,'run',side_effect=['123','',clock,line]):
            result=AndroidVisual(e).log_upload_callback(time.time()-5)
        self.assertTrue(result['success']);self.assertEqual(result['business_code'],610000)
        self.assertNotIn('SECRET',str(result))
    def test_only_this_apps_settings_intent_can_return(self):
        e=Device();e.device_id='serial'
        dump='topResumedActivity=ActivityRecord{abc u0 com.android.settings/.applications.InstalledAppDetails}\n * Hist #0: ActivityRecord{abc u0 com.android.settings/.applications.InstalledAppDetails}\n launchedFromPackage=app.test launchedFromFeature=null\n Intent { act=android.settings.APPLICATION_DETAILS_SETTINGS dat=package:app.test flg=0x0 }'
        with patch.object(AndroidVisual,'run',side_effect=[dump,'']) as run,patch.object(AndroidVisual,'screenshot',return_value=test_image()),patch.object(AndroidVisual,'foreground'),patch('devicecheck.runtime.cancellation.Control.sleep'):
            self.assertTrue(AndroidVisual(e).return_from_app_settings())
            self.assertEqual(run.call_args_list[-1].args[0],['shell','input','keyevent','4'])
        with patch.object(AndroidVisual,'run',return_value=dump.replace('launchedFromPackage=app.test','launchedFromPackage=other.app')) as run:
            self.assertFalse(AndroidVisual(e).return_from_app_settings());self.assertEqual(run.call_count,1)
        with patch.object(AndroidVisual,'run',return_value=dump.replace('dat=package:app.test','dat=package:other.app')):
            self.assertFalse(AndroidVisual(e).return_from_app_settings())

    def test_stale_ime_request_does_not_send_back_without_visible_view(self):
        e=Device();e.device_id='serial'
        with patch.object(AndroidVisual,'run',return_value='mInputShown=true\n mIsInputViewShown=false') as run:
            self.assertFalse(AndroidVisual(e).hide_keyboard_if_visible())
            run.assert_called_once()
        with patch.object(AndroidVisual,'run',return_value='mInputShown=false\n mIsInputViewShown=true') as run:
            self.assertFalse(AndroidVisual(e).hide_keyboard_if_visible())
            run.assert_called_once()
        with patch.object(AndroidVisual,'run',side_effect=['mInputShown=true\n mIsInputViewShown=true','InsetsSource id=3 type=ime frame=[0,0][0,0] visible=false']) as run:
            self.assertFalse(AndroidVisual(e).hide_keyboard_if_visible())
            self.assertEqual(run.call_count,2)

    def test_owned_system_photo_picker_is_a_valid_foreground(self):
        e=Device();e.device_id='serial'
        component='com.android.providers.media.module/com.android.providers.media.photopicker.PhotoPickerActivity'
        dump='topResumedActivity=ActivityRecord{ '+component+' }\n * Hist #1: ActivityRecord{ '+component+' }\n launchedFromPackage=app.test launchedFromFeature=null\n resultTo=ActivityRecord{ app.test/.Main }\n * Hist #0: ActivityRecord{ app.test/.Main }'
        with patch.object(AndroidVisual,'run',side_effect=['mCurrentFocus=Window{ '+component+' }',dump]):
            AndroidVisual(e).foreground()
        with patch.object(AndroidVisual,'run',side_effect=['mCurrentFocus=Window{ '+component+' }',dump.replace('launchedFromPackage=app.test','launchedFromPackage=other.app')]):
            with self.assertRaises(ValueError):AndroidVisual(e).foreground()

    def test_launcher_recovery_reopens_only_expected_app(self):
        e=Device();e.device_id='serial'
        with patch.object(AndroidVisual,'run',side_effect=['com.bbk.launcher2/.Launcher','topResumedActivity=ActivityRecord{ com.bbk.launcher2/.Launcher }','']) as run,patch.object(AndroidVisual,'foreground'):
            self.assertTrue(AndroidVisual(e).restore_from_launcher())
            self.assertEqual(run.call_args_list[-1].args[0],['shell','monkey','-p','app.test','-c','android.intent.category.LAUNCHER','1'])

    def test_other_foreground_app_is_not_replaced(self):
        e=Device();e.device_id='serial'
        with patch.object(AndroidVisual,'run',side_effect=['com.bbk.launcher2/.Launcher','topResumedActivity=ActivityRecord{ other.app/.Main }']) as run:
            self.assertFalse(AndroidVisual(e).restore_from_launcher())
            self.assertEqual(run.call_count,2)

    def test_visible_keyboard_is_hidden_locally(self):
        e=Device();e.device_id='serial'
        with patch.object(AndroidVisual,'run',side_effect=['mInputShown=true','InsetsSource id=3 type=ime visible=true','','InsetsSource id=3 type=ime visible=false']) as run,patch.object(AndroidVisual,'foreground'):
            self.assertTrue(AndroidVisual(e).hide_keyboard_if_visible())
            self.assertEqual(run.call_args_list[2].args[0],['shell','input','keyevent','4'])

    def test_hidden_or_unknown_keyboard_never_sends_back(self):
        e=Device();e.device_id='serial'
        for state in ('mInputShown=false','unsupported output'):
            with patch.object(AndroidVisual,'run',return_value=state) as run:
                self.assertFalse(AndroidVisual(e).hide_keyboard_if_visible())
                run.assert_called_once()

    def test_android_click_never_calls_appium(self):
        e=Device();e.device_id='test-serial'
        def run(args,**kwargs):
            self.assertEqual(args[1:3],['-s','test-serial'])
            if 'screencap' in args:out=test_image()
            elif 'dumpsys' in args:out='mCurrentFocus=Window{abc u0 app.test/.Main}'
            else:out=''
            return subprocess.CompletedProcess(args,0,out,'' if kwargs.get('text') else b'')
        with patch('devicecheck.runtime.cancellation.Control.run',side_effect=run), patch.object(visual_navigation.midscene_bridge,'query',return_value={'value':{'center':[300,200]},'model_calls':1}):
            result=visual_navigation.tap(e,'我的',{})
        self.assertEqual(result['center'],[300,200])
        self.assertEqual(e.calls,[])
    def test_missing_serial_fails_closed(self):
        with self.assertRaises(ValueError):AndroidVisual(Device())
    def test_wrong_foreground_fails_closed(self):
        e=Device();e.device_id='serial'
        with patch.object(AndroidVisual,'run',return_value='mCurrentFocus=Window{abc other.app/.Main}'):
            with self.assertRaises(ValueError):AndroidVisual(e).foreground()

    def test_unicode_search_restores_original_keyboard(self):
        e=Device();e.device_id='serial';e.app_package='app.test'
        commands=[]
        def run(args,binary=False):
            commands.append(args)
            if args[:4]==['shell','ime','list','-a']:return 'com.devicecheck.input/.TestIME'
            if args[:3]==['shell','settings','get']:return 'original.keyboard/.IME'
            return 'Broadcast completed: result=1'
        with patch.object(AndroidVisual,'run',side_effect=run),patch.object(AndroidVisual,'foreground'),patch('devicecheck.runtime.cancellation.Control.sleep'):
            AndroidVisual(e).input_search('塘人｜创意本帮菜(奥特莱斯店)')
        self.assertEqual(commands[-1],['shell','ime','set','original.keyboard/.IME'])
        self.assertTrue(any('com.devicecheck.input.TEXT' in c for c in commands))

    def test_remote_select_commits_exact_text_in_two_events_and_restores_keyboard(self):
        import base64
        e=Device();e.device_id='serial';e.app_package='app.test';commands=[]
        def run(args,binary=False):
            commands.append(args)
            if args[:4]==['shell','ime','list','-a']:return 'com.devicecheck.input/.TestIME'
            if args[:3]==['shell','settings','get']:return 'original.keyboard/.IME'
            return 'Broadcast completed: result=1'
        with patch.object(AndroidVisual,'run',side_effect=run),patch.object(AndroidVisual,'foreground'),patch('devicecheck.runtime.cancellation.Control.sleep'):
            AndroidVisual(e).input_search('酒店',incremental=True)
        chunks=[base64.b64decode(c[-1]).decode() for c in commands if 'com.devicecheck.input.TEXT' in c]
        self.assertEqual(chunks,['酒','店'])
        self.assertEqual(commands[-1],['shell','ime','set','original.keyboard/.IME'])

import unittest
from unittest.mock import Mock
from devicecheck.devices import session_startup as startup


class StartupTests(unittest.TestCase):
    def setUp(self):
        startup._ready.clear()
        self.caps = {'platformName': 'Android', 'appium:udid': 'device'}
        self.command = Mock(return_value={'ok': True, 'output': 'boot-one'})
        self.request = Mock(return_value={'sessionId': 'session'})

    def create(self):
        return startup.create(self.caps, self.request, self.command, 'adb', Mock())

    def warm(self):
        return self.request.call_args.args[2]['capabilities']['alwaysMatch'].get('appium:skipDeviceInitialization', False)

    def test_warm_then_reboot(self):
        self.create()
        self.assertFalse(self.warm())
        self.create()
        self.assertTrue(self.warm())
        self.command.return_value['output'] = 'boot-two'
        self.create()
        self.assertFalse(self.warm())
        self.assertNotIn('appium:skipDeviceInitialization', self.caps)

    def test_failure_invalidates_without_retry(self):
        self.create()
        self.request.side_effect = RuntimeError('timeout')
        with self.assertRaises(RuntimeError):
            self.create()
        self.assertEqual(self.request.call_count, 2)
        self.request.side_effect = None
        self.create()
        self.assertFalse(self.warm())

    def test_failed_probe_uses_full_initialization(self):
        self.create()
        self.command.return_value = {'ok': False, 'output': 'error'}
        self.create()
        self.assertFalse(self.warm())


class OrphanPickerTests(unittest.TestCase):
    component = 'com.google.android.documentsui/com.android.documentsui.picker.PickActivity'
    record = 'abc u0 ' + component + ' t94'
    dump = f"""mResumedActivity: ActivityRecord{{{record}}}
    * Hist #0: ActivityRecord{{{record}}}
      launchedFromPackage=com.example userId=0
      Intent {{ act=android.intent.action.OPEN_DOCUMENT typ=*/* }}
      rootOfTask=true task=Task
      resultTo=ActivityRecord{{def u0 com.example/.MainActivity t-1 f}}
    """

    def test_only_cancel_orphan_open_returning_to_our_app(self):
        for old,new in [('t-1','t94'),('rootOfTask=true','rootOfTask=false'),
                        ('OPEN_DOCUMENT','CREATE_DOCUMENT'),('com.example','com.example.other'),
                        ('Hist #0','Hist #1'),('launchedFromPackage=com.example','launchedFromPackage=other')]:
            self.assertIsNone(startup.orphan_picker(self.dump.replace(old,new),'com.example'))
        self.assertEqual(startup.orphan_picker(self.dump,'com.example'),self.record)

    def test_dismiss_once_and_guard_focus(self):
        for focused in ['com.other/.Main', self.component]:
            state={'ok':True,'output':self.dump}
            shell=Mock(side_effect=[state,state,{'ok':True,'output':'mCurrentFocus=Window{6d2c75c u0 '+focused+'}'},
                                    {'ok':True},{'ok':True,'output':'launcher'}])
            result=startup.dismiss_orphan_picker('com.example',shell,Mock())
            self.assertEqual(result,focused==self.component)
            self.assertEqual([c.args[0] for c in shell.call_args_list if c.args[0][0]=='input'],
                             [['input','keyevent','KEYCODE_BACK']] if result else [])

    def test_nested_picker_and_explicit_component(self):
        state={'ok':True,'output':self.dump}
        focus={'ok':True,'output':'mCurrentFocus=Window{abc u0 '+self.component+'}'}
        ok={'ok':True,'output':''}
        shell=Mock(side_effect=[state,state,focus,ok,state,state,focus,ok,ok,
                                {'ok':True,'output':'com.example/.MainActivity'},ok,
                                {'ok':True,'output':'mCurrentFocus=Window{123 u0 com.example/.MainActivity}'}])
        self.assertTrue(startup.dismiss_orphan_picker('com.example',shell,Mock()))
        startup.launch_after_picker('com.example',shell)
        self.assertEqual(shell.call_args_list[-2].args[0],['am','start','-W','-n','com.example/.MainActivity'])
        self.assertEqual(sum(c.args[0][0]=='input' for c in shell.call_args_list),2)

    def test_never_launch_another_package(self):
        shell=Mock(return_value={'ok':True,'output':'com.other/.MainActivity'})
        with self.assertRaises(RuntimeError):
            startup.launch_after_picker('com.example',shell)
        shell.assert_called_once()

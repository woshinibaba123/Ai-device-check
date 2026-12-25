import unittest
from unittest.mock import Mock, call

from devicecheck.devices import windows_uia as win, session_startup
from devicecheck.automation.automation import Explorer


class WindowsSessionTests(unittest.TestCase):
    def setUp(self):
        self.caps = {'platformName':'Android','appium:udid':'phone','appium:app':'app.apk',
                     'appium:enforceAppInstall':True,'appium:settings':{'snapshotMaxDepth':50}}
        self.request = Mock()
        self.create = Mock(return_value={'sessionId':'new'})
        self.adb = Mock(return_value={'ok':True,'output':'device'})
        self.fail = Mock()
        self.session = win.NativeSession('old', self.caps, self.request, self.create,
                                         self.adb, self.bind, lambda:False, self.fail, Mock())
        self.e = Explorer(self.session,'old','Android',Mock(),Mock())
        self.e.wait_for_read = Mock()

    def bind(self, sid):
        self.e.sid = sid
        self.e.base = '/session/' + sid

    def test_platform_gate(self):
        self.assertTrue(win.enabled('win32','Android'))
        for host, platform in [('darwin','Android'),('darwin','iOS'),('win32','iOS'),('linux','Android')]:
            self.assertFalse(win.enabled(host,platform))

    def test_timeouts_then_rebind(self):
        self.request.side_effect = [RuntimeError('timeout of 30000ms exceeded')]*2 + [None,'<tree/>','<next/>']
        self.assertEqual(self.e.source(),'<tree/>')
        self.assertEqual(self.e.source(),'<next/>')
        self.assertEqual(self.request.call_args_list[-3:], [
            call('DELETE','/session/old'),call('GET','/session/new/source'),call('GET','/session/new/source',None)])
        options = self.create.call_args.args[0]
        self.assertNotIn('appium:app',options)
        self.assertFalse(options['appium:enforceAppInstall'])
        self.assertFalse(options['appium:autoLaunch'])
        self.assertTrue(options['appium:noReset'])
        self.assertEqual(options['appium:settings'], self.caps['appium:settings'])
        self.assertIn('appium:app',self.caps)

    def test_transient_timeout(self):
        self.request.side_effect = [TimeoutError(),'<tree/>']*2
        for _ in range(2):
            self.assertEqual(self.e.source(),'<tree/>')
        self.create.assert_not_called()

    def test_crash_and_limit(self):
        self.request.side_effect = [RuntimeError('instrumentation process is not running'),
                                    RuntimeError('invalid session id'),'<tree/>']*3
        for _ in range(2):
            self.assertEqual(self.e.source(),'<tree/>')
        with self.assertRaisesRegex(RuntimeError,'上限'):
            self.e.source()
        self.assertEqual(self.create.call_count,2)
        self.fail.assert_called_once()

    def test_no_action_replay_or_web_recovery(self):
        self.request.side_effect = [RuntimeError('socket hang up'),None,RuntimeError('socket hang up')]
        with self.assertRaises(RuntimeError):
            self.session('POST','/session/old/element/a/click',{})
        self.session('POST','/session/old/context',{'name':'WEBVIEW_app'})
        with self.assertRaises(RuntimeError):
            self.session('GET','/session/old/source')
        self.assertEqual(self.request.call_count,3)
        self.create.assert_not_called()

    def test_offline_blocks_remaining_requests(self):
        self.request.side_effect = RuntimeError('socket hang up')
        self.adb.return_value = {'ok':False}
        for _ in range(2):
            with self.assertRaises(RuntimeError):
                self.e.source()
        self.request.assert_called_once()
        self.fail.assert_called_once()
        self.create.assert_not_called()

    def test_cancelled(self):
        self.session.stopped = lambda:True
        self.request.side_effect = RuntimeError('socket hang up')
        with self.assertRaises(RuntimeError):
            self.e.source()
        self.adb.assert_not_called()

    def test_signature_repair_only_for_helper(self):
        for package in ('com.example.app','io.appium.settings'):
            self.create.side_effect = [RuntimeError('INSTALL_FAILED_UPDATE_INCOMPATIBLE: Package '+package+' signatures do not match previously installed version'),{'sessionId':'ok'}]
            if package == 'com.example.app':
                with self.assertRaises(RuntimeError):
                    win.create_session(self.create,self.caps,self.adb,Mock())
                self.adb.assert_not_called()
            else:
                self.assertEqual(win.create_session(self.create,self.caps,self.adb,Mock())['sessionId'],'ok')
                self.adb.assert_called_once_with(['uninstall',package])

    def test_force_full_init_on_warm_device(self):
        with unittest.mock.patch.object(session_startup,'_ready',{('phone','device')}):
            session_startup.create(dict(self.caps, **{'appium:skipDeviceInitialization':False}),
                                   self.create,self.adb,'adb',Mock())
            self.assertFalse(self.create.call_args.args[2]['capabilities']['alwaysMatch']['appium:skipDeviceInitialization'])

    def test_job_switches_and_deletes_new_session_only_on_windows(self):
        import app
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        for host in ('win32', 'darwin'):
            sessions = iter(['old','new'])
            paths = []
            def transport(method,path,data=None):
                paths.append((method,path))
                if path == '/session':
                    return {'sessionId':next(sessions)}
                if path == '/session/old/source':
                    raise RuntimeError('socket hang up')
                if path.endswith('/source'):
                    return '<hierarchy><node text="test" package="com.example"/></hierarchy>'
                if path.endswith('/screenshot'):
                    return 'aGVsbG8='
                return {}
            job = {'logs':[], 'screenshots':[], 'status':'running'}
            with tempfile.TemporaryDirectory() as tmp, patch.object(app,'ROOT',Path(tmp)), \
                    patch.dict(app.JOBS,{'uia-check':job}), patch.object(app,'request',transport), \
                    patch.object(app,'raw_request') as cleanup, patch.object(app,'command',self.adb), \
                    patch.object(app,'sys',Mock(platform=host)), patch.object(app,'android_tools',return_value=('adb','emu')):
                app.run_job('uia-check',{'platform':'Android','device':'mock','bundle':'com.example',
                                         'screenshot_policy':'all','steps':[{'action':'screenshot'}]})
                if host == 'win32':
                    self.assertEqual(job['status'],'passed',job['logs'])
                    self.assertIn(('DELETE','/session/old'),paths)
                    self.assertIn(('GET','/session/new/screenshot'),paths)
                    self.assertEqual(cleanup.call_args.args,('DELETE','/session/new'))
                else:
                    self.assertEqual(job['status'],'failed')
                    self.assertEqual(paths.count(('POST','/session')),1)
                    self.assertEqual(cleanup.call_args.args,('DELETE','/session/old'))

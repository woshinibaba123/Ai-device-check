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
            timeouts = []
            paths = []
            def transport(method,path,data=None):
                paths.append((method,path))
                if path == '/session':
                    timeouts.append(data['capabilities']['alwaysMatch']['appium:uiautomator2ServerReadTimeout'])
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
                    self.assertEqual(timeouts,[10000,10000])
                    timing = job['uia_timings']
                    self.assertEqual(timing['recovered'],1)
                    self.assertEqual(timing['total_ms'],sum(timing[k] for k in
                        ('source_ms','failed_read_ms','recovery_ms','cleanup_ms','other_ms')))
                    self.assertIn(('DELETE','/session/old'),paths)
                    self.assertIn(('GET','/session/new/screenshot'),paths)
                    self.assertEqual(cleanup.call_args.args,('DELETE','/session/new'))
                else:
                    self.assertEqual(job['status'],'failed')
                    self.assertEqual(timeouts,[30000])
                    self.assertNotIn('uia_timings',job)
                    self.assertEqual(paths.count(('POST','/session')),1)
                    self.assertEqual(cleanup.call_args.args,('DELETE','/session/old'))

    def test_three_separated_stalls_and_exclusive_timing(self):
        from unittest.mock import patch
        now = [0]
        def transport(method,path,data=None):
            if method == 'DELETE':
                now[0] += 1
                return
            if self.session.recovering:
                now[0] += 8
                return '<fresh/>'
            if self.stall:
                now[0] += 10
                raise RuntimeError('timeout of 10000ms exceeded')
            now[0] += .1
            return '<tree/>'
        self.request.side_effect = transport
        with patch.object(win.time,'monotonic',lambda:now[0]):
            for _ in range(3):
                self.stall = True
                self.assertEqual(self.e.source(),'<fresh/>')
                self.stall = False
                for _ in range(5):
                    self.assertEqual(self.e.source(),'<tree/>')
        self.assertEqual(self.session.metrics,dict(source_ms=1500,failed_read_ms=60000,
                         read_failures=6,recovery_ms=27000,rebuilds=3,recovered=3))
        self.fail.assert_not_called()

    def test_release_must_finish_before_new_session(self):
        events = Mock()
        events.attach_mock(self.adb,'adb')
        events.attach_mock(self.request,'request')
        self.request.side_effect = [RuntimeError('socket hang up'),RuntimeError('Appium 请求超时')]
        with self.assertRaisesRegex(RuntimeError,'释放旧会话'):
            self.e.source()
        self.assertEqual(events.mock_calls[-2:],[
            call.adb(['shell','am','force-stop',win.SERVERS[1]]),
            call.request('DELETE','/session/old')])
        self.create.assert_not_called()

    def test_location_check_is_read_only(self):
        for response,expected in [({'ok':True,'output':'MOCK_LOCATION: allow'},'allowed'),
                                  ({'ok':False},'unknown'),({'ok':True,'output':'No operations.'},'not_confirmed')]:
            adb = Mock(return_value=response)
            self.assertEqual(win.check_location(adb,Mock()),expected)
            adb.assert_called_once_with(['shell','appops','get','io.appium.settings','android:mock_location'])

    def test_driver_failure_is_not_user_stop(self):
        from devicecheck.cases import case_runner
        import json
        cases = [dict(id=f'S:{i}',sheet='S',row=i,title='A',group='首页',priority='P0',
                      precondition='已登录',mobile=True,steps='explicit',expected='explicit',
                      plan_text=json.dumps({'steps':[{'action':'assert','value':'Ready'}]})) for i in (2,3)]
        def stop(*args,**kwargs):
            self.e.driver_failure = '设备断开，请检查 USB'
            raise RuntimeError(self.e.driver_failure)
        self.e.settled_source = stop
        self.e.source = stop
        self.e.app_package = 'com.example'
        logs = []
        rows = case_runner.run(self.e,{'cases':cases},{},logs.append,Mock(),Mock(),
                               lambda:bool(getattr(self.e,'driver_failure',None)),Mock())
        self.assertEqual([(r['result'],r['status']) for r in rows],
                         [('blocked','执行受阻'),('blocked','未执行')])
        self.assertTrue(all(r['reason']==self.e.driver_failure for r in rows))
        self.assertNotIn('用户停止',''.join(logs))

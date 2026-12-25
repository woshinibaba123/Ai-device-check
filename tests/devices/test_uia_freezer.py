import threading
import unittest
from unittest.mock import Mock, patch

from devicecheck.devices.uia_health import FreezeGuard
from devicecheck.devices.windows_uia import NativeSession


class FreezerTests(unittest.TestCase):
    def setUp(self):
        self.guard = FreezeGuard('adb.exe', 'phone', Mock(), lambda:False)
        self.guard.sample_interval = 0
        self.guard.shell = Mock()
        self.frozen = '13012\n6:freezer:/frozen\n0::/uid_10523/pid_13012'
        self.thawed = '13012\n6:freezer:/thaw'

    def test_fast_command_does_not_query_device(self):
        self.assertEqual(self.guard.run(lambda:42),42)
        self.guard.shell.assert_not_called()

    def test_ignore_absent_ambiguous_replaced_and_transient_process(self):
        for samples in [[''],['23\n0::/uid_23'],[self.thawed],['12 34\n6:freezer:/frozen'],
                        [self.frozen,self.thawed],[self.frozen,self.frozen.replace('13012','14567')]]:
            self.guard.shell.side_effect = samples
            self.guard.probe(threading.Event())
            self.assertEqual(self.guard.stats['freezes'],0)
            self.assertFalse(self.guard.pending)

    def test_inflight_read_gets_original_response_without_replay(self):
        self.guard.delay = .001
        wake = threading.Event()
        def shell(script):
            if 'meminfo' in script:
                self.assertIn('meminfo 13012',script)
                wake.set()
                return ''
            return self.thawed if wake.is_set() else self.frozen
        self.guard.shell.side_effect = shell
        def read():
            self.assertTrue(wake.wait(2))
            return '<tree/>'
        operation = Mock(side_effect=read)
        self.assertEqual(self.guard.run(operation),'<tree/>')
        operation.assert_called_once()
        self.assertEqual(self.guard.stats['thawed'],1)
        self.assertFalse(self.guard.pending)

    def test_stopped_and_completed_do_not_wake(self):
        done = threading.Event()
        done.set()
        self.guard.probe(done)
        self.guard.stopped = lambda:True
        self.guard.probe(threading.Event())
        self.guard.shell.assert_not_called()

    def test_fallback_only_after_confirmed_failure_on_both_hosts(self):
        for freeze_only in (True,False):
            self.guard.shell.side_effect = [self.frozen,self.frozen,''] + [self.frozen]*3
            self.guard.probe(Mock(wait=Mock(return_value=False),is_set=Mock(return_value=False)))
            self.assertTrue(self.guard.pending)
            request = Mock(side_effect=[RuntimeError('timeout of 10000ms exceeded'),None,'<new/>'])
            create = Mock(return_value={'sessionId':'new'})
            session = NativeSession('old',{},request,create,Mock(return_value={'ok':True,'output':'device'}),
                                    Mock(),lambda:False,Mock(),Mock(),guard=self.guard,freeze_only=freeze_only)
            self.assertEqual(session('GET','/session/old/source'),'<new/>')
            create.assert_called_once()
            self.assertFalse(self.guard.pending)

    def test_mac_normal_timeouts_and_failed_actions_never_replayed(self):
        request = Mock(side_effect=RuntimeError('timeout of 30000ms exceeded'))
        create = Mock()
        session = NativeSession('old',{},request,create,Mock(),Mock(),lambda:False,Mock(),Mock(),
                                guard=self.guard,freeze_only=True)
        for _ in range(3):
            with self.assertRaises(RuntimeError):
                session('GET','/session/old/source')
        self.guard.pending = True
        with self.assertRaises(RuntimeError):
            session('POST','/session/old/element/id/click',{})
        self.assertEqual(request.call_count,4)
        create.assert_not_called()

    def test_probe_timeout_and_unreadable_cgroup_are_inconclusive(self):
        guard = FreezeGuard('adb.exe','serial',Mock(),lambda:False)
        with patch('devicecheck.devices.uia_health.subprocess.run',side_effect=OSError) as proc:
            self.assertIsNone(guard.state())
            self.assertEqual(proc.call_args.args[0][:4],['adb.exe','-s','serial','shell'])

    def test_visual_mode_keeps_original_fallback_unless_frozen(self):
        with patch('devicecheck.devices.uia_health.blocked', return_value=True):
            self.guard.shell.side_effect = [self.thawed, '', self.frozen]
            self.assertTrue(self.guard.visual_blocked())
            self.assertTrue(self.guard.visual_blocked())
            self.assertFalse(self.guard.visual_blocked())

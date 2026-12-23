from datetime import datetime
import hashlib
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app
from devicecheck.devices import ios_real_device

PHONE = '00008150-0011223344556677'
SIMULATOR = '00112233-4455-4677-8899-AABBCCDDEEFF'
SIGNING = {'team_id': 'AB123CD456', 'bundle_id': 'test.example.WebDriverAgentRunner'}


class IOSRealDeviceTests(unittest.TestCase):
    def test_discovery_lists_available_iphones_only(self):
        record = {'identifier': PHONE, 'name': 'Test iPhone', 'available': True,
                  'simulator': False, 'platform': 'com.apple.platform.iphoneos'}
        response = json.dumps([
            record, dict(record, identifier='A'*40, available=False),
            dict(record, identifier='B'*40, ignored=True),
            dict(record, identifier=SIMULATOR, simulator=True),
            dict(record, identifier='C'*40, platform='com.apple.platform.watchos'),
        ])
        run = Mock(side_effect=lambda args: {'ok': True, 'output': response} if 'xcdevice' in args
                   else {'ok': False, 'output': ''})
        with patch.object(ios_real_device.sys, 'platform', 'darwin'), patch.object(app, 'command', run):
            self.assertEqual(app.devices()['devices'], [{
                'platform': 'iOS', 'id': PHONE, 'name': 'Test iPhone', 'ios_real_device': True,
            }])
        run.assert_any_call(['xcrun', 'xcdevice', 'list', '--timeout', '2'])

    def test_xcode_unavailable_keeps_discovery_operational(self):
        run = Mock(return_value={'ok': False, 'output': 'missing Xcode'})
        with patch.object(ios_real_device.sys, 'platform', 'darwin'):
            self.assertEqual(ios_real_device.discover(run), [])

    def test_real_device_only_accepts_installed_app_and_separate_signing_id(self):
        with patch.object(ios_real_device.sys, 'platform', 'darwin'):
            for mode in ('package', 'source'):
                with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, '已安装应用'):
                    ios_real_device.capabilities({'execution_mode': mode})
            with self.assertRaisesRegex(ValueError, '必须与被测 App'):
                ios_real_device.capabilities({'execution_mode': 'installed', 'ios_wda': SIGNING,
                                              'bundle': SIGNING['bundle_id']})

    def test_installed_app_sessions_keep_simulator_and_real_device_paths_separate(self):
        for udid in (PHONE, SIMULATOR):
            with self.subTest(udid=udid), tempfile.TemporaryDirectory() as tmp:
                job = {'logs': [], 'screenshots': [], 'status': 'running'}
                def request(method, path, data=None):
                    if path.endswith('/source'):
                        return '<AppiumAUT><XCUIElementTypeApplication name="Test"/></AppiumAUT>'
                    return {}
                with patch.object(app, 'ROOT', Path(tmp)), patch.object(app, 'JOBS', {'job': job}), \
                     patch.object(app, 'command', return_value={'ok': False, 'output': ''}) as run, patch.object(app, 'request', side_effect=request), \
                     patch.object(app, 'raw_request'), patch.object(ios_real_device.sys, 'platform', 'darwin'), \
                     patch.object(app.session_startup, 'create', return_value={'sessionId': 'session'}) as create:
                    app.run_job('job', {'platform': 'iOS', 'device': udid, 'bundle': 'test.example.app',
                                        'ios_wda': SIGNING, 'steps': []})
                self.assertEqual(job['status'], 'passed', job['logs'])
                caps = create.call_args.args[0]
                self.assertEqual(caps['appium:udid'], udid)
                self.assertEqual(caps['appium:bundleId'], 'test.example.app')
                self.assertTrue(caps['appium:noReset'])
                self.assertNotIn('appium:app', caps)
                if udid == PHONE:
                    run.assert_not_called()
                    self.assertEqual(caps['appium:xcodeOrgId'], SIGNING['team_id'])
                    self.assertEqual(caps['appium:updatedWDABundleId'], SIGNING['bundle_id'])
                    self.assertNotIn('appium:isHeadless', caps)
                else:
                    run.assert_any_call(['xcrun', 'simctl', 'boot', SIMULATOR])
                    self.assertTrue(caps['appium:isHeadless'])
                    self.assertNotIn('appium:xcodeOrgId', caps)

    def test_signing_detection_uses_current_development_profiles_and_known_identity(self):
        cert = b'fixture development certificate'
        identity = hashlib.sha1(cert).hexdigest().upper()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            folder = home/'Library/Developer/Xcode/UserData/Provisioning Profiles'
            folder.mkdir(parents=True)
            profile = {'ExpirationDate': datetime(2099, 1, 1), 'TeamIdentifier': [SIGNING['team_id']],
                       'ProvisionedDevices': [PHONE], 'DeveloperCertificates': [cert],
                       'Entitlements': {'get-task-allow': True}}
            for name, bundle, expires in [('wda', SIGNING['bundle_id']+'.xctrunner', datetime(2099, 1, 1)),
                                          ('app', 'test.example.app', datetime(2099, 1, 1)),
                                          ('old', 'test.old.WebDriverAgentRunner', datetime(2000, 1, 1))]:
                (folder/(name+'.mobileprovision')).write_bytes(plistlib.dumps(dict(
                    profile, ExpirationDate=expires, Entitlements={'get-task-allow': True,
                        'application-identifier': SIGNING['team_id']+'.'+bundle})))
            def run(args):
                output = f'  1) {identity} "Apple Development: Fixture"' if args[1] == 'find-identity' else Path(args[-1]).read_text()
                return {'ok': True, 'output': output}
            with patch.object(ios_real_device.sys, 'platform', 'darwin'):
                self.assertEqual(ios_real_device.signing_options(run, home),
                                 {'teams': [SIGNING['team_id']], 'wda_profiles': [SIGNING]})

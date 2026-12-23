import json
import shutil
import subprocess
import unittest
from unittest.mock import Mock, patch

from devicecheck.automation import automation
from devicecheck.cases import case_runner
from devicecheck.stores import location_probe


class LocationProbeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'JavaScript runtime required')
    def test_click_forwards_once_and_restores_bridge(self):
        script = """
        const assert = require('assert');
        const arm = new Function(%s), read = new Function(%s);
        const calls = [];
        const bridge = Object.freeze({postMessage(raw) {
            assert.strictEqual(this, bridge);
            calls.push(raw);
            if (raw === 'error') throw Error('failed');
            return 42;
        }});
        global.window = {FlutterBridge:bridge};
        const target = new EventTarget();
        for (const action of ['requestLocationPermission','getCurrentLocation','getLocationPermission','other']) {
            assert(arm(target));
            window.FlutterBridge.postMessage('{"action":"getCurrentLocation"}');
            target.dispatchEvent(new Event('click'));
            const raw = JSON.stringify({action, requestId:'test'});
            const before = calls.length;
            assert.strictEqual(window.FlutterBridge.postMessage(raw),42);
            assert.deepStrictEqual(calls.slice(before),[raw]);
            assert.strictEqual(read(), ['requestLocationPermission','getCurrentLocation'].includes(action) ? action : null);
            assert.strictEqual(window.FlutterBridge,bridge);
            assert.strictEqual(read(),null);
        }
        assert(arm(target));
        target.dispatchEvent(new Event('click'));
        assert.throws(()=>window.FlutterBridge.postMessage('error'));
        assert.strictEqual(read(),null);
        assert.strictEqual(window.FlutterBridge,bridge);
        """ % (json.dumps(location_probe.ARM), json.dumps(location_probe.READ))
        subprocess.run(['node','-e',script], check=True, timeout=10)

    def test_location_call_without_system_prompt(self):
        steps=[{'action':'web_tap','by':'css','value':'.edit'},
               {'action':'assert_location_prompt','enabled':True}]
        case={'id':'c','sheet':'S','row':1,'title':'定位','group':'手机 App','priority':'P0',
              'precondition':'','mobile':True,'steps':'修改地址','expected':'定位申请','plan_text':json.dumps({'requires':[{'action':'assert','value':'地址'}],'steps':steps})}
        for call in ('requestLocationPermission','getCurrentLocation','getLocationPermission',None):
            with self.subTest(call=call),patch.object(case_runner.hybrid_webview,'WebView') as factory:
                e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None)
                e.app_package='com.example'
                e.settled_source=Mock(return_value='<hierarchy><node package="com.example" class="android.webkit.WebView" text="地址"/></hierarchy>')
                web=factory.return_value.__enter__.return_value
                web.perform.return_value={'matched':True,'location_call':call}
                row=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions','start_from_current':True},
                                    lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)[0]
                self.assertTrue(web.perform.called,row)
                self.assertTrue(web.perform.call_args.args[0]['_observe_location'])
                if call in ('requestLocationPermission','getCurrentLocation'):
                    self.assertEqual(row['result'],'pass',row)
                    self.assertEqual(row['steps'][-1]['location_call'],call)
                else:
                    self.assertEqual(row['result'],'blocked',row)

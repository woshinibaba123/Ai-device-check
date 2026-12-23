import hashlib,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree as ET
from devicecheck.stores import store_config_state as state

def xml(ids,store='ORIGINAL'):
    root=ET.Element('map')
    data={'flutter.user_info':json.dumps({'userId':7,'private':'NEVER_EXPORT'}),
          'flutter.store_Id_list:7':state.PREFIX+json.dumps(ids),
          'flutter.store_Id_list:99':state.PREFIX+'["OTHER_ACCOUNT"]',
          'flutter.deploymentStoreId':store,'flutter.deploymentStoreName':'original test store',
          'flutter.token':'NEVER_EXPORT_TOKEN'}
    for key,value in data.items():ET.SubElement(root,'string',name=key).text=value
    return ET.tostring(root,encoding='unicode')

class StoreConfigTests(unittest.TestCase):
    def test_only_current_account_filter_is_exported(self):
        result=state.parse(xml(['TEST_STORE']))
        self.assertEqual(result['selected_ids'],['TEST_STORE'])
        self.assertNotIn('NEVER_EXPORT',str(result));self.assertNotIn('OTHER_ACCOUNT',str(result))
        self.assertIsNone(state.parse(xml(['bad/value'])))

    def test_changed_and_restored_require_a_real_intermediate_value(self):
        e=SimpleNamespace(device_id='serial',app_package='app.test',stopped=lambda:False)
        base=dict(state.parse(xml([])),epoch=1)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'proof.json'
            with patch.object(state.AndroidVisual,'run',return_value=xml([])):
                proof=state.observe(e,base,path)
                self.assertFalse(proof['changed_once']);self.assertFalse(proof['restored'])
            with patch.object(state.AndroidVisual,'run',return_value=xml(['TEST_STORE'])):
                self.assertTrue(state.observe(e,base,path)['changed_once'])
            with patch.object(state.AndroidVisual,'run',return_value=xml([],'WRONG_STORE')):
                self.assertFalse(state.observe(e,base,path)['restored'])
            with patch.object(state.AndroidVisual,'run',return_value=xml([])):
                self.assertTrue(state.observe(e,base,path)['restored'])
            self.assertNotIn('NEVER_EXPORT',path.read_text())

if __name__=='__main__':unittest.main()

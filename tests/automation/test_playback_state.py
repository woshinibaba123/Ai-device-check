import unittest
from devicecheck.automation.playback_state import clean
class PlaybackTests(unittest.TestCase):
 def test_visible_state_omits_media_urls_and_nonfinite_values(self):
  v=clean({'visibility':'visible','route':'/video#/detail?token=SECRET','videos':[{'paused':True,'ended':False,'current_time':12,'duration':float('inf'),'ready_state':4,'src':'PRIVATE'}]})
  self.assertEqual(v['route'],'/video#/detail');self.assertNotIn('PRIVATE',str(v));self.assertIsNone(v['videos'][0]['duration']);self.assertTrue(v['videos'][0]['paused'])
 def test_hidden_or_malformed_not_current_proof(self):
  self.assertIsNone(clean({'visibility':'hidden','videos':[]}));self.assertIsNone(clean({'visibility':'visible','videos':None}))

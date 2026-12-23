import unittest
from devicecheck.stores.repair_attachment_targets import choose
class AttachmentTargetTests(unittest.TestCase):
 def state(self):return {'route':'#/repairForm','epoch_ms':100,'width':360,'height':772,'rect':{'x':100,'y':350,'width':20,'height':20}}
 def test_geometry_and_current_attempt(self):
  self.assertEqual(choose(self.state(),(1080,2400),90),{'center':[330,1164]})
  self.assertIsNone(choose(self.state(),(1080,2400),101))
 def test_keyboard_or_wrong_route_not_used(self):
  s=self.state();s['height']=488
  self.assertIsNone(choose(s,(1080,2400),90))
  s=self.state();s['route']='#/other'
  self.assertIsNone(choose(s,(1080,2400),90))

import unittest
from unittest.mock import Mock
from devicecheck.automation.playback_probe import run
class PlaybackProbeTests(unittest.TestCase):
 def state(self,paused,time,ended=False):return {'route':'/webos/sub-app/study/courseCenter/detail','paused':paused,'ended':ended,'time':time,'duration':23.4}
 def test_play_pause_resume_requires_stable_pause_and_advancing_resume(self):
  states=[self.state(True,0),self.state(True,.3),self.state(True,.3),self.state(False,.4),self.state(False,1)]
  transport=Mock();reader=Mock(side_effect=states);e=Mock();e.stopped.return_value=False
  proof=run(e,transport,[535,586],(1080,2400),reader=reader,sleep=lambda _:None,clock=lambda:0)
  self.assertTrue(proof['complete']);self.assertEqual(transport.run.call_count,2)
  self.assertIn("sleep 0.4",transport.run.call_args_list[0].args[0][1])
 def test_ended_after_first_play_is_not_pause_or_success(self):
  transport=Mock();e=Mock();e.stopped.return_value=False
  proof=run(e,transport,[535,586],(1080,2400),reader=Mock(side_effect=[self.state(True,23.3),self.state(True,23.4,True),self.state(True,23.4,True)]),sleep=lambda _:None,clock=lambda:0)
  self.assertFalse(proof['complete']);self.assertEqual(transport.run.call_count,1)
 def test_unknown_page_has_no_physical_actions(self):
  transport=Mock()
  self.assertIsNone(run(Mock(),transport,[535,586],(1080,2400),reader=lambda *a:None))
  transport.run.assert_not_called()
 def test_unchanged_initial_pause_is_not_a_completed_probe(self):
  transport=Mock();e=Mock();e.stopped.return_value=False
  proof=run(e,transport,[535,586],(1080,2400),reader=Mock(side_effect=[self.state(True,0),self.state(True,0),self.state(True,0)]),sleep=lambda _:None,clock=lambda:0)
  self.assertFalse(proof['complete']);self.assertEqual(transport.run.call_count,1)

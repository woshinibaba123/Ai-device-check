import unittest
from unittest.mock import Mock, patch
from devicecheck.ai import ai_operator

class UnlimitedRoundsTests(unittest.TestCase):
    def test_legacy_round_limit_is_ignored(self):
        config=ai_operator.validate({'goal':'查看页面','share_page':True,'max_actions':1})
        self.assertNotIn('max_actions',config)
        self.assertEqual(config['seconds'],float('inf'))
    def test_legacy_seconds_do_not_abort_but_request_is_bounded(self):
        from tests.ai.test_ai_operator import Device
        device=Device()
        ticks=iter([0])
        ask=Mock(return_value={'action':'blocked','reason':'缺少业务数据'})
        with patch.object(ai_operator.automation,'parse_ui',return_value=device.nodes):
            result=ai_operator.run(device,{'goal':'查看页面','share_page':True,'max_actions':1,
                'seconds':30,'fast_mode':False},clock=lambda:next(ticks,31),ask=ask)
        self.assertEqual(result['termination'],'needs_review')
        ask.assert_called_once()
        self.assertTrue(0<ask.call_args.kwargs['timeout']<=180)

    def test_visual_wait_is_bounded_without_progress(self):
        from tests.ai.test_ai_operator import Device
        from devicecheck.vision import visual_flow
        with patch.object(ai_operator,'observe',side_effect=TimeoutError()), \
             patch.object(ai_operator.cancellation.Control,'sleep'), \
             patch.object(visual_flow,'step',return_value={'action':'wait','_scene':'same'}) as step:
            result=ai_operator.run(Device(),{'goal':'查看页面','share_page':True})
        self.assertEqual(result['termination'],'visual_flow_blocked')
        self.assertEqual(step.call_count,8)

    def test_visual_scene_progress_resets_wait_budget(self):
        from tests.ai.test_ai_operator import Device
        from devicecheck.vision import visual_flow
        replies=[{'action':'wait','_scene':scene} for scene in ('one','two') for _ in range(7)]
        replies.append({'action':'done'})
        with patch.object(ai_operator,'observe',side_effect=TimeoutError()), \
             patch.object(ai_operator.cancellation.Control,'sleep'), \
             patch.object(visual_flow,'step',side_effect=replies):
            result=ai_operator.run(Device(),{'goal':'查看页面','share_page':True,'max_actions':1})
        self.assertEqual(result['termination'],'goal_complete')

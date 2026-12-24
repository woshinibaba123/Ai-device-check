import unittest
from devicecheck.vision.visual_store import validate_search,canonical

class StoreIdentityTests(unittest.TestCase):
    def page(self,names,text='塘人｜创意本帮菜(奥特莱斯店)'):
        return {'page':'store_search','search_text':text,'store_names':names}
    def test_exact_branch_accepts_typographic_variants(self):
        validate_search(self.page(['塘人|创意本帮菜（奥特莱斯店）']),'塘人｜创意本帮菜(奥特莱斯店)')
    def test_wrong_branch_rejected(self):
        with self.assertRaises(ValueError):validate_search(self.page(['塘人｜创意本帮菜(其他店)']),'塘人｜创意本帮菜(奥特莱斯店)')
    def test_duplicate_rejected(self):
        name='塘人｜创意本帮菜(奥特莱斯店)'
        with self.assertRaises(ValueError):validate_search(self.page([name,name]),name)
    def test_input_not_confirmed_rejected(self):
        with self.assertRaises(ValueError):validate_search(self.page(['塘人'],text=''),'塘人')

    def test_first_result_policy_accepts_multiple_cards(self):
        name='塘人｜创意本帮菜(奥特莱斯店)'
        self.assertEqual(validate_search(self.page(['第一张门店','第二张门店']),name,first_result=True),'第一张门店')
    def test_first_result_requires_nonempty_list(self):
        with self.assertRaises(ValueError):validate_search(self.page([]),'塘人｜创意本帮菜(奥特莱斯店)',first_result=True)

class VerifiedFirstResultTests(unittest.TestCase):
    def test_visible_card_requires_correct_search_text(self):
        from devicecheck.vision.visual_store import verified_first_result
        with self.assertRaises(ValueError):
            verified_first_result({'page':'store_search','search_text':'其他门店','store_names':['第一张门店']},'目标门店')
    def test_matching_input_accepts_visible_card(self):
        from devicecheck.vision.visual_store import verified_first_result
        self.assertEqual(verified_first_result({'page':'store_search','search_text':'目标门店','store_names':['目标门店']},'目标门店'),'目标门店')

class IdentityWaitTests(unittest.TestCase):
    def test_transition_retries_without_clicking_again(self):
        import time
        from unittest.mock import Mock
        from devicecheck.vision.visual_store import wait_identity
        transport=Mock();control=Mock()
        query=Mock(side_effect=[{'page':'other','store_name':''},{'page':'store_detail','store_name':'目标门店'}])
        identity=wait_identity(transport,query,'目标门店',control,time.monotonic()+30,Mock())
        self.assertEqual(identity['store_name'],'目标门店')
        self.assertEqual(query.call_count,2)
        transport.tap.assert_not_called()
        control.sleep.assert_called_once()

    def test_wrong_identity_is_bounded_and_reports_actual_name(self):
        import time
        from unittest.mock import Mock
        from devicecheck.vision.visual_store import wait_identity
        transport=Mock();query=Mock(return_value={'page':'store_detail','store_name':'其他门店'})
        with self.assertRaisesRegex(ValueError,'实际门店=其他门店'):
            wait_identity(transport,query,'目标门店',Mock(),time.monotonic()+30,Mock())
        self.assertEqual(query.call_count,4)
        transport.tap.assert_not_called()

class QueryAccountingTests(unittest.TestCase):
    def test_failed_query_is_counted_immediately(self):
        from unittest.mock import Mock,patch
        from devicecheck.vision import visual_store
        e=Mock();e.stopped=lambda:False
        callback=Mock()
        with patch.object(visual_store,'AndroidVisual'),patch.object(visual_store.midscene_bridge,'query',side_effect=ValueError('model failed')):
            with self.assertRaisesRegex(ValueError,'model failed'):
                visual_store.enter(e,'目标门店',{},on_query=callback)
        callback.assert_called_once()

class StoreEntryRegression(unittest.TestCase):
    def test_second_exact_card_needs_detail_title_confirmation(self):
        from unittest.mock import Mock,patch
        from devicecheck.vision import visual_store
        from devicecheck.vision.vision_probe import test_image
        e=Mock(secrets=[])
        e.stopped.return_value=False
        search={'page':'store_search','search_text':'目标门店','store_names':['其他门店','目标门店']}
        for title in ('其他门店','目标门店'):
            detail={'page':'store_detail','store_name':title}
            replies=[{'value':v} for v in [search,{'center':[150,220]}]+[detail]*4]
            with patch.object(visual_store,'AndroidVisual') as visual, \
                    patch.object(visual_store,'frame_matches',return_value=True), \
                    patch.object(visual_store.midscene_bridge,'query',side_effect=replies) as query, \
                    patch.object(visual_store.cancellation.Control,'sleep'):
                visual.return_value.screenshot.return_value=test_image()
                if title=='目标门店':
                    result=visual_store.enter(e,'目标门店',{})
                    self.assertEqual(result['selected_store'],title)
                    self.assertEqual(result['model_calls'],3)
                else:
                    with self.assertRaisesRegex(ValueError,'已点击门店卡片'):
                        visual_store.enter(e,'目标门店',{})
                self.assertIn('目标门店',query.call_args_list[1].args[1])
                visual.return_value.tap.assert_called_once()

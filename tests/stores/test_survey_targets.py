import unittest
from unittest.mock import patch
from devicecheck.stores import survey_targets


class SurveyTargetsTests(unittest.TestCase):
    def setUp(self):
        self.data={'survey_id':'520759986618369','store_id':'S00874368'}
        self.state={'survey_id':self.data['survey_id'],'store_id':self.data['store_id'],'width':360,'height':772,'targets':[
            {'type':'bool','label':'4. 是否需要倒车入库','option':'是','rect':{'x':20,'y':400,'width':150,'height':35}},
            {'type':'bool','label':'4. 是否需要倒车入库','option':'否','rect':{'x':190,'y':400,'width':150,'height':35}}]}

    def test_exact_question_and_option_use_actual_rect(self):
        point=survey_targets.choose_target(self.state,'题4 是否需要倒车入库 选项「是」','tap',self.data,(1080,2400))
        self.assertEqual(point['center'],[285,1336.5])

    def test_wrong_record_and_ambiguous_field_are_rejected(self):
        self.assertIsNone(survey_targets.choose_target(self.state,'题4 是否需要倒车入库 选项「是」','tap',dict(self.data,survey_id='other'),(1080,2400)))
        self.state['targets'].append(self.state['targets'][0])
        self.assertIsNone(survey_targets.choose_target(self.state,'题4 是否需要倒车入库 选项「是」','tap',self.data,(1080,2400)))

    def test_keyboard_viewport_cannot_shift_coordinates(self):
        self.state['height']=500
        self.assertIsNone(survey_targets.choose_target(self.state,'题4 是否需要倒车入库 选项「是」','tap',self.data,(1080,2400)))

    def test_remote_call_below_viewport_requires_finger_up(self):
        self.state['questions']=[{'key':'remoteCall','rect':{'top':800,'bottom':900}}]
        self.assertEqual(survey_targets.choose_scroll_direction(self.state,'远程呼叫字段在下方，向下滚动',self.data),'up')
        self.state['questions'][0]['rect']={'top':-200,'bottom':-100}
        self.assertEqual(survey_targets.choose_scroll_direction(self.state,'返回远程呼叫字段',self.data),'down')

    def test_numeric_field_rejects_note_with_embedded_date(self):
        point={'field_type':'digit'}
        self.assertEqual(survey_targets.numeric_input(point,'test_note','回归_1114081002',{'test_number':'1'}),('test_number','1'))
        self.assertEqual(survey_targets.numeric_input(point,'elevator_width','100',{'test_number':'1'}),('elevator_width','100'))
        with self.assertRaises(ValueError):survey_targets.numeric_input(point,'test_note','回归_1114',{})

    def test_validation_hint_only_accepts_this_record(self):
        state=dict(self.data,valid=False,message='',unanswered=[{'question':'是否有对接设备','empty_images':['shelvesAreaPic']}])
        with patch.object(survey_targets.debug_overlay,'suppress',return_value=state):
            self.assertFalse(survey_targets.validation_hint(None,self.data)['valid'])
            self.assertIsNone(survey_targets.validation_hint(None,dict(self.data,survey_id='other')))

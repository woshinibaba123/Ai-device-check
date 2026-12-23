import unittest
from devicecheck.reports.media_evidence import clean
class MediaEvidenceTests(unittest.TestCase):
 def test_metadata_whitelist_and_route(self):
  e={'kind':'file_selection','route':'https://example.com/report.html#/repairForm','epoch_ms':1,'files':[{'type':'video/mp4','size':209714176,'name':'private.mp4','content':'secret'}]}
  self.assertEqual(clean(e)['files'],[{'type':'video/mp4','size':209714176,'limit_bytes':209715200,'limit_relation':'below'}])
  self.assertIsNone(clean(dict(e,route='#/other')))
 def test_invalid_values_not_proof(self):
  self.assertIsNone(clean({'kind':'media_snapshot','route':'#/repairForm','epoch_ms':float('nan'),'files':[]}))
  r=clean({'kind':'media_snapshot','route':'#/repairForm','epoch_ms':1,'files':[{'type':'secret path','size':True,'status':'secret'}]})
  self.assertEqual(r['files'],[{'type':'','size':None,'status':'other'}])
 def test_actual_limit_arithmetic_distinguishes_under_and_over(self):
  for size,relation in [(209714176,'below'),(209715200,'at'),(209716224,'above')]:
   r=clean({'kind':'file_selection','route':'#/repairForm','epoch_ms':1,'files':[{'type':'video/mp4','size':size}]})
   self.assertEqual(r['files'][0]['limit_relation'],relation)
 def test_feedback(self):
  self.assertEqual(clean({'kind':'media_feedback','route':'#/repairForm','epoch_ms':1,'message':'视频不能超过200M'})['message'],'视频不能超过200M')
 def test_under_limit_transport_error_cannot_certify_size_limit(self):
  from devicecheck.reports.media_evidence import missing_size_rejections
  events=[{'kind':'file_selection','epoch_ms':1,'files':[{'type':'video/mp4','size':209714176}]},{'kind':'media_snapshot','epoch_ms':2,'files':[{'type':'video/mp4','size':209714176,'status':'failed'}]}]
  self.assertEqual(missing_size_rejections(events),['image','video'])
 def test_oversize_toast_does_not_pass_if_file_was_accepted(self):
  from devicecheck.reports.media_evidence import missing_size_rejections
  events=[{'kind':'file_selection','epoch_ms':1,'files':[{'type':'image/png','size':33216693}]},{'kind':'media_feedback','epoch_ms':2,'message':'图片不能超过30M'}]
  self.assertEqual(missing_size_rejections(events),['video'])
  events.append({'kind':'media_snapshot','epoch_ms':3,'files':[{'type':'image/png','size':33216693,'status':'done'}]})
  self.assertEqual(missing_size_rejections(events),['image','video'])

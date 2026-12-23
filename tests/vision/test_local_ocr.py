import unittest,json,subprocess
from unittest.mock import patch
from devicecheck.vision.vision_probe import test_image
from devicecheck.vision import local_ocr
class Tests(unittest.TestCase):
 def test_feedback_reads_validation_and_upload_result_not_upload_button(self):
  rows=[{'text':s,'confidence':1} for s in ('问题日志上传','问题描述不能为空','上传成功')]
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertEqual(local_ocr.action_feedback(test_image()),['问题描述不能为空','上传成功'])
 def test_survey_total_uses_its_own_numeric_row(self):
  def row(text,x,y,w=.1):return {'text':text,'confidence':1,'x':x,'y':y,'width':w,'height':.02}
  rows=[row('勘察编辑',.4,.05),row('数量',.1,.23),row('2',.87,.23),row('T系列（平层送餐）机器人：',.1,.30,.5),row('1',.87,.30),row('W系列（跨楼层送物）机器人：',.1,.37,.5),row('1',.87,.37)]
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   point=local_ocr.locate_survey_robot_input(test_image(),'robot_total')
   import io
   from PIL import Image
   self.assertAlmostEqual(point['center'][1],.24*Image.open(io.BytesIO(test_image())).height)
  rows.append(row('3',.75,.23))
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertIsNone(local_ocr.locate_survey_robot_input(test_image(),'robot_total'))
 def run_rows(self,rows):
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   return local_ocr.locate_mac(test_image(),'C4:3C:B0:AA:F9:CF')
 def test_unique_mac(self):
  r={'text':'C4:3C:BO:AA:F9:CF','confidence':1,'x':.1,'y':.2,'width':.5,'height':.1}
  self.assertEqual(self.run_rows([r])['center'],[140,75])
  self.assertIsNone(self.run_rows([r,r]))
 def test_wrong_or_low_confidence(self):
  self.assertIsNone(self.run_rows([{'text':'C4:3C:B0:AA:F9:00','confidence':1}]))
  self.assertIsNone(self.run_rows([{'text':'C4:3C:B0:AA:F9:CF','confidence':.3}]))

class HeaderTests(unittest.TestCase):
 def test_store_chevron_is_bound_to_exact_title_not_neighbor(self):
  import io
  from PIL import Image,ImageDraw
  im=Image.new('RGB',(1080,2400),'white');draw=ImageDraw.Draw(im)
  draw.line([(955,1060),(975,1080),(955,1100)],fill=(200,200,200),width=6)
  rows=[{'text':t,'confidence':1,'y':.97} for t in ('首页','门店','消息','我的')]
  rows += [{'text':'全部','y':.13},{'text':'验证绑定门店','confidence':1,'y':.4,'height':.02},{'text':'S00874368','y':.435}]
  def locate(name):
   out=io.BytesIO();im.save(out,format='PNG')
   with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
    return local_ocr.locate_store_arrow(out.getvalue(),name)
  point=locate('验证绑定门店')['center'];self.assertAlmostEqual(point[1],1080,delta=2)
  self.assertIsNone(locate('相邻的门店'))
  draw.line([(955,1120),(975,1140),(955,1160)],fill=(200,200,200),width=6)
  self.assertIsNone(locate('验证绑定门店'))

 def test_profile_menu_never_confuses_deployment_with_logout(self):
  labels=('通用设置','关于','联系客服','部署运营','退出账号')
  rows=[{'text':text,'confidence':1,'x':.2,'y':.1+i*.15,'width':.2,'height':.03} for i,text in enumerate(labels)]
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertAlmostEqual(local_ocr.locate_profile_menu(test_image(),'部署运营')['center'][1],144.75)
   self.assertIsNone(local_ocr.locate_profile_menu(test_image(),'退出账号'))
  rows[2]['confidence']=.3
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertIsNotNone(local_ocr.locate_profile_menu(test_image(),'关于'))
   self.assertIsNone(local_ocr.locate_profile_menu(test_image(),'联系客服'))
  rows.append(dict(rows[3]))
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertIsNone(local_ocr.locate_profile_menu(test_image(),'部署运营'))

 def test_more_menu_distinguishes_policy_from_summary_and_agreement(self):
  names=('隐私政策摘要','隐私政策','用户协议','个人信息收集清单','第三方信息共享清单','应用权限申请与使用说明','权限系统管理')
  rows=[{'text':name,'confidence':1,'x':.1,'y':.15+i*.07,'width':.4,'height':.02} for i,name in enumerate(names)]
  rows.append({'text':'更多','confidence':1,'x':.45,'y':.05})
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   policy=local_ocr.locate_more_menu(test_image(),'隐私政策')
   summary=local_ocr.locate_more_menu(test_image(),'隐私政策摘要')
   agreement=local_ocr.locate_more_menu(test_image(),'用户协议')
   self.assertLess(summary['center'][1],policy['center'][1]);self.assertLess(policy['center'][1],agreement['center'][1])
  rows.pop()
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertIsNone(local_ocr.locate_more_menu(test_image(),'隐私政策'))

 def test_spanish_profile_uses_translated_rows_not_about_coordinates(self):
  names=local_ocr.PROFILE_MENUS['es']
  rows=[{'text':text,'confidence':1,'x':.1,'y':.1+i*.15,'width':.6,'height':.03} for i,text in enumerate(names)]
  rows[0]['text']='Configuracion general';rows[-1]['text']='Cerrar sesion'
  self.assertEqual(local_ocr.profile_menu_label('菜单项Configuracion general'),'Configuración general')
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')) as run:
   general=local_ocr.locate_profile_menu(test_image(),'Configuración general')
   about=local_ocr.locate_profile_menu(test_image(),'Acerca de')
   self.assertLess(general['center'][1],about['center'][1]);self.assertIn('es-ES',run.call_args.args[0][-1])

 def test_store_search_requires_all_filters_and_unique_header_text(self):
  rows=[{'text':t,'confidence':1,'x':.1,'y':.96,'width':.2,'height':.03} for t in ('首页','门店','消息','我的')]
  rows.append({'text':'全部','confidence':1,'y':.14})
  hint={'text':'请输入门店名称','confidence':1,'x':.15,'y':.08,'width':.4,'height':.02};rows.append(hint)
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertEqual(local_ocr.locate_store_search(test_image())['center'],[140,27])
  rows.append(dict(hint))
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertIsNone(local_ocr.locate_store_search(test_image()))
  rows=rows[1:-1]
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertIsNone(local_ocr.locate_store_search(test_image()))

 def test_full_title_and_device_anchors_required(self):
  from unittest.mock import patch
  rows=[{'text':'门店A','confidence':1,'y':.05},{'text':'设备','confidence':1,'y':.95},{'text':'清洁面积','confidence':1,'y':.6}]
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertTrue(local_ocr.verified_store_header(test_image(),'门店A'))
   self.assertFalse(local_ocr.verified_store_header(test_image(),'门店B'))
  rows.pop()
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertFalse(local_ocr.verified_store_header(test_image(),'门店A'))

class FooterTests(unittest.TestCase):
 def test_unique_complete_footer_required(self):
  rows=[{'text':t,'confidence':1,'x':i*.25+.02,'y':.82,'width':.1,'height':.13} for i,t in enumerate(('首页','门店','消息','我的'))]
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   point=local_ocr.locate_bottom_tab(test_image(),'门店')['center']
   self.assertAlmostEqual(point[0],128);self.assertAlmostEqual(point[1],288.75)
  rows.pop()
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertIsNone(local_ocr.locate_bottom_tab(test_image(),'门店'))
 def test_duplicate_footer_label_is_ambiguous(self):
  rows=[{'text':t,'confidence':1,'x':i*.25+.02,'y':.82,'width':.1,'height':.13} for i,t in enumerate(('首页','门店','消息','我的'))]
  rows.append(dict(rows[1]))
  with patch.object(local_ocr.Path,'is_file',return_value=True),patch.object(local_ocr.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(rows),'')):
   self.assertIsNone(local_ocr.locate_bottom_tab(test_image(),'门店'))

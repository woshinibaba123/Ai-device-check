import io,json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
import automation,case_runner,case_workbook,popup_handler

class CaseRunRegressions(unittest.TestCase):
    def test_system_location_permission_precedes_app_ownership(self):
        permission='<hierarchy><node class="android.widget.Button" package="com.android.permissioncontroller" resource-id="com.android.permissioncontroller:id/permission_allow_foreground_only_button" text="使用应用时允许" clickable="true"/></hierarchy>'
        home='<hierarchy><node class="android.widget.Button" package="com.example" text="首页" clickable="true"/><node class="android.widget.Button" package="com.example" text="Ready" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None);e.app_package='com.example'
        current=[permission];taps=[]
        def tap(n):taps.append(n['label']);current[0]=home
        case={'id':'c','sheet':'S','row':1,'title':'Ready','group':'手机 App','priority':'P0','precondition':'','mobile':True,'steps':'Ready','expected':'Ready','plan_text':json.dumps({'steps':[{'action':'assert','value':'Ready'}]})}
        with patch.object(e,'settled_source',side_effect=lambda:current[0]),patch.object(e,'tap',side_effect=tap):
            r=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions'},lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(taps[0],'使用应用时允许');self.assertEqual(r[0]['result'],'pass')
    def test_observation_does_not_hide_wrong_foreground_app(self):
        import excel_execution_policy
        xml='<hierarchy><node class="android.widget.Button" package="com.other" text="Ready" clickable="true"/></hierarchy>'
        e=automation.Explorer(lambda *a:None,'s','Android',lambda _:None,lambda *a:None);e.app_package='com.example'
        plan={'execution_policy':excel_execution_policy.POLICY,'requires':[{'action':'assert','value':'Ready'}],'steps':[{'action':'assert','value':'Ready'}]}
        case={'id':'c','sheet':'S','row':1,'title':'Ready','group':'手机 App','priority':'P0','precondition':'','mobile':True,'steps':'Ready','expected':'Ready','plan_text':json.dumps(plan)}
        with patch.object(e,'settled_source',return_value=xml):
            result=case_runner.run(e,{'cases':[case]},{'evidence_policy':'assertions','start_from_current':True},lambda _:None,lambda *a:None,lambda _:None,lambda:False,lambda _:None)
        self.assertEqual(result[0]['result'],'fail');self.assertEqual(result[0]['status'],'执行受阻')

    def test_webview_business_cancel_and_modal_barrier_are_not_auto_closed(self):
        for label in ('Dismiss','取消','Cancel'):
            xml='<hierarchy><node class="android.webkit.WebView" package="com.example"/><node class="android.view.View" package="com.example" text="'+label+'" clickable="true"/></hierarchy>'
            self.assertIsNone(popup_handler.close_target(automation.parse_ui(xml))[0])
        self.assertIsNone(popup_handler.close_target(automation.parse_ui('<hierarchy><node class="android.view.View" text="Dismiss" clickable="true"/></hierarchy>'))[0])
        xml='<hierarchy><node class="android.webkit.WebView"/><node class="android.app.Dialog"><node text="Dismiss" clickable="true"/></node></hierarchy>'
        self.assertIsNone(popup_handler.close_target(automation.parse_ui(xml))[0])

    def test_permission_ids_require_system_package(self):
        nodes=automation.parse_ui('<hierarchy><node class="android.widget.Button" package="com.example" resource-id="com.example:id/permission_allow_foreground_only_button" text="unknown" clickable="true"/></hierarchy>')
        self.assertIsNone(popup_handler.permission_target(nodes)[0])
        next(n for n in nodes if n['id'])['package']='com.android.permissioncontroller'
        self.assertIsNotNone(popup_handler.permission_target(nodes)[0])
    def test_parsed_suite_exports_all_rows_and_honest_results(self):
        cases=[{'id':str(i),'title':'用例'+str(i),'priority':'P0','steps':'填写地址','expected':'保存成功','precondition':'测试账号'} for i in range(3)]
        book={'ai':True,'content':json.dumps({'cases':cases}).encode(),'cases':cases,'sheets':[]}
        results=[{'id':'0','result':'review','status':'已记录，继续下一用例','reason':'定位权限阻塞','steps':[]},{'id':'1','result':'skip','status':'已跳过','reason':'缺少数据库'}]
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'results.xlsx';case_workbook.export_results(book,results,p)
            with zipfile.ZipFile(p) as z:
                self.assertIsNone(z.testzip());root=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
                vals={c.get('r'):''.join(c.itertext()) for c in root.findall('.//m:c',case_workbook.NS)}
                self.assertEqual(vals['H5'],'待复核');self.assertEqual(vals['H6'],'跳过');self.assertEqual(vals['H7'],'未执行');self.assertIn('定位权限',vals['J5'])
                self.assertEqual(vals['K5'],'0');self.assertEqual(root.find('m:autoFilter',case_workbook.NS).get('ref'),'A4:L7')

if __name__=='__main__':unittest.main()

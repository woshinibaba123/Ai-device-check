import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from devicecheck.ai import codebuddy_bridge as bridge
from devicecheck.cases import case_runner, data_variables as variables, excel_ai, parsed_cases
from devicecheck.cases.excel_execution_policy import search_operations


class VariableTests(unittest.TestCase):
    def test_runtime_uses_new_data_and_preserves_template(self):
        with TemporaryDirectory() as root:
            store=parsed_cases.Store(Path(root)/'.runtime/parsed-case-library')
            key='f'*32
            row=dict(id='C1',title='搜索',steps='搜索',expected='结果',priority='P1')
            store.commit(dict(id=key,name='示例',revision=0,cases=[row]))
            plan={'requires':[{'action':'assert','value':'${入口}'}],'steps':[
                {'action':'input','by':'id','value':'search','text':'${关键词}'},
                {'action':'tap','value':'查找${关键词}'},
                {'action':'assert','value':'${结果}'}]}
            saved=store.update_case(key,1,'C1',{'plan':plan,'test_data':'入口=列表\n关键词：甲\n结果＝成功'})
            def preview():
                return case_runner.preview(store.book(key),{})['cases'][0]
            self.assertEqual(preview()['plan']['steps'][0]['text'],'甲')
            saved=store.update_case(key,saved['revision'],'C1',{'test_data':'【1】入口=首页\n关键词 : 乙\n结果＝通过'})
            self.assertEqual(saved['cases'][0]['plan'],plan)
            resolved=preview()['plan']
            self.assertEqual(resolved['requires'][0]['value'],'首页')
            self.assertEqual([s.get('text',s['value']) for s in resolved['steps']],['乙','查找乙','通过'])
            store.update_case(key,saved['revision'],'C1',{'test_data':'关键词=甲\n关键词：乙'})
            result=preview()
            self.assertFalse(result['ready'])
            self.assertIn('冲突：关键词',result['reason'])
            self.assertIn('缺少必需变量',result['reason'])
            self.assertIn('结果',result['reason'])

    def test_selectors_and_multiple_references(self):
        name="""Bob's "A" """
        plan={'steps':[{'action':'web_tap','by':'xpath','value':"""//a[text()='${名称}']"""},
                       {'action':'web_assert','by':'css','value':'[title="${名称}"]','text':'${名称} ${sku}'}]}
        result=variables.resolve(plan,'名称 = '+name+'\nsku: A=B:C\nsku＝A=B:C')['steps']
        self.assertIn('concat(',result[0]['value'])
        self.assertIn(chr(92)+'"',result[1]['value'])
        self.assertEqual(result[1]['text'],name+'A=B:C')
        with self.assertRaises(variables.DataError):
            variables.resolve({'steps':[dict(plan['steps'][0],value='//a[${名称}]')]},'名称=1')

    def test_credentials_runtime_and_structure(self):
        for key in ['账号','密码','test_password','密码确认','account']:
            with self.assertRaises(variables.DataError):variables.check_credentials(key+'＝value')
            with self.assertRaises(variables.DataError):
                variables.resolve({'steps':[{'action':'input','value':'field','text':'${'+key+'}'}]},'')
        self.assertNotIn('SuperSecret',excel_ai.safe_text('密码＝SuperSecret'))
        for step in [{'action':'input_local','text':'${输入}'},{'action':'tap','by':'id','value':'${输入}'},
                     {'action':'input','by':'field','value':'password','text':'${输入}'},
                     {'action':'web_save','api':{'path':'${输入}'}}]:
            with self.assertRaises(variables.DataError):variables.resolve({'steps':[step]},'输入=甲')
        original={'steps':[{'action':'web_input','text':'${storefront_store}'}]}
        self.assertIs(variables.resolve(original,'storefront_store=bad'),original)

    def test_ai_binding_and_search_repair_retain_reference(self):
        operations=[{'action':'web_input','by':'css','value':'input','text':'${关键词}'},
                    {'action':'web_assert','value':'${结果}'}]
        business={'action':'搜索框输入旧值','expected':'显示匹配内容'}
        self.assertEqual(search_operations(business,operations)[0]['text'],'${关键词}')
        doc=bridge.business_document({'cases':[{'title':'搜索','expected':'显示结果','business_steps':[business]}]})
        result=bridge.apply_bindings(doc,{'bindings':[{'case_id':1,'start_state':'home','steps':[
            {'business_step':1,'operations':operations}]}]})
        self.assertEqual(result['cases'][0]['plan']['steps'],operations)

    def test_generated_literals_reuse_only_unique_values(self):
        plan={'steps':[{'action':'input','by':'id','value':'nick','text':'小林'},
                       {'action':'assert_input','by':'id','value':'nick','text':'小林'}]}
        bound=variables.prefer_references(plan,'昵称＝小林')
        self.assertEqual([i['text'] for i in bound['steps']],['${昵称}']*2)
        self.assertEqual(variables.prefer_references(plan,'昵称=小林\n门店名=小林'),plan)
        self.assertEqual(variables.resolve(bound,'昵称=小林'),plan)
        self.assertNotIn('sensitive',variables.mask_credentials('【1】密码＝abc sensitive\n登录账号=test'))

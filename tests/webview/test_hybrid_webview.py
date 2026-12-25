import unittest
from unittest.mock import Mock,patch
from devicecheck.automation import automation
from devicecheck.webview import hybrid_webview
from devicecheck.cases import case_runner

class HybridTests(unittest.TestCase):
    def test_staff_audit_opens_one_store_through_the_list_selector(self):
        import json,shutil,subprocess
        e=self.explorer()
        web=hybrid_webview.WebView(e)
        web.js=Mock(return_value={'count':1,'selectorMatches':6,
                                  'element':{automation.ELEMENT:'store-entry'}})
        web.perform({'action':'web_tap','by':'css','value':hybrid_webview.STORE_AUDIT_ENTRY})
        self.assertEqual(web.js.call_args.args[1][7:],[None,False,True])
        e.call.assert_called_once_with('POST',e.base+'/element/store-entry/click',{})
        node=shutil.which('node')
        if not node:self.skipTest('Node required for DOM script test')
        script,args=web.js.call_args.args
        fixture="""
const location={hash:'#/staffAccountManage/'};
const selector=ARGS[1];
const buttons=Array.from({length:6},(_,index)=>({
  index,tagName:'BUTTON',disabled:index===0,
  getClientRects:()=>[{}],getAttribute:()=>null,contains:()=>false,
  closest:value=>value.includes('staff-account-store-row')?{dataset:{storeId:String(index+1)}}:null
}));
const document={getElementById:()=>null,querySelectorAll:value=>value===selector?buttons:[]};
const getComputedStyle=()=>({visibility:'visible'});
const find=new Function('document','location','getComputedStyle','args',
  'return (function(){'+SCRIPT+'}).apply(null,args)');
const selected=find(document,location,getComputedStyle,ARGS);
location.hash='#/other/';
const other=find(document,location,getComputedStyle,ARGS);
process.stdout.write(JSON.stringify([selected.count,selected.element.index,other.count]));
""".replace('ARGS',json.dumps(args)).replace('SCRIPT',json.dumps(script))
        result=json.loads(subprocess.check_output([node,'-e',fixture],text=True))
        self.assertEqual(result,[1,1,0])

    def test_unsupported_storefront_entry_is_blocked_before_click(self):
        e=self.explorer()
        web=hybrid_webview.WebView(e)
        web.js=Mock(return_value={'count':1,'storefront_unsupported':True})
        with self.assertRaisesRegex(hybrid_webview.StorefrontUnsupported,'不支持上传'):
            web.perform({'action':'web_tap','by':'css','value':'[data-testid="store-address-change-storefront-photo"]'})
        e.call.assert_not_called()

    def test_storefront_search_restores_list_position_before_typing(self):
        e=self.explorer()
        e.stopped=lambda:False
        web=hybrid_webview.WebView(e)
        web.js=Mock(side_effect=[True,{'count':1,'element':{automation.ELEMENT:'search'},
                                      'editable':True,'value':''}])
        selector='[data-testid="store-address-search"]'
        web.perform({'action':'web_input','by':'css','value':selector,'text':'测试门店',
                     'restore_storefront_search':True})
        self.assertIn('scrollIntoView',web.js.call_args_list[0].args[0])
        e.call.assert_called_once_with('POST',e.base+'/element/search/value',{'text':'测试门店'})

    def test_storefront_selection_can_pick_a_candidate_after_the_first(self):
        e=self.explorer()
        e.stopped=lambda:False
        web=hybrid_webview.WebView(e)
        options=[{'store_id':'11','store':'门店甲'},{'store_id':'22','store':'门店乙'}]
        web.js=Mock(return_value={'ready':True,'candidates':options})
        with patch.object(hybrid_webview.random,'choice',return_value=options[1]) as choose:
            result=web.perform({'action':'web_select_storefront_store','text':'问题门店'})
        choose.assert_called_once_with(options)
        self.assertEqual(result['store_id'],'22')
        self.assertEqual(web.js.call_args.args[1],['问题门店'])
        self.assertTrue(web.js.call_args.kwargs['read_only'])

    def test_storefront_explicit_store_never_picks_a_random_candidate(self):
        from devicecheck.stores import address_case_execution as address
        plan={'steps':[{'action':'web_input','value':'[data-testid="store-address-search"]','text':''},
                       {'action':'web_select_storefront_store','text':'原店'}]}
        search,select=address.bind_test_store(plan,'测试门店=324')['steps']
        self.assertEqual(search['text'],'324')
        e=self.explorer()
        e.stopped=lambda:False
        web=hybrid_webview.WebView(e)
        web.js=Mock(return_value={'ready':True,'candidates':[{'store':'其他店'},{'store':'324','store_id':'11'}]})
        with patch.object(hybrid_webview.random,'choice') as choose:
            self.assertEqual(web.perform(select)['store_id'],'11')
            choose.assert_not_called()

    def test_storefront_requires_repeated_finished_list_before_early_exit(self):
        e=self.explorer()
        e.stopped=lambda:False
        web=hybrid_webview.WebView(e)
        web.js=Mock(side_effect=[{'ready':True},{'scrolled':False},
                                 {'finishedRows':['1']},{'finishedRows':['1','2']},
                                 {'finishedRows':['1','2']}])
        with patch.object(hybrid_webview.time,'sleep'),self.assertRaisesRegex(case_runner.CaseBlocked,'候选门店'):
            web.perform({'action':'web_select_storefront_store'})
        self.assertEqual(web.js.call_count,5)
        self.assertEqual(web.js.call_args_list[1].args[0],hybrid_webview.SCROLL_PAGE)
        self.assertNotIn('visitVNode',web.js.call_args.args[0])

    def test_storefront_dom_completion_signals_and_loading(self):
        import json,shutil,subprocess
        if not shutil.which('node'):self.skipTest('Node required')
        e=self.explorer()
        e.stopped=lambda:False
        web=hybrid_webview.WebView(e)
        web.js=Mock(return_value={'candidates':[{'store':'A'}]})
        web.perform({'action':'web_select_storefront_store'})
        script=web.js.call_args.args[0]
        subprocess.run(['node','-e','const scan=new Function('+json.dumps(script)+');'+"""
const assert=require('assert');
global.location={hash:'#/storeAddressManage'};
global.getComputedStyle=()=>({visibility:'visible'});
let busy=false,empty=false;
const list={getClientRects:()=>[1],closest:()=>null,getAttribute:()=>null,
  querySelectorAll:()=>busy?[list]:[],querySelector:q=>empty&&q.includes('store-address-empty')?list:null,
  contains:()=>true,__vue__:{finished:false}};
const row={...list,dataset:{storeId:'1'},closest:q=>q.includes('.van-list')?list:null,querySelector:()=>null};
global.document={querySelector:()=>list,querySelectorAll:q=>!empty&&q.startsWith('article')?[row]:[]};
assert(!scan('').complete);
list.__vue__.finished=true;
assert.deepStrictEqual(scan('').finishedRows,['1']);
busy=true;
assert(!scan('').complete);
busy=false;empty=true;list.__vue__.finished=false;
assert.deepStrictEqual(scan('').finishedRows,[]);
"""],check=True)

    def test_storefront_empty_state_requires_confirmation_without_scrolling(self):
        e=self.explorer()
        e.stopped=lambda:False
        web=hybrid_webview.WebView(e)
        web.js=Mock(return_value={'ready':True,'complete':True,'finishedRows':[]})
        with patch.object(hybrid_webview.time,'sleep'),self.assertRaisesRegex(case_runner.CaseBlocked,'候选门店'):
            web.perform({'action':'web_select_storefront_store'})
        self.assertEqual(web.js.call_count,2)
        self.assertTrue(all(call.kwargs.get('read_only') for call in web.js.call_args_list))

    def test_storefront_plan_requires_selection_before_using_store_data(self):
        choose={'action':'web_select_storefront_store','text':'问题门店'}
        search={'action':'web_input','by':'css','value':'input[type=search]','text':'${storefront_store}'}
        verify={'action':'web_assert','by':'xpath','value':'//article[@data-store-id=${storefront_store_id}]'}
        case_runner.validate_plan({'steps':[choose,search,verify]})
        for steps in ([search,choose,verify],[verify,choose,search]):
            with self.assertRaises(ValueError):
                case_runner.validate_plan({'steps':steps})

    def test_id_click_measures_lookup_and_trigger_without_page_wait(self):
        e=self.explorer()
        web=hybrid_webview.WebView(e)
        web.js=Mock(return_value={'count':1,'element':{automation.ELEMENT:'target'},'label':'查询'})
        with patch.object(hybrid_webview.time,'monotonic',side_effect=[10,10.12,10.42]):
            result=web.perform({'action':'web_tap','by':'css','value':'[data-testid="store-address-search"]'})
        self.assertEqual(result['id_action_timing'],{
            'ids':['store-address-search'],'lookup_ms':120,'trigger_ms':300,'total_ms':420})
        e.call.assert_called_once_with('POST',e.base+'/element/target/click',{})

    def test_snapshot_excludes_hidden_dialog_text(self):
        import json,shutil,subprocess
        if not shutil.which('node'):self.skipTest('Node required')
        web=hybrid_webview.WebView(self.explorer())
        web.collect_diagnostics=Mock();web.js=Mock(return_value={})
        web.snapshot()
        script=web.js.call_args.args[0]
        part=script[script.index('const visibleText=[];'):script.index('const cssPath=')]
        fixture="""
const nodes=[{textContent:'新建任务',parentElement:{shown:true}},{textContent:'您尚未保存，确认退出?',parentElement:{shown:false}}];
nodes.forEach(n=>n.parentElement.closest=()=>null);
let i=0;const fixtureWalker={nextNode(){this.currentNode=nodes[i++];return !!this.currentNode;}};
const document={body:{},createTreeWalker:()=>fixtureWalker};const NodeFilter={SHOW_TEXT:4};const visible=p=>p.shown;
SCRIPT
process.stdout.write(JSON.stringify(visibleText));
""".replace('SCRIPT',part)
        self.assertEqual(json.loads(subprocess.check_output(['node','-e',fixture],text=True)),['新建任务'])

    def test_calendar_back_closes_only_unique_visible_close_button(self):
        import json, shutil, subprocess
        if not shutil.which('node'):self.skipTest('Node required for DOM script test')
        e=self.explorer();web=hybrid_webview.WebView(e)
        web.js=Mock(return_value='calendar_close')
        web.perform({'action':'web_back'})
        script=web.js.call_args.args[0]
        fixture="""
let clicked=0;
const close={getBoundingClientRect:()=>({left:0,top:0,width:20,height:20}),contains:e=>false,click:()=>clicked++};
const popup={getBoundingClientRect:()=>({width:300,height:600}),querySelectorAll:()=>Array(count).fill(close)};
const calendar={closest:()=>popup};
const document={querySelectorAll:s=>s==='.van-calendar'?[calendar]:[],elementFromPoint:()=>close};
const getComputedStyle=()=>({display:'block'});
const result=(new Function('document','getComputedStyle',SCRIPT))(document,getComputedStyle);
process.stdout.write(JSON.stringify({result,clicked}));
""".replace('SCRIPT',json.dumps(script))
        for count in (0,1,2):
            # Two distinct candidates must remain ambiguous.
            code=('const count='+str(count)+';'+fixture).replace('Array(count).fill(close)', 'Array.from({length:count},()=>({...close}))' if count==2 else 'Array(count).fill(close)')
            data=json.loads(subprocess.check_output(['node','-e',code],text=True))
            self.assertEqual(data['clicked'],1 if count==1 else 0)
            if count==1:self.assertEqual(data['result'],'calendar_close')
            else:self.assertTrue(data['result']['blocked'])

    def test_live_input_accepts_only_exact_dom_length_truncation(self):
        e=self.explorer()
        e.call.return_value={'count':1,'element':{automation.ELEMENT:'x'},'value':'任务名称','maxlength':4}
        web=hybrid_webview.WebView(e)
        step={'action':'web_assert_input','by':'css','value':'input','text':'任务名称_唯一后缀','allow_maxlength_truncation':True}
        self.assertTrue(web.perform(step)['input_truncated'])
        # Strict test-case assertions retain the original expected value.
        with self.assertRaises(hybrid_webview.H5InputMismatch):web.perform(dict(step,allow_maxlength_truncation=False))
        for actual,limit in [('任务',4),('其他名称',4),('任务名称',-1),('任务名称',None)]:
            e.call.return_value={'count':1,'element':{automation.ELEMENT:'x'},'value':actual,'maxlength':limit}
            with self.assertRaises(hybrid_webview.H5InputMismatch):web.perform(step)

    def test_truncation_uses_browser_utf16_length(self):
        e=self.explorer();e.call.return_value={'count':1,'element':{automation.ELEMENT:'x'},'value':'A😀','maxlength':3}
        result=hybrid_webview.WebView(e).perform({'action':'web_assert_input','value':'input','text':'A😀B','allow_maxlength_truncation':True})
        self.assertTrue(result['input_truncated'])

    def test_live_input_updates_local_data_for_later_readback(self):
        from devicecheck.ai import ai_operator
        from tests.ai.test_ai_operator import Device
        from unittest.mock import patch
        e=Device();data={'name':'任务名称_后缀'}
        with patch.object(hybrid_webview,'WebView') as web:
            web.return_value.__enter__.return_value.perform.side_effect=[{}, {'input_truncated':True,'maxlength':4}]
            ai_operator.execute(e,{'action':'input','target':'w0','data_key':'name'},
                {'w0':('web',{'tag':'input','text':'任务名称','selector':'input'})},data)
        self.assertEqual(data['name'],'任务名称')
        self.assertIn('任务名称',e.secrets)

    def test_manual_address_validation_is_not_a_store_save(self):
        e=self.explorer()
        e.call.return_value={'count':1,'element':{automation.ELEMENT:'x'},'label':'提交并校验','address_validation':True}
        hybrid_webview.WebView(e).perform({'action':'web_tap','by':'css','value':'.lp-manual button[type=submit]'})
        self.assertEqual(e.call.call_args.args[1],'/session/test/element/x/click')
        e.call.return_value={'count':1,'element':{automation.ELEMENT:'x'},'label':'提交并校验','address_validation':False}
        with self.assertRaises(RuntimeError):
            hybrid_webview.WebView(e).perform({'action':'web_tap','by':'css','value':'.other-submit'})

    def test_map_drag_sends_one_touch_gesture_and_rejects_invalid_offsets(self):
        e=self.explorer();web=hybrid_webview.WebView(e)
        web.js=Mock(side_effect=[{'count':1,'element':{automation.ELEMENT:'map'}}, {'x':0,'y':0,'width':360,'height':368,'vw':360,'vh':600}])
        result=web.perform({'action':'web_drag','by':'css','value':'.lp-map-area','dx':.2,'dy':.1})
        self.assertEqual(result['start'],[180,184]);self.assertEqual(result['end'],[252,221])
        self.assertEqual(e.call.call_count,1)
        self.assertEqual(e.call.call_args.args[1],'/session/test/actions')
        for dx,dy in [(0,0),(.5,0),(float('nan'),0),(True,.1)]:
            with self.assertRaises(ValueError):case_runner.validate_plan({'steps':[{'action':'web_drag','by':'css','value':'.lp-map-area','dx':dx,'dy':dy},{'action':'web_assert','value':'保存地址'}]})
        case_runner.validate_plan({'steps':[{'action':'web_drag','by':'css','value':'.lp-map-area','dx':.2,'dy':.1},{'action':'web_assert','value':'保存地址'}]})

    def test_saved_plan_accepts_map_and_verified_save_options(self):
        from devicecheck.ai import codebuddy_bridge
        plan={'steps':[{'action':'web_drag','by':'css','value':'.lp-map-area','dx':.2,'dy':.1,'pick_end':True},
                       {'action':'web_save','by':'text','value':'保存地址','click_mode':'dom_checked','api':{'method':'PUT','path':'/api/merchant/mobile/store/terminal/address'}}]}
        self.assertEqual(codebuddy_bridge.checked_plan(plan)['steps'],plan['steps'])
        plan['steps'][0]['pick_end']='true'
        with self.assertRaises(ValueError):codebuddy_bridge.checked_plan(plan)

    def test_missing_store_assertion_waits_for_matching_search_result(self):
        e=self.explorer()
        e.excel_observation_mode=True
        e.stopped.return_value=False
        e.diagnostics_monitor=None
        web=hybrid_webview.WebView(e)
        web.collect_diagnostics=Mock()
        web.js=Mock(side_effect=[{'count':0},{'count':1,'label':'492KM'}])
        with patch('time.sleep') as sleep:
            result=web.perform({'action':'web_assert','by':'css','value':'.store-address-page__store-name','search_assertion':('492KM',0)})
        self.assertTrue(result['present'])
        sleep.assert_called_once()
        self.assertEqual(web.js.call_args.args[1][-1],'492KM')
        self.assertTrue(all(call.kwargs['read_only'] for call in web.js.call_args_list))

    def test_map_confirmation_waits_for_resolved_selection_before_click(self):
        e=self.explorer();e.stopped.return_value=False
        web=hybrid_webview.WebView(e);web.collect_diagnostics=Mock()
        web.js=Mock(side_effect=[{'ready':False},{'ready':True},
            {'count':1,'element':{automation.ELEMENT:'confirm'},'label':'确认使用该地址'}])
        with patch('time.sleep'):
            web.perform({'action':'web_tap','value':'确认使用该地址'})
        self.assertEqual(e.call.call_args.args[1],'/session/test/element/confirm/click')
        self.assertEqual(e.call.call_count,1)

    def test_async_target_discovery_waits_without_replaying_click(self):
        from unittest.mock import patch
        e=self.explorer();e.stopped.return_value=False
        web=hybrid_webview.WebView(e)
        web.js=Mock(side_effect=[{'count':0},{'count':1,'element':{automation.ELEMENT:'ready'},'label':'选择地址'}])
        with patch('time.sleep'):
            result=web.perform({'action':'web_tap','by':'css','value':'.async-target'})
        self.assertTrue(result['matched']);self.assertEqual(web.js.call_count,2)
        self.assertEqual(e.call.call_count,1)
        self.assertEqual(e.call.call_args.args[1],'/session/test/element/ready/click')

    def test_address_confirmation_is_optional_scoped_and_never_blind(self):
        e=self.explorer();web=hybrid_webview.WebView(e)
        step={'action':'web_address_confirm','value':'.van-dialog__confirm','messages':['距离无法核验']}
        web.js=Mock(return_value={'route':'#/storeAddressManage/edit','dialog':'','form':True})
        self.assertFalse(web.perform(step)['confirmed_once']);e.call.assert_not_called()
        web.js=Mock(return_value={'route':'#/storeAddressManage/edit','dialog':'确认删除？'})
        with self.assertRaises(AssertionError):web.perform(step)
        e.call.assert_not_called()
        web.js=Mock(side_effect=[{'route':'#/storeAddressManage/edit','dialog':'距离无法核验 取消 确认'}, {'count':1,'element':{automation.ELEMENT:'confirm'},'label':'确认'}])
        self.assertTrue(web.perform(step)['confirmed_once']);self.assertEqual(e.call.call_count,1)
        web.js=Mock(return_value={'route':'#/other','dialog':'距离无法核验'})
        with self.assertRaises(RuntimeError):web.perform(step)

    def test_required_distance_dialog_waits_then_clicks_scoped_button_once(self):
        from devicecheck.cases.excel_execution_policy import DISTANCE_DIALOG
        e=self.explorer();e.stopped.return_value=False
        web=hybrid_webview.WebView(e)
        step={'action':'web_address_confirm','value':'.van-dialog__confirm',
              'messages':[DISTANCE_DIALOG],'required':True}
        route='#/storeAddressManage/edit'
        web.js=Mock(side_effect=[{'route':route,'dialog':'','form':True},
                                 {'route':route,'dialog':DISTANCE_DIALOG,'confirm':{automation.ELEMENT:'scoped'}}])
        with patch('time.sleep'):
            self.assertTrue(web.perform(step)['confirmed_once'])
        e.call.assert_called_once_with('POST','/session/test/element/scoped/click',{})

    def test_distance_dialog_cancel_clicks_only_the_cancel_button(self):
        from devicecheck.cases.excel_execution_policy import DISTANCE_DIALOG
        e=self.explorer();e.stopped.return_value=False
        web=hybrid_webview.WebView(e)
        web.js=Mock(return_value={'route':'#/storeAddressManage/edit','dialog':DISTANCE_DIALOG,
                                  'confirm':{automation.ELEMENT:'cancel'}})
        result=web.perform({'action':'web_address_confirm','value':'.van-dialog__confirm',
                            'messages':[DISTANCE_DIALOG],'distance_choice':'cancel'})
        self.assertTrue(result['cancelled_once'])
        self.assertFalse(result['confirmed_once'])
        self.assertEqual(web.js.call_args.args[1],['cancel'])
        e.call.assert_called_once_with('POST','/session/test/element/cancel/click',{})

    def test_empty_h5_field_types_without_clearing(self):
        e=self.explorer()
        web=hybrid_webview.WebView(e)
        web.collect_diagnostics=Mock()
        web.js=Mock(return_value={'count':1,'label':'搜索','editable':True,'value':'',
                                  'element':{automation.ELEMENT:'search'}})
        web.perform({'action':'web_input','by':'css','value':'input','text':'浦东'})
        e.call.assert_called_once_with('POST','/session/test/element/search/value',{'text':'浦东'})

    def test_address_recovery_backs_inside_h5_and_verifies_list(self):
        e=self.explorer()
        web=hybrid_webview.WebView(e)
        web.js=Mock(side_effect=[{'route':'#/storeAddressManage/edit','dialog':''},
                                 {'route':'#/storeAddressManage','ready':True}])
        web.perform=Mock()
        self.assertTrue(web.return_to_address_list(lambda:False,lambda _:None))
        web.perform.assert_called_once_with({'action':'web_back'})
        e.call.assert_not_called()

    def test_address_recovery_closes_picker_then_editor_without_replaying_back(self):
        e=self.explorer()
        web=hybrid_webview.WebView(e)
        route='#/storeAddressManage/edit'
        picker={'route':route,'stage':'location-picker lp-map-screen','back':{automation.ELEMENT:'picker'}}
        editor={'route':route,'stage':'form','back':{automation.ELEMENT:'editor'}}
        web.js=Mock(side_effect=[picker,picker,editor,editor,
                                 {'route':'#/storeAddressManage','ready':False},
                                 {'route':'#/storeAddressManage','ready':True}])
        self.assertTrue(web.return_to_address_list(lambda:False,lambda _:None))
        self.assertEqual([call.args[1] for call in e.call.call_args_list],
                         ['/session/test/element/picker/click','/session/test/element/editor/click'])

    def test_address_recovery_does_not_act_on_unknown_popup(self):
        web=hybrid_webview.WebView(self.explorer())
        web.js=Mock(return_value={'route':'#/storeAddressManage/edit','dialog':'未知弹窗'})
        web.perform=Mock()
        self.assertFalse(web.return_to_address_list(lambda:False,lambda _:None))
        web.perform.assert_not_called()

    def test_address_recovery_clears_previous_store_search_once(self):
        web=hybrid_webview.WebView(self.explorer())
        state={'route':'#/storeAddressManage','ready':True,'keyword':'上一条用例门店'}
        web.js=Mock(side_effect=[state,state,{**state,'keyword':''}])
        web.perform=Mock()
        self.assertTrue(web.return_to_address_list(lambda:False,lambda _:None))
        web.perform.assert_called_once_with({'action':'web_input','by':'css','value':'input[type="search"]','text':''})

    def test_address_recovery_closes_photo_preview_once_before_reusing_list(self):
        e=self.explorer()
        web=hybrid_webview.WebView(e)
        state={'route':'#/storeAddressManage','ready':True}
        preview={**state,'previewClose':{automation.ELEMENT:'close'}}
        web.js=Mock(side_effect=[preview,preview,state])
        self.assertTrue(web.return_to_address_list(lambda:False,lambda _:None))
        e.call.assert_called_once_with('POST','/session/test/element/close/click',{})

    def test_storefront_guard_only_releases_preparation_controls(self):
        step={'action':'web_tap','by':'css','value':'button'}
        element={automation.ELEMENT:'photo'}
        for entry,picker,explicit,allowed in (
                (True,False,False,True),(False,True,True,True),
                (False,True,False,False),(False,False,True,False)):
            with self.subTest(entry=entry,picker=picker,explicit=explicit):
                e=self.explorer()
                web=hybrid_webview.WebView(e)
                web.collect_diagnostics=Mock()
                web.js=Mock(return_value={'count':1,'element':element,'label':'上传门头照',
                                          'storefront_entry':entry,'storefront_picker':picker})
                if allowed:
                    web.perform(step,allow_storefront_picker=explicit)
                    e.call.assert_called_once_with('POST','/session/test/element/photo/click',{})
                else:
                    with self.assertRaisesRegex(RuntimeError,'需专用提交'):
                        web.perform(step,allow_storefront_picker=explicit)
                    e.call.assert_not_called()

    def test_store_lookup_stops_after_confirmed_empty_response(self):
        from devicecheck.stores.address_case_execution import ADDRESS_API
        e=self.explorer();e.stopped.return_value=False
        e.diagnostics_monitor=Mock()
        e.diagnostics_monitor.result={'api_events':[{'method':'POST','url':ADDRESS_API,'failed':False,
            'params':{'body':{'storeName':'Tokyo Store'}},'response_body':{'data':{'list':[]}}}]}
        web=hybrid_webview.WebView(e);web.collect_diagnostics=Mock();web.js=Mock(return_value={'count':0})
        with patch('time.sleep') as sleep, self.assertRaisesRegex(hybrid_webview.DOMTargetMissing,'已返回空列表'):
            web.perform({'action':'web_tap','value':'//article','by':'xpath','store_lookup':('Tokyo Store',0)})
        sleep.assert_not_called()
        e.call.assert_not_called()

    def test_map_lookup_stops_after_two_terminal_samples(self):
        e=self.explorer();e.stopped.return_value=False;e.secrets=[]
        web=hybrid_webview.WebView(e);web.collect_diagnostics=Mock()
        web.js=Mock(side_effect=[{'count':0},True,{'count':0},True,{'count':1,'labels':['其他地点']}])
        with patch('time.sleep') as sleep, self.assertRaisesRegex(hybrid_webview.DOMTargetMissing,'其他地点'):
            web.perform({'action':'web_tap','value':'.lp-results button','by':'css','map_keyword':'苏州中心'})
        sleep.assert_called_once()
        e.call.assert_not_called()

    def explorer(self):
        e=Mock();e.base='/session/test';e.app_package='com.example.app';return e

    def test_context_is_scoped_to_exact_app(self):
        e=self.explorer();e.call.return_value=['NATIVE_APP','WEBVIEW_com.example.app.other']
        with self.assertRaises(RuntimeError):
            with hybrid_webview.WebView(e):pass
        self.assertEqual(e.call.call_count,1)

    def test_cached_context_reuses_discovery_until_expiry(self):
        e=self.explorer()
        e.call.return_value=['NATIVE_APP','WEBVIEW_com.example.app']
        with patch.object(hybrid_webview.time,'monotonic',return_value=100) as clock:
            with hybrid_webview.WebView(e,reuse_context=True):pass
            clock.return_value=120
            with hybrid_webview.WebView(e,reuse_context=True):pass
            clock.return_value=131
            with hybrid_webview.WebView(e,reuse_context=True):pass
        self.assertEqual([c.args[0] for c in e.call.call_args_list],
                         ['GET','POST','POST','POST','POST','GET','POST','POST'])

    def test_cached_context_failure_rediscovers_and_checks_uniqueness(self):
        e=self.explorer()
        e.stopped.return_value=False
        name='WEBVIEW_com.example.app'
        e.call.side_effect=[[name],None,None,RuntimeError('no such context'),None,
                            [name,name+':secondary']]
        with hybrid_webview.WebView(e,reuse_context=True):pass
        with self.assertRaisesRegex(RuntimeError,'未发现唯一'):
            with hybrid_webview.WebView(e,reuse_context=True):pass
        self.assertIsNone(e._webview_context_cache)
        self.assertEqual(e.call.call_args_list[-2].args,
                         ('POST',e.base+'/context',{'name':'NATIVE_APP'}))
        self.assertEqual(e.call.call_args.args,('GET',e.base+'/contexts'))

    def test_chromedriver_startup_crash_retries_context_only(self):
        e=self.explorer();e.stopped.return_value=False
        e.call.side_effect=[['WEBVIEW_com.example.app'],RuntimeError('ChromeDriver crashed during startup.'),
                            None,None,None]
        with patch('time.sleep'), hybrid_webview.WebView(e,discovery_wait=5):
            pass
        self.assertEqual([c.args[2]['name'] for c in e.call.call_args_list if c.args[0]=='POST'],
                         ['WEBVIEW_com.example.app','NATIVE_APP','WEBVIEW_com.example.app','NATIVE_APP'])

    def test_context_timeout_never_queues_native_recovery(self):
        e=self.explorer()
        e.call.side_effect=[['WEBVIEW_com.example.app'],hybrid_webview.WebViewContextTimeout('timeout')]
        with self.assertRaises(hybrid_webview.WebViewContextTimeout):
            with hybrid_webview.WebView(e,discovery_wait=5):pass
        self.assertEqual(e.call.call_count,2)

    def test_native_context_restored_after_assertion_failure(self):
        e=self.explorer();e.call.side_effect=[['NATIVE_APP','WEBVIEW_com.example.app'],None,{'count':0},None]
        with self.assertRaises(AssertionError):
            with hybrid_webview.WebView(e) as web:web.perform({'action':'web_assert','value':'Absent'})
        self.assertEqual(e.call.call_args.args,('POST','/session/test/context',{'name':'NATIVE_APP'}))

    def test_ambiguous_match_never_clicks(self):
        e=self.explorer();e.call.return_value={'count':2}
        with self.assertRaises(AssertionError):hybrid_webview.WebView(e).perform({'action':'web_tap','value':'More'})
        self.assertEqual(e.call.call_count,1)

    def test_secure_field_is_not_edited(self):
        e=self.explorer();e.call.return_value={'count':1,'secure':True}
        with self.assertRaises(RuntimeError):hybrid_webview.WebView(e).perform({'action':'web_input','value':'Password','text':'test'})
        self.assertEqual(e.call.call_count,1)

    def test_input_assertion_checks_actual_value_without_returning_it(self):
        e=self.explorer();e.call.return_value={'count':1,'element':{automation.ELEMENT:'x'},'value':'test','label':''}
        web=hybrid_webview.WebView(e)
        self.assertNotIn('value',web.perform({'action':'web_assert_input','value':'#search','by':'css','text':'test'}))
        with self.assertRaises(AssertionError):web.perform({'action':'web_assert_input','value':'#search','by':'css','text':'other'})

    def test_h5_plan_requires_results_and_separate_locator_types(self):
        with self.assertRaises(ValueError):case_runner.validate_plan({'steps':[{'action':'web_tap','value':'Open'}]})
        with self.assertRaises(ValueError):case_runner.validate_plan({'steps':[{'action':'web_assert','value':'Open','by':'id'}]})
        case_runner.validate_plan({'steps':[{'action':'web_assert','value':'h1','by':'css','text':'Title'}]})


class InventoryTests(unittest.TestCase):
    def test_failed_capture_always_releases_session_without_discovery_route(self):
        from devicecheck.runtime import runtime_inventory
        from pathlib import Path
        def call(method,path,data=None):
            if path=='/session':return {'sessionId':'capture'}
            if path.endswith('/source'):raise RuntimeError('device disconnected')
        request=Mock(side_effect=call)
        with unittest.mock.patch.object(hybrid_webview,'driver_path',return_value=None):
            with self.assertRaises(RuntimeError):runtime_inventory.collect(request,{'device':'emulator-5554','bundle':'com.example.app'},Path('.'))
        self.assertEqual(request.call_args.args,('DELETE','/session/capture'))
        self.assertFalse(any(c.args[1]=='/sessions' for c in request.call_args_list))

    def test_invalid_target_is_rejected_before_device_access(self):
        from devicecheck.runtime import runtime_inventory
        from pathlib import Path
        call=Mock()
        with self.assertRaises(ValueError):runtime_inventory.collect(call,{'device':'avd:../../other','bundle':'com.example.app'},Path('.'))
        call.assert_not_called()

class DriverTests(unittest.TestCase):
    def test_incompatible_driver_is_not_forced_on_other_devices(self):
        from pathlib import Path
        from types import SimpleNamespace
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'.runtime/chromedriver/chromedriver';p.parent.mkdir(parents=True);p.touch()
            with patch.object(hybrid_webview.subprocess,'run',side_effect=[SimpleNamespace(stdout='Current WebView package (name, version): (com.google.android.webview, 120.0.1)'),SimpleNamespace(stdout='ChromeDriver 149.0.7827.155')]):
                self.assertIsNone(hybrid_webview.driver_path(tmp,'emulator-5554'))
            with patch.object(hybrid_webview.subprocess,'run',side_effect=[SimpleNamespace(stdout='Current WebView package (name, version): (com.google.android.webview, 149.0.7827.5)'),SimpleNamespace(stdout='ChromeDriver 149.0.7827.155')]):
                self.assertEqual(hybrid_webview.driver_path(tmp,'emulator-5554'),str(p))

class WebSubmissionTests(unittest.TestCase):
    def test_save_requires_dedicated_api_flow(self):
        e=Mock();e.base='/session/test';e.call.return_value={'count':1,'element':{automation.ELEMENT:'x'},'label':'保存'}
        with self.assertRaises(RuntimeError):hybrid_webview.WebView(e).perform({'action':'web_tap','value':'#save','by':'css'})
        self.assertEqual(e.call.call_count,1)

if __name__=='__main__':unittest.main()

class ClosedWindowTests(unittest.TestCase):
    def test_read_only_discovery_rebinds_unique_live_window_once(self):
        e=Mock();e.base='/session/test'
        e.call.side_effect=[RuntimeError('no such window: target window already closed'),['live'],None,{'fields':[]}]
        self.assertEqual(hybrid_webview.WebView(e).js('return document.title',read_only=True),{'fields':[]})
        self.assertEqual(e.call.call_args_list[2].args,('POST','/session/test/window',{'handle':'live'}))
    def test_uncertain_mutation_is_never_replayed(self):
        e=Mock();e.base='/session/test';e.call.side_effect=RuntimeError('no such window')
        with self.assertRaises(RuntimeError):hybrid_webview.WebView(e).js('arguments[0].click()')
        self.assertEqual(e.call.call_count,1)

class LegacyDriverDownloadTests(unittest.TestCase):
    def test_97_uses_original_apple_silicon_archive(self):
        self.check_archive('97.0.4692','97.0.4692.71','chromedriver_mac64_m1.zip')

    def test_113_uses_legacy_official_driver_distribution(self):
        self.check_archive('113.0.5672','113.0.5672.63','chromedriver_mac_arm64.zip')

    def check_archive(self,build,version,archive_name):
        import tempfile,io,zipfile,urllib.request
        from pathlib import Path
        from unittest.mock import patch
        from types import SimpleNamespace
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:archive.writestr('chromedriver',b'official-driver-test')
        responses=[io.BytesIO(version.encode()),io.BytesIO(data.getvalue())]
        with tempfile.TemporaryDirectory() as tmp,patch.object(hybrid_webview,'driver_path',return_value=None),patch.object(hybrid_webview.subprocess,'run',side_effect=[SimpleNamespace(stdout=f'Current WebView package (name, version): (com.google.android.webview, {build}.136)'),SimpleNamespace(stdout=f'ChromeDriver {version} (revision)')]),patch('platform.machine',return_value='arm64'),patch.object(urllib.request,'urlopen',side_effect=responses) as fetch:
            result=hybrid_webview.ensure_driver(tmp,'emulator-5554',lambda _:None)
            self.assertTrue(Path(result).exists())
            self.assertEqual(fetch.call_args_list[0].args[0],'https://chromedriver.storage.googleapis.com/LATEST_RELEASE_'+build)
            self.assertEqual(fetch.call_args_list[1].args[0],f'https://chromedriver.storage.googleapis.com/{version}/{archive_name}')

class DebugOverlayTests(unittest.TestCase):
    def test_only_known_vconsole_launcher_is_hidden(self):
        import subprocess,json,shutil
        node=shutil.which('node')
        if not node:self.skipTest('Node required')
        script='const setup=new Function('+json.dumps(hybrid_webview.DEBUG_OVERLAY_SETUP+'\nreturn hiddenDebugSwitches;')+''');
function element(){return {style:{visibility:'',setProperty(k,v){this[k]=v}}}}
const launcher=element(),business=element();
global.document={getElementById:id=>id==='__vconsole'?{querySelectorAll:s=>s==='.vc-switch'?[launcher]:[]}:null};
const first=setup(),second=setup();
console.log(JSON.stringify({first,second,launcher:launcher.style.visibility,business:business.style.visibility}));'''
        self.assertEqual(json.loads(subprocess.check_output([node,'-e',script],text=True)),{'first':1,'second':0,'launcher':'hidden','business':''})

class PersistentContextTests(unittest.TestCase):
    def test_h5_context_is_reused_and_native_source_restores_it(self):
        from types import SimpleNamespace
        e=automation.Explorer(Mock(), 'reuse', 'Android', Mock(), Mock())
        e.app_package='com.example.app';e.prefer_webview=True
        e.call.side_effect=[['WEBVIEW_com.example.app'],None,None,'<hierarchy/>']
        with hybrid_webview.WebView(e):pass
        with hybrid_webview.WebView(e):pass
        self.assertEqual(e.call.call_count,2)
        self.assertEqual(e.source(),'<hierarchy/>')
        self.assertEqual(e.call.call_args_list[2].args,('POST','/session/reuse/context',{'name':'NATIVE_APP'}))
        self.assertIsNone(e._active_webview_context)
    def test_h5_error_restores_native_context(self):
        e=automation.Explorer(Mock(), 'reuse', 'Android', Mock(), Mock())
        e.app_package='com.example.app';e.prefer_webview=True
        e.call.side_effect=[['WEBVIEW_com.example.app'],None,None]
        with self.assertRaises(ValueError):
            with hybrid_webview.WebView(e):raise ValueError('test')
        self.assertIsNone(e._active_webview_context)

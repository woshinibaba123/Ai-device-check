"""Run both address-edit branches once on a connected Appium session.
Start on the address-management list; only --store is changed. Saves use UI + XHR proof.
Example: python3 scripts/run_address_regression.py --session ID --store 国内测试门店_ZLL
"""
import argparse,json,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app
from devicecheck.automation import automation
from devicecheck.webview import hybrid_webview

MAP_STATE="""const v=document.querySelector('.location-picker')?.__vue__;if(!v)return null;
return {selected:v.selected,nearbyCenter:v.nearbyCenter,resultKind:v.resultKind,mapStatus:v.mapStatus,results:(v.results||[]).slice(0,2)};"""


def run(session,store,output,resume_map=False):
    e=automation.Explorer(app.raw_request,session,'Android',lambda _:None,lambda *a:None)
    e.app_package='com.keenon.mobile';output=Path(output);output.mkdir(parents=True,exist_ok=True)
    evidence=json.loads((output/'results.json').read_text()) if resume_map else []
    def record(name,data):
        evidence.append({'step':name,'evidence':data})
        (output/'results.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2))
    with hybrid_webview.WebView(e) as w:
        def step(action,value,by='css',**kw):
            result=w.perform(dict(action=action,by=by,value=value,**kw));record(action+' '+value,result);return result
        def wait(predicate,timeout=20):
            end=time.monotonic()+timeout
            while time.monotonic()<end:
                result=w.js(predicate,read_only=True)
                if result:return result
                time.sleep(.4)
            raise AssertionError('页面结果等待超时；未重放操作')
        def enter():
            wait("return location.hash.split('?')[0]==='#/storeAddressManage'")
            step('web_input','input[type=search]',text=store)
            # Exact card ownership survives multiple search results.
            if "'" in store or '"' in store:raise ValueError('门店名称暂不支持引号')
            selector='//article[contains(@class,"store-address-page__card")][.//*[normalize-space(.)="'+store+'"]]//button[normalize-space(.)="修改地址"]'
            wait("return [...document.querySelectorAll('.store-address-page__store-name')].some(e=>e.innerText.trim()==="+json.dumps(store)+")")
            step('web_tap',selector,by='xpath')
            wait("return document.querySelector('.store-address-edit__address-choice')")
        def save(expected):
            # Observe this click only. A missing response is never retried.
            step('web_save','保存地址',by='text',api={'method':'PUT','path':'/api/merchant/mobile/store/terminal/address','codes':[610000,0]},click_mode='dom_checked')
            wait("return location.hash.split('?')[0]==='#/storeAddressManage'")
            card=wait("const c=[...document.querySelectorAll('article.store-address-page__card')].find(e=>e.querySelector('.store-address-page__store-name')?.innerText.trim()==="+json.dumps(store)+");return c?.innerText.includes("+json.dumps(expected)+")?c.innerText:null")
            record('保存后列表回读',{'store':store,'expected_address':expected,'matched':True})
        if resume_map:
            if evidence[-1]['step']!='web_tap 确认使用该地址':raise ValueError('无可恢复的已确认地图选点')
            selected=next(r['evidence'] for r in reversed(evidence) if r['step']=='地图选择地址及坐标')
            expected=selected.get('streetAddress') or selected['formattedAddress']
            wait('return document.querySelector(".store-address-edit__address-choice")?.innerText.includes('+json.dumps(expected)+')')
            step('web_input','#store-address-detail',text='自动化地图选点验证')
            save(expected)
            record('完整流程完成',{'manual':True,'map_drag':True,'saved_and_read_back':True})
            return evidence
        enter()
        baseline=w.js("return document.querySelector('.store-address-edit__address-choice').innerText.replace(/›/g,'').trim()",read_only=True)
        record('原地址',baseline)
        step('web_tap','.store-address-edit__address-choice')
        step('web_tap','手动输入地址',by='text')
        for placeholder,text in [('请输入省份／州／地区','上海市'),('请输入城市','上海市'),('请输入街道地址及门牌号','金海路1000号56号楼')]:
            selector='input[placeholder="'+placeholder+'"]'
            step('web_input',selector,text=text);step('web_assert_input',selector,text=text)
        step('web_tap','.lp-manual button[type=submit]')
        step('web_address_confirm','.van-dialog__confirm',messages=['暂时无法核验与发货地址的距离，是否仍要更新？', '修改后的门店地址与发货地址距离较远，请确认您是否要更新到这个地址。门店是否已搬迁，请谨慎操作。'])
        wait("return !document.querySelector('.lp-manual')?.getClientRects().length&&document.querySelector('.store-address-edit__address-choice')?.innerText.includes('金海路1000号56号楼')")
        step('web_input','#store-address-detail',text='自动化手动填写验证')
        step('web_assert_input','#store-address-detail',text='自动化手动填写验证')
        save('金海路1000号56号楼')
        enter();step('web_tap','.store-address-edit__address-choice')
        wait("return document.querySelector('.location-picker')?.__vue__?.mapStatus==='ready'")
        before=w.js(MAP_STATE,read_only=True);record('地图拖动前',before)
        step('web_drag','.lp-map-area',dx=.25,dy=.12,pick_end=True)
        after=wait('const s=(()=>{'+MAP_STATE+'})();return s?.selected?.source==="map"&&s.selected.resolution==="resolved"?s:null')
        selected=after['selected']
        if selected['position']==before['selected']['position']:raise AssertionError('地图选点坐标未变化')
        record('地图落点更新',after)
        record('地图选择地址及坐标',selected)
        step('web_tap','确认使用该地址',by='text')
        step('web_address_confirm','.van-dialog__confirm',messages=['暂时无法核验与发货地址的距离，是否仍要更新？', '修改后的门店地址与发货地址距离较远，请确认您是否要更新到这个地址。门店是否已搬迁，请谨慎操作。'])
        expected=selected.get('streetAddress') or selected['formattedAddress']
        wait('return document.querySelector(".store-address-edit__address-choice")?.innerText.includes('+json.dumps(expected)+')')
        step('web_input','#store-address-detail',text='自动化地图选点验证')
        save(expected)
        record('完整流程完成',{'manual':True,'map_drag':True,'saved_and_read_back':True})
    return evidence

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--session',required=True);parser.add_argument('--store',required=True)
    parser.add_argument('--resume-map',action='store_true');parser.add_argument('--output',default='output/address-flow-review/complete')
    args=parser.parse_args()
    try:
        run(args.session,args.store,args.output,args.resume_map);print('手动填写、地图拖动、保存和列表回读全部完成。')
    except Exception as error:
        print(type(error).__name__+': '+str(error),file=sys.stderr);raise

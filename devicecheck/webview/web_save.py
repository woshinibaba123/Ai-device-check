"""One-click H5 writes verified against that click's XHR/fetch response.
No request headers/bodies, full response bodies or credentials leave the WebView.
"""
from devicecheck.automation.save_outcomes import OutcomeUnconfirmed
import time
import uuid
from devicecheck.webview import http_probe

INSTALL=r'''
const [key,method,path,fields]=arguments;
const original={fetch:window.fetch,open:XMLHttpRequest.prototype.open,send:XMLHttpRequest.prototype.send};
const state={events:[],restore:null};window[key]=state;
const match=(m,u)=>{try{return String(m).toUpperCase()===method&&new URL(u,location.href).pathname===path}catch{return false}};
const primitive=v=>v===null||typeof v==='number'||typeof v==='boolean'||(typeof v==='string'&&v.length<=128&&!/@|\d{7}/.test(v));
const addressWrite=path==='/api/merchant/mobile/store/terminal/address'&&method==='PUT';
const addressFrom=request=>{if(!addressWrite)return null;try{
 const body=typeof request==='string'?JSON.parse(request):request;
 if(typeof body?.address!=='string'||!body.address.trim())return null;
 return [body.address,typeof body.addressDetail==='string'?body.addressDetail:''].join('').slice(0,512);
}catch{return null}};
const record=(status,body,savedAddress)=>{try{
 if(typeof body==='string'){if(body.length>1000000)return;body=JSON.parse(body)}
 const values={};for(const field of fields){let v=body;for(const part of field.split('.'))v=v&&typeof v==='object'&&Object.prototype.hasOwnProperty.call(v,part)?v[part]:undefined;values[field]=primitive(v)?v:'[missing or redacted]'}
 state.events.push({status,code:body&&Number.isInteger(body.code)?body.code:null,fields:values,
   ...(savedAddress===null?{}:{savedAddress})});
 if(state.events.length>10)state.events.shift();
}catch{state.events.push({status,code:null,fields:{}})}};
const requestMeta=new WeakMap();
const open=function(m,u,...rest){requestMeta.set(this,{match:match(m,u)});return original.open.call(this,m,u,...rest)};
const send=function(...args){if(requestMeta.get(this)?.match){const address=addressFrom(args[0]);this.addEventListener('load',()=>{try{record(this.status,this.responseType==='json'?this.response:this.responseText,address)}catch{record(this.status,null,null)}},{once:true});}return original.send.apply(this,args)};
const fetchWrapper=async function(input,init){const m=init?.method||input?.method||'GET';const u=input?.url||input;const response=await original.fetch.apply(this,arguments);if(match(m,u))response.clone().text().then(body=>record(response.status,body,addressFrom(init?.body))).catch(()=>record(response.status,null,null));return response};
XMLHttpRequest.prototype.open=open;XMLHttpRequest.prototype.send=send;if(original.fetch)window.fetch=fetchWrapper;
state.restore=()=>{if(XMLHttpRequest.prototype.open===open)XMLHttpRequest.prototype.open=original.open;if(XMLHttpRequest.prototype.send===send)XMLHttpRequest.prototype.send=original.send;if(window.fetch===fetchWrapper)window.fetch=original.fetch;delete window[key]};
return true;
'''


CHECKED_DOM_CLICK=r'''
const original=arguments[0];
const e=original?.closest?.('button,[role=button]')||original;
if(!e||!e.isConnected||e.disabled||e.getAttribute('aria-disabled')==='true')throw Error('提交控件不可用，未点击');
if(!e.getClientRects().length||getComputedStyle(e).visibility==='hidden'||getComputedStyle(e).display==='none')throw Error('提交控件不可见，未点击');
e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
const r=e.getBoundingClientRect();
const left=Math.max(0,r.left),right=Math.min(innerWidth,r.left+r.width);
const top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.top+r.height);
if(right<=left||bottom<=top)throw Error('提交控件在可见区域之外，未点击');
let clear=false;
for(const fx of [.5,.25,.75])for(const fy of [.5,.25,.75]){
 const hit=document.elementFromPoint(left+(right-left)*fx,top+(bottom-top)*fy);
 if(hit&&(hit===e||e.contains(hit)))clear=true;
}
if(!clear)throw Error('提交控件被其他元素遮挡，未点击');
e.click();return true;
'''


def perform(web,step,element_id,*,on_click=None):
    # Repeat validation at the mutation boundary even when called outside case_runner.
    from devicecheck.cases import case_runner
    api=step.get('api')
    if (isinstance(api,dict) and api.get('method')=='POST' and
            api.get('path')=='/external/base/store/v1/update' and
            step.get('by')=='css' and step.get('value')=='[data-testid="store-address-save-storefront-photo"]'):
        # Older storefront plans stored the service path without the gateway prefix.
        step={**step,'api':{**api,'path':'/api/external/base/store/v1/update'}}
    case_runner.validate_plan({'steps':[step]})
    api=step['api'];fields=http_probe.safe_fields(list(api.get('equals',{})))
    key='__devicecheck_save_'+uuid.uuid4().hex
    installed=web.js(INSTALL,[key,api['method'],api['path'],fields])
    if installed is not True:raise RuntimeError('H5 接口观察器未就绪，未点击保存')
    try:
        if web.e.stopped():raise RuntimeError('用户停止，未点击保存')
        # Exactly once: never retry an uncertain save click.
        mode=step.get('click_mode','webdriver')
        if mode=='dom_checked':
            from devicecheck.automation import automation
            if web.js(CHECKED_DOM_CLICK,[{automation.ELEMENT:element_id}]) is not True:
                raise RuntimeError('提交点击结果不确定；需核对记录，不能自动重提')
        else:
            web.e.call('POST',web.e.base+'/element/'+element_id+'/click',{})
        if on_click is not None:on_click()
        deadline=time.monotonic()+float(api.get('timeout',20))
        while time.monotonic()<deadline:
            if web.e.stopped():raise RuntimeError('保存已点击但测试停止；需核对记录，不能自动重提')
            events=web.js('return window[arguments[0]]?.events||[]',[key],read_only=True)
            if events:
                event=events[0]
                if not 200<=event.get('status',0)<300:raise AssertionError('H5 保存接口 HTTP 失败：'+str(event.get('status')))
                if event.get('code') not in api.get('codes',[610000,0]):raise AssertionError('H5 保存接口业务失败或缺少成功码：'+str(event.get('code')))
                for field,value in api.get('equals',{}).items():
                    if event.get('fields',{}).get(field)!=value:raise AssertionError('H5 保存响应字段与预期不一致：'+field)
                result={'action':'web_save','selector':step['value'],'api':{'method':api['method'],'path':api['path'],'http_status':event['status'],'code':event['code'],'fields':event.get('fields',{})},'clicked_once':True,'click_mode':mode}
                if isinstance(event.get('savedAddress'),str):
                    from devicecheck.automation import automation
                    result['saved_address']=automation.redact(event['savedAddress'],web.e.secrets)
                return result
            time.sleep(.25)
        raise OutcomeUnconfirmed('已点击保存，未观察到对应接口结果，请核对后台是否保存成功')
    finally:
        try:web.js('window[arguments[0]]?.restore();return true',[key])
        except Exception:pass

"""Explicit device-screen password resets; values stay in the local driver."""
import re


def explicit_password(goal):
    if '安卓屏APP重置密码' not in goal:return None
    if re.search(r'不执行重置|不得重置|不要重置|仅查看|只查看',goal):return None
    matches=re.findall(r'(?:重置(?:密码)?为|密码重置为|新密码(?:为|是|[:：]))\s*[「“\"\x27]?([^\s「」“”\"\x27，,。；;]{1,128})',goal)
    return matches[0] if len(set(matches))==1 else None


def submit(web, expected):
    """Submit once only when a unique reset form accepts the explicit value."""
    from devicecheck.webview import hybrid_webview, web_save
    form=web.js(hybrid_webview.DOM_TARGETS+r'''
if(!activeDialog||!text(activeDialog).includes('密码'))return null;
const fields=targets().filter(e=>['INPUT','TEXTAREA'].includes(e.tagName));
const buttons=targets().filter(e=>/^(确认|确定|保存|重置|重置密码)$/.test(text(e)));
const leaves=buttons.filter(e=>!buttons.some(c=>c!==e&&e.contains(c)));
if(fields.length<1||fields.length>2||leaves.length!==1)return null;
if(fields.some(e=>e.disabled||e.readOnly))return null;
for(const e of fields){
 const proto=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;
 Object.getOwnPropertyDescriptor(proto,'value').set.call(e,arguments[0]);
 e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));
}
if(fields.some(e=>e.value!==arguments[0]))return null;
return leaves[0];
''',[expected])
    if not form:return {'status':'blocked','reason':'未找到唯一密码重置表单，未提交；需核对页面实际能力'}
    if web.js(web_save.CHECKED_DOM_CLICK,[form]) is not True:
        return {'status':'unconfirmed','reason':'重置提交未确认，不重复提交'}
    return {'status':'submitted_unconfirmed','reason':'已按指定密码提交一次；需依据页面或接口核对结果，不重复提交'}

"""Read-only boundary checks for this app's protocol documents."""
import re
from devicecheck.devices import debug_overlay

SCROLL_JS="""(()=>{const s=document.scrollingElement;const modal=[...document.querySelectorAll('.van-popup,.van-dialog,[role=dialog]')].some(e=>{const r=e.getBoundingClientRect();return r.width>0&&r.height>0});return {path:location.pathname,top:s.scrollTop,height:s.scrollHeight,viewport:s.clientHeight,modal};})()"""


def confirmed_end(state,reason):
    if not isinstance(state,dict) or state.get('modal') or not re.search(r'正文|条目|详情页',reason):return False
    names={'thirdPartyInformation.html':r'第三方.*共享','personalInformation.html':r'个人信息.*收集',
           'privacySummary.html':r'隐私.*摘要','privacyAgreement.html':r'隐私政策|用户协议',
           'appPermission.html':r'应用权限.*说明|权限申请.*说明'}
    pattern=names.get(state.get('path','').split('/')[-1])
    if not pattern or not re.search(pattern,reason):return False
    top,height,viewport=[state.get(k) for k in ('top','height','viewport')]
    return (all(isinstance(v,(int,float)) for v in (top,height,viewport)) and viewport>100 and height>=viewport
            and -2<=height-viewport-top<=2)


def at_end(explorer,reason):
    return confirmed_end(debug_overlay.suppress(explorer,SCROLL_JS),reason)

"""Locate one newly selected attachment's close icon without changing the page."""
import math
from devicecheck.devices import debug_overlay
JS="""(()=>{if(location.hash.split('?')[0]!=='#/repairForm'||document.visibilityState!=='visible')return null;const seen=new Set(),roots=[];function walk(v){if(!v||seen.has(v))return;seen.add(v);if(v.form&&Array.isArray(v.robotList)&&Array.isArray(v.fileList))roots.push(v);(v.$children||[]).forEach(walk)}document.querySelectorAll('*').forEach(e=>walk(e.__vue__));if(roots.length!==1||roots[0].fileList.length!==1)return null;const f=roots[0].fileList[0].file;const selected=(window.__devicecheckDiagnosticsV1?.events||[]).filter(e=>e.kind==='file_selection').slice(-1)[0];if(!f||selected?.files?.length!==1||selected.files[0].type!==f.type||selected.files[0].size!==f.size)return null;const icons=[...document.querySelectorAll('#repair .van-uploader__preview .preview-cover .el-icon-close')].filter(e=>e.getClientRects().length);if(icons.length!==1)return null;const e=icons[0],r=e.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);if(!(hit===e||e.contains(hit)))return null;return {route:'#/repairForm',epoch_ms:selected.epoch_ms,width:innerWidth,height:innerHeight,rect:{x:r.x,y:r.y,width:r.width,height:r.height}}})()"""
def choose(state,image_size,started_epoch_ms):
    if not isinstance(state,dict) or state.get('route')!='#/repairForm':return None
    try:
        vw,vh=state['width'],state['height'];w,h=image_size;r=state['rect'];epoch=state['epoch_ms']
        if not all(type(x) in (int,float) and math.isfinite(x) for x in (vw,vh,w,h,epoch,*r.values())):return None
        if epoch<started_epoch_ms or min(vw,vh,w,h)<=0:return None
        if not(8<=r['width']<=60 and 8<=r['height']<=60):return None
        scale=w/vw;top=h-vh*scale
        if not 0<=top<h*.06:return None
        x=(r['x']+r['width']/2)*scale;y=top+(r['y']+r['height']/2)*scale
        if not(w*.05<x<w*.95 and h*.1<y<h*.88):return None
        return {'center':[x,y]}
    except (KeyError,TypeError,ValueError):return None

def locate(explorer,image_size,started_epoch_ms):
    return choose(debug_overlay.suppress(explorer,JS),image_size,started_epoch_ms)

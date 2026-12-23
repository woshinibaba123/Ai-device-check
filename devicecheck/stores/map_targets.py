"""Read-only map back geometry; navigation uses a physical screen tap."""
import math
from devicecheck.devices import debug_overlay

BACK_JS="""(()=>{if(!location.pathname.endsWith('/report.html')||location.hash.split('?')[0]!=='#/storeMap'||document.visibilityState!=='visible')return null;const a=[...document.querySelectorAll('.store-map .map-page .city-area .area-info>.van-icon-arrow-left')].filter(e=>e.getClientRects().length);if(a.length!==1)return null;const e=a[0],r=e.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);if(!(hit===e||e.contains(hit)))return null;return {route:location.pathname+location.hash.split('?')[0],width:innerWidth,height:innerHeight,rect:{x:r.x,y:r.y,width:r.width,height:r.height}}})()"""

def choose_back(state,image_size):
    if not isinstance(state,dict) or not state.get('route','').endswith('/report.html#/storeMap'):return None
    try:
        vw,vh=state['width'],state['height'];r=state['rect'];w,h=image_size
        values=(vw,vh,w,h,r['x'],r['y'],r['width'],r['height'])
        if not all(isinstance(x,(float,int)) and math.isfinite(x) for x in values):return None
        if min(vw,vh,w,h)<=0 or not(5<r['width']<100 and 5<r['height']<100):return None
        scale=w/vw;top=h-vh*scale
        if not 0<=top<h*.06:return None
        x=(r['x']+r['width']/2)*scale;y=top+(r['y']+r['height']/2)*scale
        if not(w*.05<x<w*.2 and h*.06<y<h*.2):return None
        return {'center':[x,y]}
    except (KeyError,TypeError,ValueError):return None

def locate_back(explorer,image_size):
    return choose_back(debug_overlay.suppress(explorer,BACK_JS),image_size)

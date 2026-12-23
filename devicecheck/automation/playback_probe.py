"""A short physical Play → Pause → Play check for the observed native video control."""
import json,math,time
from devicecheck.devices import debug_overlay

JS="""(()=>{if(location.pathname!=='/webos/sub-app/study/courseCenter/detail'||document.visibilityState!=='visible')return null;const a=[...document.querySelectorAll('.course-detail .video-wrapper>video')].filter(v=>v.getClientRects().length);if(a.length!==1)return null;const v=a[0],r=v.getBoundingClientRect(),p=POINT;const scale=p.w/innerWidth,top=p.h-innerHeight*scale,x=p.x/scale,y=(p.y-top)/scale;return {route:location.pathname,width:innerWidth,height:innerHeight,hit:document.elementFromPoint(x,y)===v,controls:v.controls,paused:v.paused,ended:v.ended,time:v.currentTime,duration:v.duration,rect:{x:r.x,y:r.y,width:r.width,height:r.height}}})()"""
def read(explorer,point,size):
    params=dict(x=point[0],y=point[1],w=size[0],h=size[1])
    raw=debug_overlay.suppress(explorer,JS.replace('POINT',json.dumps(params)))
    if not isinstance(raw,dict) or raw.get('route')!='/webos/sub-app/study/courseCenter/detail' or raw.get('hit') is not True or raw.get('controls') is not True:return None
    try:
        r=raw['rect'];w,h=size;vw,vh=raw['width'],raw['height']
        if not all(type(n) in (int,float) and math.isfinite(n) for n in (vw,vh,raw['time'],raw['duration'],*r.values())):return None
        if min(vw,vh,raw['duration'],r['width'],r['height'])<=0:return None
        scale=w/vw;top=h-vh*scale
        if not 0<=top<h*.06:return None
        cx=(r['x']+r['width']/2)*scale;cy=top+(r['y']+r['height']/2)*scale
        if abs(point[0]-cx)>r['width']*scale*.15 or abs(point[1]-cy)>r['height']*scale*.2:return None
        if type(raw.get('paused')) is not bool or type(raw.get('ended')) is not bool:return None
        return {k:raw[k] for k in ('route','paused','ended','time','duration')}
    except (KeyError,TypeError,ValueError):return None

def run(explorer,transport,point,size,reader=read,sleep=time.sleep,clock=time.monotonic,capture=None):
    initial=reader(explorer,point,size)
    if not initial or not initial['paused']:return None
    proof={'complete':False,'method':'physical_native_center_control','actions':[],'states':[dict(initial,phase='initial')]}
    def observe(phase):
        state=reader(explorer,point,size)
        if not state or abs(state['duration']-initial['duration'])>.05:return None
        proof['states'].append(dict(state,phase=phase));return state
    monitor=getattr(explorer,'diagnostics_monitor',None)
    if monitor is not None:monitor.before('POST','/visual/actions',{})
    def tap(label):
        if explorer.stopped():return False
        transport.foreground()
        explorer.log('播放器快速屏幕控件：%s (%d,%d)'%(label,round(point[0]),round(point[1])))
        # One grouped diagnostic boundary above; per-tap calibration/screenshot
        # would outlast the native control's visibility window.
        transport.run(['shell','input','tap',str(round(point[0])),str(round(point[1]))])
        proof['actions'].append(label);return True
    if explorer.stopped():return proof
    transport.foreground()
    start=clock()
    # No diagnostic round trip between these two native control taps: its
    # latency can exceed the auto-hide window. Verify the resulting paused
    # playhead instead; never invent an intermediate playing observation.
    # Send the adjacent native input events in one ADB invocation. A second
    # foreground dump/host round trip can outlast Android's controls overlay.
    # Coordinates are validated integers; no page text enters the shell.
    x,y=map(round,point)
    explorer.log('播放器快速屏幕控件：play → pause (%d,%d)'%(x,y))
    transport.run(['shell',f'input tap {x} {y} && sleep 0.4 && input tap {x} {y}'])
    proof['actions'].extend(['play','pause'])
    proof['play_to_pause_ms']=round((clock()-start)*1000,1)
    sleep(.15);paused=observe('after_pause');sleep(.45);stable=observe('pause_stable')
    if not paused or not stable or not all(s['paused'] and not s['ended'] for s in (paused,stable)) or abs(paused['time']-stable['time'])>.02:return proof
    if initial['ended']:
        if not 0<paused['time']<initial['duration']:return proof
    elif paused['time']<=initial['time']+.02:return proof
    if capture:capture()
    if not tap('resume_play'):return proof
    sleep(.3);resumed=observe('after_resume');sleep(.45);advance=observe('resume_advancing')
    proof['complete']=bool(resumed and advance and not resumed['paused'] and not advance['paused'] and not advance['ended'] and advance['time']>resumed['time']+.1)
    return proof

"""Optional macOS OCR for an already verified robot MAC, never guesses coordinates."""
import io,json,re,subprocess,tempfile
import unicodedata,difflib
from pathlib import Path
from PIL import Image

def mac_key(text):
    if not isinstance(text,str):return None
    text=text.strip().upper()
    if not re.fullmatch(r'(?:[0-9A-FO]{2}:){5}[0-9A-FO]{2}',text):return None
    return text.replace('O','0')

def locate_mac(png,target,runner=None):
    if mac_key(target) is None:return None
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return None
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        f.write(png);f.flush()
        try:
            result=subprocess.run([str(runner),f.name],capture_output=True,text=True,timeout=10,check=True)
            rows=json.loads(result.stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return None
    matches=[r for r in rows if isinstance(r,dict) and mac_key(r.get('text',''))==mac_key(target) and r.get('confidence',0)>=.9]
    if len(matches)!=1:return None
    r=matches[0]
    try:
        x,y,w,h=[float(r[k]) for k in ('x','y','width','height')]
        if not(0<=x<x+w<=1 and 0<=y<y+h<=1):return None
        with Image.open(io.BytesIO(png)) as im:width,height=im.size
        return {'center':[(x+w/2)*width,(y+h/2)*height]}
    except (KeyError,TypeError,ValueError):return None

GUIDE_OCR_RUNNER = Path(__file__).resolve().parents[2] / 'output/ocr-screen'


def locate_guide_skip(png):
    """Locate Skip only when Next is also visible on the onboarding overlay."""
    runner = GUIDE_OCR_RUNNER
    if not runner.is_file():
        return None
    with tempfile.NamedTemporaryFile(suffix='.png') as frame:
        frame.write(png)
        frame.flush()
        try:
            output = subprocess.run([str(runner), frame.name], capture_output=True,
                                    text=True, timeout=5, check=True)
            rows = json.loads(output.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
    if not isinstance(rows, list):
        return None
    labels = [row for row in rows if isinstance(row, dict)
              and isinstance(row.get('text'), str)
              and type(row.get('confidence')) in (int, float)
              and row['confidence'] >= .5]
    skip = [row for row in labels if row['confidence'] >= .8 and row['text'].strip().casefold() in {'跳过', 'skip', 'スキップ'}]
    if len(skip) != 1 or not any(row['text'].strip().casefold() in {'下一步', 'next', '次へ'} for row in labels):
        return None
    x, y, w, h = (skip[0].get(key) for key in ('x', 'y', 'width', 'height'))
    if any(type(value) not in (int, float) for value in (x, y, w, h)):
        return None
    if not (0 <= x < x+w <= 1 and 0 <= y < y+h <= 1):
        return None
    with Image.open(io.BytesIO(png)) as image:
        return [(x+w/2)*image.width, (y+h/2)*image.height]


def verified_store_header(png,store,runner=None):
    """Require full header identity and visible device-list anchors, not a fuzzy title."""
    from devicecheck.vision.visual_store import canonical
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not isinstance(png,bytes) or not runner.is_file() or not store:return False
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        f.write(png);f.flush()
        try:
            result=subprocess.run([str(runner),f.name],capture_output=True,text=True,timeout=10,check=True)
            rows=json.loads(result.stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return False
    title=[r for r in rows if isinstance(r,dict) and r.get('confidence',0)>=.5 and r.get('y',1)<.12 and canonical(r.get('text'))==canonical(store)]
    labels=[r.get('text','') for r in rows if isinstance(r,dict) and r.get('confidence',0)>=.8]
    return len(title)==1 and '设备' in labels and any('清洁面积' in t for t in labels)


def action_feedback(png,runner=None):
    """Read only explicit transient result messages; never infer success from a button."""
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return []
    pattern=re.compile(r'(?:复制|保存|提交|操作|创建|修改|设置|更新|重命名|上传|上报).{0,3}(?:成功|失败)|问题描述不能为空|上传文件为空|已复制|(?:机器人|设备).{0,2}离线|网络异常|请求失败|copied|successfully',re.I)
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        f.write(png);f.flush()
        try:
            result=subprocess.run([str(runner),f.name],capture_output=True,text=True,timeout=5,check=True)
            rows=json.loads(result.stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return []
    return [r['text'][:160] for r in rows if isinstance(r,dict) and isinstance(r.get('text'),str) and r.get('confidence',0)>=.75 and pattern.search(r['text'])][:5]


def locate_survey_robot_input(png,key,runner=None):
    """Locate an actual right-hand value in its uniquely labelled robot row."""
    names={'robot_total':'数量','robot_t':'T系列','robot_w':'W系列','robot_s':'S系列','robot_s100':'S100','robot_s300':'S300'}
    if key not in names:return None
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return None
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        f.write(png);f.flush()
        try:rows=json.loads(subprocess.run([str(runner),f.name],capture_output=True,text=True,timeout=5,check=True).stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return None
    rows=[r for r in rows if isinstance(r,dict) and r.get('confidence',0)>=.3]
    if not any(r.get('text')=='勘察编辑' and r.get('confidence',0)>=.9 for r in rows):return None
    if not all(any(r.get('text','').startswith(s) and r.get('confidence',0)>=.5 for r in rows) for s in ('T系列','W系列')):return None
    name=names[key]
    labels=[r for r in rows if (r.get('text')==name if key=='robot_total' else r.get('text','').startswith(name)) and r.get('x',1)<.5 and r.get('confidence',0)>=.5]
    if len(labels)!=1:return None
    label=labels[0];cy=label.get('y',-1)+label.get('height',0)/2
    values=[r for r in rows if r.get('x',0)>.65 and re.fullmatch(r'\d+|请输入',r.get('text','')) and abs(r.get('y',-1)+r.get('height',0)/2-cy)<.012]
    if len(values)!=1:return None
    r=values[0];x=r.get('x',-1)+r.get('width',0)/2;y=r.get('y',-1)+r.get('height',0)/2
    if not(.65<x<.95 and .15<y<.90):return None
    with Image.open(io.BytesIO(png)) as im:w,h=im.size
    return {'center':[x*w,y*h]}


def locate_bottom_tab(png,label,runner=None):
    """Require all four unique native footer labels before locating one."""
    tabs=('首页','门店','消息','我的')
    if label not in tabs:return None
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return None
    with Image.open(io.BytesIO(png)) as im:
        image_w,image_h=im.size;top=int(image_h*.90)
        footer=im.crop((0,top,image_w,image_h))
        footer=footer.resize((footer.width*2,footer.height*2))
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        footer.save(f,format='PNG');f.flush()
        try:
            result=subprocess.run([str(runner),f.name],capture_output=True,text=True,timeout=5,check=True)
            rows=json.loads(result.stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return None
    found={}
    for tab in tabs:
        matches=[r for r in rows if isinstance(r,dict) and r.get('text','').strip()==tab and r.get('confidence',0)>=.9]
        if len(matches)!=1:return None
        r=matches[0]
        try:x,y,w,h=[float(r[k]) for k in ('x','y','width','height')]
        except (KeyError,TypeError,ValueError):return None
        if not (0<=x<x+w<=1 and 0<=y<y+h<=1):return None
        # Labels can overlap the Android gesture inset. Target the associated
        # icon cell immediately above the OCR label, not that system inset.
        global_y=(top+y*(image_h-top))/image_h
        global_h=h*(image_h-top)/image_h
        icon_y=global_y-1.5*global_h
        if not (.94<=global_y<1 and .90<icon_y<.98):return None
        found[tab]=(x+w/2,icon_y)
    if sorted(tabs,key=lambda t:found[t][0])!=list(tabs):return None
    return {'center':[found[label][0]*image_w,found[label][1]*image_h]}


def locate_store_search(png,values=(),runner=None):
    """Locate header text only with the complete native footer and store filter."""
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return None
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        f.write(png);f.flush()
        try:
            rows=json.loads(subprocess.run([str(runner),f.name],capture_output=True,text=True,timeout=5,check=True).stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return None
    rows=[r for r in rows if isinstance(r,dict)]
    for text in ('首页','门店','消息','我的'):
        if sum(r.get('text','').strip()==text and r.get('confidence',0)>=.9 and .9<r.get('y',0)<1 for r in rows)!=1:return None
    if sum(r.get('text','').strip()=='全部' and r.get('confidence',0)>=.9 and .1<r.get('y',1)<.22 for r in rows)!=1:return None
    candidates={'请输入门店名称','请输入门店名','搜索门店'}|{v for v in values if isinstance(v,str) and v.strip()}
    canonical=lambda s:re.sub(r'^[QO〇○]\s*','',str(s).strip()).replace(' ','')
    matches=[r for r in rows if r.get('confidence',0)>=.5 and canonical(r.get('text','')) in {canonical(v) for v in candidates} and .04<r.get('y',1)<.14]
    if len(matches)!=1:return None
    try:
        x,y,w,h=[float(matches[0][k]) for k in ('x','y','width','height')]
        if not(0<=x<x+w<=1 and .04<y<y+h<.16):return None
        with Image.open(io.BytesIO(png)) as im:width,height=im.size
        return {'center':[(x+w/2)*width,(y+h/2)*height]}
    except (KeyError,TypeError,ValueError):return None


PROFILE_MENUS=json.loads((Path(__file__).resolve().parents[2]/'profile_menu_labels.json').read_text())
PROFILE_OCR_LANGUAGES={'zh':'zh-Hans','en':'en-US','ja':'ja-JP','ko':'ko-KR','fr':'fr-FR','es':'es-ES',
                       'de':'de-DE','vi':'vi-VT','it':'it-IT','zht':'zh-Hant','pt':'pt-BR'}

def _menu_text(text):
    text=''.join(c for c in unicodedata.normalize('NFKD',text) if not unicodedata.combining(c))
    return ''.join(c.casefold() for c in text if c.isalnum())

def profile_menu_label(label):
    target=_menu_text(label)
    candidates=[name for names in PROFILE_MENUS.values() for name in names[:4] if _menu_text(name) in target]
    return max(candidates,key=len) if candidates else None

def locate_profile_menu(png,label,runner=None):
    """Locate a native profile row only with every menu and logout anchor."""
    group=next(((code,names) for code,names in PROFILE_MENUS.items() if label in names[:4]),None)
    if group is None:return None
    code,names=group
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return None
    with Image.open(io.BytesIO(png)) as im:
        width,height=im.size;top=int(height*.2);bottom=int(height*.7)
        left=int(width*.18);right=int(width*.95)
        crop=im.crop((left,top,right,bottom)).resize(((right-left)*2,(bottom-top)*2))
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        crop.save(f,format='PNG');f.flush()
        try:rows=json.loads(subprocess.run([str(runner),f.name,PROFILE_OCR_LANGUAGES[code]+',en-US'],capture_output=True,text=True,timeout=5,check=True).stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return None
    anchors={}
    for text in names:
        # Icons can merge with neighbouring glyphs and lower confidence in an
        # unrelated row. The target and logout must still be high confidence.
        threshold=.9 if text==label else .3
        matches=[r for r in rows if isinstance(r,dict) and r.get('confidence',0)>=threshold
                 and ( _menu_text(r.get('text',''))==_menu_text(text) if text==label else
                       difflib.SequenceMatcher(None,_menu_text(r.get('text','')),_menu_text(text)).ratio()>=.9)]
        if len(matches)!=1:return None
        try:
            x,y,w,h=[float(matches[0][k]) for k in ('x','y','width','height')]
            if not(-.01<=x<x+w<=1.01 and 0<=y<y+h<=1):return None
            anchors[text]=(left+(x+w/2)*(right-left),top+(y+h/2)*(bottom-top))
        except (KeyError,TypeError,ValueError):return None
    if sorted(anchors,key=lambda name:anchors[name][1])!=list(names):return None
    return {'center':list(anchors[label])}


def locate_more_menu(png,label,runner=None):
    """Bind document navigation to the exact row, never a neighbouring policy."""
    names=('隐私政策摘要','隐私政策','用户协议','个人信息收集清单','第三方信息共享清单','应用权限申请与使用说明','权限系统管理')
    if label not in names:return None
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return None
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        f.write(png);f.flush()
        try:rows=json.loads(subprocess.run([str(runner),f.name],capture_output=True,text=True,timeout=5,check=True).stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return None
    if not any(r.get('text')=='更多' and r.get('confidence',0)>=.9 and r.get('y',1)<.1 for r in rows if isinstance(r,dict)):return None
    anchors={}
    for name in names:
        found=[r for r in rows if isinstance(r,dict) and r.get('text','').strip()==name and r.get('confidence',0)>=(.9 if name==label else .3)]
        if len(found)!=1:return None
        r=found[0]
        try:x,y,w,h=[float(r[k]) for k in ('x','y','width','height')]
        except (KeyError,TypeError,ValueError):return None
        if not(0<x<x+w<.85 and .1<y<y+h<.8):return None
        anchors[name]=(x+w/2,y+h/2)
    if sorted(anchors,key=lambda name:anchors[name][1])!=list(names):return None
    with Image.open(io.BytesIO(png)) as im:w,h=im.size
    x,y=anchors[label]
    return {'center':[x*w,y*h]}


def locate_store_arrow(png,name,runner=None):
    """Bind one visible chevron to an exact store title and its store-code row."""
    from devicecheck.vision.visual_store import canonical
    if not isinstance(name,str) or len(name.strip())<3:return None
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return None
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        f.write(png);f.flush()
        try:rows=json.loads(subprocess.run([str(runner),f.name],capture_output=True,text=True,timeout=5,check=True).stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return None
    rows=[r for r in rows if isinstance(r,dict)]
    for text in ('首页','门店','消息','我的'):
        if sum(r.get('text','').strip()==text and r.get('confidence',0)>=.9 and .9<r.get('y',0)<1 for r in rows)!=1:return None
    if not any(r.get('text','').strip()=='全部' and .1<r.get('y',1)<.22 for r in rows):return None
    titles=[r for r in rows if canonical(r.get('text'))==canonical(name) and r.get('confidence',0)>=.5 and .16<r.get('y',0)<.86]
    if len(titles)!=1:return None
    title=titles[0];ty=title['y']+title.get('height',0)/2
    if sum(bool(re.fullmatch(r'[CS]\d{6,}',r.get('text','').strip())) and ty<r.get('y',0)<ty+.07 for r in rows)!=1:return None
    with Image.open(io.BytesIO(png)) as source:
        im=source.convert('RGB');w,h=im.size;pixels=im.load()
        y1=max(int(h*.15),int(ty*h));y2=min(int(h*.92),int((ty+.09)*h))
        mask=set()
        for y in range(y1,y2):
            for x in range(int(w*.85),int(w*.94)):
                rgb=pixels[x,y]
                if max(rgb)-min(rgb)<8 and 170<=sum(rgb)/3<=225:mask.add((x,y))
    arrows=[]
    while mask:
        stack=[mask.pop()];component=[]
        while stack:
            x,y=stack.pop();component.append((x,y))
            for point in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if point in mask:mask.remove(point);stack.append(point)
        xs=[p[0] for p in component];ys=[p[1] for p in component]
        left,right,top,bottom=min(xs),max(xs),min(ys),max(ys);cw=right-left+1;ch=bottom-top+1
        if not(w*.008<cw<w*.045 and h*.008<ch<h*.035 and .12<len(component)/(cw*ch)<.7):continue
        tip=[y for x,y in component if x>=right-cw*.2]
        if abs(sum(tip)/len(tip)-(top+bottom)/2)>ch*.2:continue
        arrows.append([(left+right)/2,(top+bottom)/2])
    return {'center':arrows[0]} if len(arrows)==1 else None

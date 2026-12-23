"""Bind the native nearby shortcut caption to its visible blue icon."""
import io,json,subprocess,tempfile
from pathlib import Path
from PIL import Image
from devicecheck.vision.local_ocr import _menu_text,PROFILE_OCR_LANGUAGES

LABELS=json.loads((Path(__file__).resolve().parents[2]/'home_entry_labels.json').read_text())

def label_locale(label):
    return next((code for code,data in LABELS.items() if _menu_text(data['nearby']) in _menu_text(label)),None)

def choose(png,code,rows):
    if code not in LABELS or not isinstance(rows,list):return None
    # All four localized footer labels establish the native main shell.
    for index,name in enumerate(LABELS[code]['footer']):
        matches=[r for r in rows if r.get('confidence',0)>=.3 and r.get('y',0)>.92 and _menu_text(r.get('text',''))==_menu_text(name)]
        if len(matches)!=1:return None
        if abs(matches[0]['x']+matches[0]['width']/2-(index+.5)/4)>.1:return None
    with Image.open(io.BytesIO(png)) as original:
        width,height=original.size;scale=width/360
        im=original.convert('RGB').resize((360,round(height/scale)))
    w,h=im.size;pixels=im.load();mask=set()
    for y in range(int(h*.2),int(h*.6)):
        for x in range(w):
            r,g,b=pixels[x,y]
            if b>160 and g>100 and r<180 and b-r>50:mask.add((x,y))
    icons=[]
    while mask:
        stack=[mask.pop()];component=[]
        while stack:
            x,y=stack.pop();component.append((x,y))
            for p in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if p in mask:mask.remove(p);stack.append(p)
        xs=[p[0] for p in component];ys=[p[1] for p in component]
        left,right,top,bottom=min(xs),max(xs),min(ys),max(ys);cw=right-left+1;ch=bottom-top+1
        if .06*w<cw<.16*w and .06*w<ch<.16*w and .8<cw/ch<1.2:
            icons.append(((left+right)/2*scale,(top+bottom)/2*scale,bottom*scale))
    matches=[]
    for x,y,bottom in icons:
        if sum(abs(other[1]-y)<height*.02 for other in icons)<3:continue
        caption=[r for r in rows if r.get('confidence',0)>=.3 and abs((r.get('x',0)+r.get('width',0)/2)*width-x)<width*.11
                 and bottom<r.get('y',0)*height<bottom+height*.08]
        caption.sort(key=lambda r:(r.get('y',0),r.get('x',0)))
        if _menu_text(''.join(r.get('text','') for r in caption))==_menu_text(LABELS[code]['nearby']):matches.append([x,y])
    return {'center':matches[0]} if len(matches)==1 else None

def locate(png,label,runner=None):
    code=label_locale(label)
    if code is None:return None
    runner=Path(runner or Path(__file__).resolve().parents[2]/'output/ocr-screen')
    if not runner.is_file():return None
    with tempfile.NamedTemporaryFile(suffix='.png') as f:
        f.write(png);f.flush()
        try:rows=json.loads(subprocess.run([str(runner),f.name,PROFILE_OCR_LANGUAGES[code]+',en-US'],capture_output=True,text=True,timeout=5,check=True).stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return None
    return choose(png,code,rows)

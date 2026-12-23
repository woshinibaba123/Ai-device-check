"""Android system picker and camera handoff for storefront acceptance cases."""

import io
from itertools import product
import re
import secrets
import tempfile
import time
import uuid
from pathlib import Path

from PIL import Image, ImageDraw

from devicecheck.automation import automation
from devicecheck.runtime import cancellation
from devicecheck.webview import hybrid_webview
from devicecheck.automation import popup_handler
from devicecheck.devices.android_visual import AndroidVisual

CHOICES = {'album': 'store-address-select-storefront-file',
           'camera': 'store-address-take-storefront-photo'}
COLORS = ((228, 27, 156), (19, 218, 200), (240, 207, 32), (59, 38, 223))
PALETTE = tuple(color for color in product((28, 128, 228), repeat=3)
                if max(color)-min(color)>=100)


def fixture(colors=COLORS):
    image = Image.new('RGB', (480, 480))
    draw = ImageDraw.Draw(image)
    for index, color in enumerate(colors):
        x, y = index % 2 * 240, index // 2 * 240
        draw.rectangle((x, y, x + 239, y + 239), fill=color)
    return image


def fixture_center(frame, colors=COLORS):
    """Locate the four-color fixture in a picker thumbnail, if unique."""
    with Image.open(io.BytesIO(frame)) as image:
        scale = 4
        reduced = image.convert('RGB').resize((image.width // scale, image.height // scale))
    pixels = reduced.load()
    width, height = reduced.size

    def near(x, y, color):
        return all(abs(a - b) < 24 for a, b in zip(pixels[x, y], color))

    candidates = []
    for y in range(4, height - 4):
        for x in range(4, width - 4):
            if all(near(x + dx, y + dy, color) for (dx, dy), color in
                   zip(((-4, -4), (4, -4), (-4, 4), (4, 4)), colors)):
                candidates.append((x, y))
    if not candidates:
        return None
    xs, ys = zip(*candidates)
    if max(xs)-min(xs)>10 or max(ys)-min(ys)>10:
        return None
    return (min(xs)+max(xs)+1)*scale//2, (min(ys)+max(ys)+1)*scale//2


def active_result(transport):
    dump = transport.run(['shell', 'dumpsys', 'activity', 'activities'])
    resumed = re.search(r'(?:topResumedActivity=|mResumedActivity:\s*)ActivityRecord\{(\S+)\s+u\d+\s+([^\s}]+)', dump)
    if not resumed:
        return '', False
    token, component = resumed.groups()
    app = re.escape(transport.explorer.app_package)
    for block in re.split(r'(?=\s+\* Hist\s+#)', dump):
        if (re.search(r'ActivityRecord\{'+re.escape(token)+r'\s', block)
                and re.search(r'launchedFromPackage='+app+r'(?=\s|$)', block)
                and re.search(r'resultTo=ActivityRecord\{[^\n]*\b'+app+'/', block)):
            return component, True
    return component, False


def media_window(component, kind):
    package=component.split('/',1)[0]
    if kind=='album':
        return package in ('com.android.providers.media.module','com.google.android.providers.media.module') and (
            component.endswith('.PhotoPickerActivity') or component.endswith('.PhotoPickerGetContentActivity'))
    return package=='com.android.camera'


def dismiss_media_window(transport, kind):
    component, owned=active_result(transport)
    if owned and media_window(component,kind):
        transport.run(['shell','input','keyevent','4'])
        transport.control.sleep(.4)
        transport.explorer.log('已退出本次门头照操作打开的系统窗口，继续恢复 App 页面')


def capture_media(explorer, kind, cleanup):
    if explorer.platform != 'Android' or not getattr(explorer, 'device_id', ''):
        raise ValueError('门头照系统选图和拍摄当前需要 Android 真机')
    transport = AndroidVisual(explorer)
    # A stopped test still needs to dismiss its own chooser and remove its fixture.
    cleanup_transport=AndroidVisual(explorer)
    cleanup_transport.control=cancellation.Control()
    remote = None
    stage = 'open'
    launched=False
    completed=False
    colors=secrets.SystemRandom().sample(PALETTE,4)
    try:
        with hybrid_webview.WebView(explorer) as web:
            picker_deadline=time.monotonic()+5
            while not explorer.stopped() and time.monotonic()<picker_deadline:
                ready=web.js("""const button=document.querySelector(
  '.store-address-page__photo-preview [data-testid="'+arguments[0]+'"]');
return !!(button && !button.disabled && button.getClientRects().length);""",[CHOICES[kind]],read_only=True)
                if ready is True:break
                transport.control.sleep(.25)
            else:
                from devicecheck.cases.case_runner import CaseBlocked
                if explorer.stopped():raise CaseBlocked('用户停止')
                raise CaseBlocked('门头照上传弹窗未就绪，未打开系统'+('相册' if kind=='album' else '相机'))
            previous_preview=web.js("""return document.querySelector(
  '.store-address-page__photo-preview img[src^="blob:"]')?.src || '';""",read_only=True)
            if kind == 'album':
                remote = '/sdcard/DCIM/DeviceCheckTests/storefront-'+uuid.uuid4().hex+'.jpg'
                transport.run(['shell', 'mkdir', '-p', '/sdcard/DCIM/DeviceCheckTests'])
                with tempfile.TemporaryDirectory() as folder:
                    local = Path(folder)/'storefront.jpg'
                    fixture(colors).save(local, quality=95)
                    transport.run(['push', str(local), remote])
                transport.run(['shell','am','broadcast','-a','android.intent.action.MEDIA_SCANNER_SCAN_FILE','-d','file://'+remote])
            launched=True
            web.perform({'action':'web_tap','by':'css','value':'[data-testid="'+CHOICES[kind]+'"]'},
                        allow_storefront_picker=True)

        deadline = time.monotonic()+30
        while time.monotonic()<deadline and not explorer.stopped():
            component, owned = active_result(transport)
            package = component.split('/',1)[0]
            if kind=='album' and owned and media_window(component,kind) and stage=='open':
                center = fixture_center(transport.screenshot(),colors)
                if center:
                    transport.tap(*center)
                    stage='return'
            elif kind=='camera' and package in popup_handler.PERMISSION_PACKAGES and stage=='open':
                nodes=automation.parse_ui(explorer.source())
                if any(n['package']==package and re.search(r'摄像头|camera|カメラ',n['label'],re.I) for n in nodes):
                    one_time=next((n for n in nodes if n['package']==package
                                   and n['id'].endswith('/permission_allow_one_time_button')),None)
                    if one_time:
                        explorer.tap(one_time)
                        stage='permission'
            elif kind=='camera' and owned and package=='com.android.camera':
                nodes=automation.parse_ui(explorer.source())
                control='done_button' if stage=='shutter' else 'shutter_button'
                if stage!='return':
                    targets=[n for n in nodes if n['package']==package and n['id']==package+':id/'+control]
                    if len(targets)==1:
                        box=re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]',targets[0]['bounds'])
                        if box:
                            x1,y1,x2,y2=map(int,box.groups())
                            transport.tap((x1+x2)//2,(y1+y2)//2)
                            stage='return' if control=='done_button' else 'shutter'
            elif stage=='return' and package==explorer.app_package:
                with hybrid_webview.WebView(explorer) as web:
                    ready=web.js("""const img=document.querySelector('.store-address-page__photo-preview img[src^="blob:"]');
const save=document.querySelector('[data-testid="store-address-save-storefront-photo"]');
return !!(img && img.src!==arguments[0] && img.complete && img.naturalWidth && save && !save.disabled);""",
                                 [previous_preview],read_only=True)
                    if ready:
                        completed=True
                        return {'source':kind,'preview_loaded':True}
            transport.control.sleep(.4)
        raise RuntimeError('门头照媒体操作未完成：'+{'open':'未定位到可选测试图片或拍摄控件','permission':'相机未就绪',
                             'shutter':'未找到使用照片按钮','return':'照片未回显到门头照预览'}[stage])
    finally:
        if launched and not completed:
            try:
                dismiss_media_window(cleanup_transport,kind)
            except ValueError:
                explorer.log('未能关闭本次门头照操作的系统窗口')
        if remote:
            def remove_fixture():
                try:
                    cleanup_transport.run(['shell','rm','-f',remote])
                    cleanup_transport.run(['shell','am','broadcast','-a','android.intent.action.MEDIA_SCANNER_SCAN_FILE','-d','file://'+remote])
                except (ValueError, cancellation.Cancelled):
                    explorer.log('门头照临时测试图片未能清理')
            cleanup.callback(remove_fixture)

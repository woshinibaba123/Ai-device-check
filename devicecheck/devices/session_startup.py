"""Conservative, process-local Android initialization cache."""
import re
import threading
import time

_ready = set()
_lock = threading.Lock()


def create(caps, request, command, adb, log):
    key = None
    if caps.get('platformName') == 'Android':
        device = caps['appium:udid']
        # A boot identifier invalidates the cache after reconnecting a rebooted device.
        try:
            boot = command([adb, '-s', device, 'shell', 'cat', '/proc/sys/kernel/random/boot_id'])
            token = boot.get('output', '').strip()
            if boot.get('ok') and token:
                key = (device, token)
        except Exception:
            pass  # Failure to inspect the device always selects full initialization.
    with _lock:
        warm = key is not None and key in _ready
    options = dict(caps)
    if warm and options.get('appium:skipDeviceInitialization') is not False:
        options['appium:skipDeviceInitialization'] = True
        log('设备本次开机已完成初始化，跳过重复初始化（保留驱动版本检查）。')
    started = time.monotonic()
    try:
        result = request('POST', '/session', {'capabilities': {'alwaysMatch': options, 'firstMatch': [{}]}})
        if not isinstance(result, dict) or not result.get('sessionId'):
            raise RuntimeError('Appium 未返回有效测试会话。')
    except BaseException:
        with _lock:
            _ready.discard(key)
        log(f'创建测试会话未完成，已耗时 {time.monotonic()-started:.1f} 秒；下次执行完整初始化。')
        # Never retry a timed-out POST: the server may still be creating its session.
        raise
    with _lock:
        if key is not None:
            _ready.add(key)
    log(f'测试会话已就绪，耗时 {time.monotonic()-started:.1f} 秒。')
    return result


_PICKER = r'com\.(?:google\.)?android\.documentsui/(?:com\.android\.documentsui)?\.picker\.PickActivity'


def orphan_picker(dump, package):
    """Only a foreground OPEN picker left as root after its caller exited."""
    if not package:
        return None
    resumed = re.search(r'(?:topResumedActivity=|mResumedActivity:)\s*ActivityRecord\{(\w+\s+u\d+\s+'
                        + _PICKER + r'\s+t\d+)\}', dump)
    if not resumed:
        return None
    record = resumed[1]
    for block in re.split(r'(?m)^\s*\* Hist\s+#', dump)[1:]:
        if not block.startswith('0: ActivityRecord{' + record + '}'):
            continue
        if (re.search(r'\brootOfTask=true\b', block)
                and re.search(r'\blaunchedFromPackage=' + re.escape(package) + r'\s', block)
                and re.search(r'Intent \{[^\n]*act=android\.intent\.action\.(?:OPEN_DOCUMENT|GET_CONTENT)\b', block)
                and re.search(r'resultTo=ActivityRecord\{\w+ u\d+ ' + re.escape(package) + r'/\S+ t-1\b', block)):
            return record
    return None


def dismiss_orphan_picker(package, shell, log):
    def snapshot():
        value = shell(['dumpsys','activity','activities'])
        return orphan_picker(value.get('output',''), package) if value.get('ok') else None
    record = snapshot()
    if not record:
        return False
    # Back may navigate up one directory. Re-check ownership and focus
    # before every key event. Never send Back to the underlying activity.
    for _ in range(3):
        if snapshot() != record:
            return False
        focus = shell(['dumpsys','window'])
        expected = re.escape(' '.join(record.split()[1:3]))
        if not focus.get('ok') or not re.search(r'mCurrentFocus=Window\{\w+ ' + expected + r'\}',focus['output']):
            return False
        log('检测到被测 App 遗留的文件选择器，原页面已退出，取消选择后启动应用。')
        if not shell(['input','keyevent','KEYCODE_BACK']).get('ok'):
            raise RuntimeError('无法退出遗留的系统文件选择器，请取消选择后重试。')
        time.sleep(.5)
        if snapshot() != record:
            return True
    raise RuntimeError('系统文件选择器仍在前台，请手动取消选择后重试。')


def launch_after_picker(package, shell):
    if not re.fullmatch(r'[A-Za-z][\w.]*', package):
        raise RuntimeError('无法确认被测应用包名。')
    resolved = shell(['cmd','package','resolve-activity','--brief',package])
    component = next((line.strip() for line in resolved.get('output','').splitlines()
                      if re.fullmatch(re.escape(package)+r'/[a-zA-Z0-9_.]+',line.strip())),None)
    if not resolved.get('ok') or not component:
        raise RuntimeError('已退出文件选择器，但无法确认被测应用的启动入口。')
    result = shell(['am','start','-W','-n',component])
    if not result.get('ok') or 'Error:' in result.get('output',''):
        raise RuntimeError('已退出文件选择器，但未能启动被测应用。')
    for _ in range(8):
        focus = shell(['dumpsys','window'])
        if focus.get('ok') and re.search(r'mCurrentFocus=Window\{\w+ u\d+ '+re.escape(package)+r'/',focus['output']):
            return
        time.sleep(.25)
    raise RuntimeError('已退出文件选择器，但被测应用未回到前台。')

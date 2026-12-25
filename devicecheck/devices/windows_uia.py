"""Android session recovery and Windows-specific startup checks."""
import json
import re
import time

SERVERS = ('io.appium.uiautomator2.server', 'io.appium.uiautomator2.server.test')


def enabled(host, platform):
    return host == 'win32' and platform == 'Android'


def log_environment(root, log):
    for name, path, expected in (
        ('Appium', '.runtime/node_modules/appium/package.json', '3.8.0'),
        ('UiAutomator2', '.appium/node_modules/appium-uiautomator2-driver/package.json', '8.7.0'),
    ):
        try:
            version = json.loads((root / path).read_text(encoding='utf-8'))['version']
        except (OSError, ValueError, TypeError, KeyError):
            version = '未知'
        hint = '' if version == expected else f'，配置版本为 {expected}，请检查本机环境'
        log(f'Windows 本地 {name} 版本：{version}{hint}')


def create_session(create, caps, shell, log):
    """Retry only a definitive APK signature rejection, never an ambiguous POST."""
    try:
        return create(caps)
    except RuntimeError as error:
        match = re.search(r'INSTALL_FAILED_UPDATE_INCOMPATIBLE:\s*Package ([\w.]+) signatures do not match', str(error))
        if not match or match[1] not in (*SERVERS, 'io.appium.settings'):
            raise
        package = match[1]
        log(f'Windows：检测到 {package} 签名冲突，移除冲突的 Appium 辅助包后重新初始化。')
        if not shell(['uninstall', package]).get('ok'):
            raise
    return create(caps)


def check_location(adb, log):
    result = adb(['shell', 'appops', 'get', 'io.appium.settings', 'android:mock_location'])
    if not result.get('ok'):
        log('无法查询模拟定位权限，普通 UI 测试继续。')
        return 'unknown'
    if re.search(r'mock_location:\s*allow\b', result.get('output', ''), re.I):
        return 'allowed'
    log('未检测到 Appium 模拟定位授权。普通 UI 测试可继续，仅模拟定位用例需要配置。')
    return 'not_confirmed'


class NativeSession:
    def __init__(self, sid, caps, request, create, adb, bind, stopped, fail, log, *, guard=None, freeze_only=False):
        self.guard = guard
        self.freeze_only = freeze_only
        self.sid = sid
        self.caps = caps
        self.request = request
        self.create = create
        self.adb = adb
        self.bind = bind
        self.stopped = stopped
        self.fail = fail
        self.log = log
        self.timeouts = self.attempts = 0
        self.healthy_reads = 0
        self.metrics = dict(source_ms=0, failed_read_ms=0, read_failures=0,
                            recovery_ms=0, rebuilds=0, recovered=0)
        self.native = True
        self.failure = None
        self.recovering = False

    def send(self, method, path, data):
        if self.guard and not self.recovering:
            return self.guard.run(lambda: self.request(method, path, data))
        return self.request(method, path, data)

    def __call__(self, method, path, data=None):
        if self.failure:
            raise RuntimeError(self.failure)
        base = '/session/' + self.sid
        if method != 'GET' or path != base + '/source' or not self.native or self.recovering:
            result = self.send(method, path, data)
            if method == 'POST' and path == base + '/context':
                self.native = (data or {}).get('name') == 'NATIVE_APP'
            return result
        started = time.monotonic()
        try:
            result = self.send(method, path, data)
        except (RuntimeError, TimeoutError) as error:
            self.healthy_reads = 0
            self.metrics['failed_read_ms'] += round((time.monotonic() - started) * 1000)
            self.metrics['read_failures'] += 1
            if self.stopped():
                raise
            if self.guard and self.guard.pending:
                self.guard.pending = False
                return self.recover('确认冻结且唤醒未成功')
            if self.freeze_only:
                raise
            message = str(error).lower()
            dead = any(s in message for s in ('instrumentation process is not running',
                       'socket hang up', 'invalid session id', 'session is either terminated'))
            if not dead:
                if not isinstance(error, TimeoutError) and not any(s in message for s in
                        ('timeout of', 'timed out', '请求超时')):
                    self.timeouts = 0
                    raise
                self.timeouts += 1
                if self.timeouts < 2:
                    raise
            return self.recover('驱动连接中断' if dead else '连续两次读取控件树超时')
        if self.guard:
            self.guard.pending = False
        self.metrics['source_ms'] += round((time.monotonic() - started) * 1000)
        self.timeouts = 0
        if self.attempts and isinstance(result, str) and result.lstrip().startswith('<'):
            self.healthy_reads += 1
            if self.healthy_reads >= 5:
                self.attempts = 0
                self.log('Android：连续五次读取正常，已重置连续重建计数。')
        return result

    def recover(self, reason):
        self.recovering = True
        started = time.monotonic()
        phase = '连续重建上限'
        try:
            if self.attempts >= 2:
                raise RuntimeError('两次重建后仍反复卡死，请检查设备。')
            self.attempts += 1
            self.metrics["rebuilds"] += 1
            self.log(f'Android：{reason}，重建 UiAutomator2 会话（{self.attempts}/2），保留当前页面。')
            phase = '检查设备连接'
            state = self.adb(['get-state'])
            if not state.get('ok') or state.get('output', '').strip() != 'device':
                raise RuntimeError('请检查 USB 连接和调试授权。')
            # Keep only driver process states, never a device-wide process list.
            probe = self.adb(['shell', 'ps', '-A', '-o', 'STAT,NAME'])
            if probe.get('ok'):
                states = [fields[0] for line in probe.get('output', '').splitlines()
                          if len(fields := line.split()) == 2 and fields[1] in SERVERS]
                self.log('重建前 UiAutomator2 进程状态：' + (', '.join(states) or '未发现驱动进程'))
            # A wedged instrumentation process also blocks DELETE. Stop only
            # this device's UIA packages, then await Appium's port cleanup.
            phase = '清理设备端驱动'
            for package in SERVERS:
                if not self.adb(['shell', 'am', 'force-stop', package]).get('ok'):
                    raise RuntimeError('无法停止 ' + package)
            phase = '释放旧会话'
            try:
                self.request('DELETE', '/session/' + self.sid)
            except RuntimeError as error:
                # A client timeout leaves deletion in flight. Do not race it.
                if 'Appium 请求超时' in str(error):
                    raise
                if not any(token in str(error).lower() for token in
                           ('invalid session id', 'session is either terminated', 'no such driver')):
                    raise
                self.log('旧会话已失效，继续重建。')
            options = dict(self.caps)
            options.pop('appium:app', None)
            options.update({'appium:autoLaunch': False, 'appium:noReset': True,
                            'appium:fullReset': False, 'appium:enforceAppInstall': False,
                            'appium:skipDeviceInitialization': False})
            phase = '创建新会话'
            self.sid = self.create(options)['sessionId']
            phase = '恢复设置'
            self.bind(self.sid)
            phase = '验证控件树'
            source = self.request('GET', '/session/' + self.sid + '/source')
            if not isinstance(source, str) or not source.lstrip().startswith('<'):
                raise RuntimeError('无效控件树')
            self.timeouts = 0
            self.metrics['recovered'] += 1
            self.log(f'Android：UiAutomator2 已恢复，控件树读取成功，重建耗时 {time.monotonic()-started:.2f} 秒。')
            return source
        except Exception as error:
            if self.stopped():
                raise
            # Keep transport timeout tokens out of the outer source retry loop.
            detail = {
                '检查设备连接': '请检查 USB 连接和调试授权。',
                '连续重建上限': '连续两次重建后仍反复卡死。',
                '释放旧会话': '未确认旧会话已释放，为避免冲突已取消重建。',
            }.get(phase, '')
            self.failure = f'Android：UiAutomator2 恢复失败（{phase}），停止本轮。{detail}'
            self.log(f'驱动诊断：{phase}失败，{type(error).__name__}，{str(error)[:250]}')
            self.fail(self.failure)
            raise RuntimeError(self.failure) from error
        finally:
            self.metrics['recovery_ms'] += round((time.monotonic() - started) * 1000)
            self.recovering = False

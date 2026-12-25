"""Job-scoped recovery for Windows Appium connections to Android."""
import json
import re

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


class NativeSession:
    def __init__(self, sid, caps, request, create, adb, bind, stopped, fail, log):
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
        self.native = True
        self.failed = False
        self.recovering = False

    def __call__(self, method, path, data=None):
        if self.failed:
            raise RuntimeError('UiAutomator2 自动恢复失败，已停止本轮。')
        base = '/session/' + self.sid
        if method != 'GET' or path != base + '/source' or not self.native or self.recovering:
            result = self.request(method, path, data)
            if method == 'POST' and path == base + '/context':
                self.native = (data or {}).get('name') == 'NATIVE_APP'
            return result
        try:
            result = self.request(method, path, data)
        except (RuntimeError, TimeoutError) as error:
            if self.stopped():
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
        self.timeouts = 0
        return result

    def recover(self, reason):
        self.recovering = True
        phase = '已达到本轮两次重建上限'
        try:
            if self.attempts >= 2:
                raise RuntimeError(phase)
            self.attempts += 1
            self.log(f'Windows：{reason}，重建 UiAutomator2 会话（{self.attempts}/2），保留当前页面。')
            phase = '检查设备连接'
            state = self.adb(['get-state'])
            if not state.get('ok') or state.get('output', '').strip() != 'device':
                raise RuntimeError('请检查 USB 连接和调试授权。')
            phase = '释放旧会话'
            try:
                self.request('DELETE', '/session/' + self.sid)
            except RuntimeError as error:
                # A client timeout leaves deletion in flight. Do not race it.
                if 'Appium 请求超时' in str(error):
                    raise
                self.log('旧会话清理返回错误，继续清理设备端驱动。')
            phase = '清理设备端驱动'
            for package in SERVERS:
                if not self.adb(['shell', 'am', 'force-stop', package]).get('ok'):
                    raise RuntimeError(phase)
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
            self.log('Windows：UiAutomator2 已恢复，控件树读取成功。')
            return source
        except Exception as error:
            if self.stopped():
                raise
            self.failed = True
            message = f'Windows：UiAutomator2 恢复失败（{phase}），停止本轮。{error}'
            self.fail(message)
            raise RuntimeError(message) from error
        finally:
            self.recovering = False

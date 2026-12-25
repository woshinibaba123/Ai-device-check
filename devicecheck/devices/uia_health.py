"""Bounded, read-only device probe independent of the Appium proxy."""
import subprocess
import time
from threading import Event, Thread


def blocked(adb,device):
    for sample in range(2):
        try:
            result=subprocess.run([adb,'-s',device,'shell','ps','-A','-o','STAT,NAME'],capture_output=True,text=True,timeout=2)
        except (OSError,subprocess.TimeoutExpired):return False
        if result.returncode:return False
        rows=[line.split() for line in result.stdout.splitlines()]
        if not any(len(row)==2 and row[0].startswith('D') and row[1]=='io.appium.uiautomator2.server' for row in rows):return False
        if sample==0:time.sleep(.1)
    return True


class FreezeGuard:
    """Probe a slow command out of band. Never replay or cancel the command."""
    delay = 1.5
    sample_interval = .6

    def __init__(self, adb, device, log, stopped):
        self.adb = adb
        self.device = device
        self.log = log
        self.stopped = stopped
        self.stats = dict(freezes=0, thawed=0, wake_failed=0, wake_ms=0)
        self.pending = False

    def shell(self, script):
        from devicecheck.runtime import host_runtime
        try:
            result = subprocess.run([self.adb, '-s', self.device, 'shell', script],
                capture_output=True, text=True, encoding='utf-8', errors='replace',
                timeout=2.5, **host_runtime.background_process_options())
            return result.stdout.strip() if result.returncode == 0 else ''
        except (OSError, subprocess.TimeoutExpired):
            return ''

    def state(self):
        result = self.shell('p=$(pidof io.appium.uiautomator2.server); '
                            'test -n "$p" && echo "$p" && cat /proc/$p/cgroup')
        pid, _, groups = result.partition('\n')
        if not pid.isascii() or not pid.isdigit():
            return None
        for line in groups.splitlines():
            if line.endswith(':freezer:/frozen'):
                return pid, True
            if line.endswith(':freezer:/thaw'):
                return pid, False
        return None

    def probe(self, done):
        if done.is_set() or self.stopped():
            return
        state = self.state()
        if not state or not state[1] or done.wait(self.sample_interval):
            return
        if self.state() != state or done.is_set() or self.stopped():
            return
        pid = state[0]
        self.stats['freezes'] += 1
        started = time.monotonic()
        self.log(f'UiAutomator2 进程 {pid} 持续冻结，尝试通过只读内存查询唤醒。')
        try:
            # Bind the probe to this device and PID. Never change freezer policy.
            self.shell(f'test "$(pidof io.appium.uiautomator2.server)" = {pid} && '
                       f'dumpsys -t 1 meminfo {pid} >/dev/null')
            for i in range(3):
                current = self.state()
                if current == (pid, False):
                    self.pending = False
                    self.stats['thawed'] += 1
                    self.log(f'UiAutomator2 已解冻，耗时 {time.monotonic()-started:.2f} 秒，保留原会话。')
                    return
                if current != state or done.is_set() or self.stopped():
                    return
                if i < 2 and done.wait(.35):
                    return
            self.stats['wake_failed'] += 1
            self.pending = True
            self.log('UiAutomator2 唤醒后仍冻结，等待当前请求结束，在原生控件树读取失败时重建。')
        finally:
            self.stats['wake_ms'] += round((time.monotonic()-started)*1000)

    def visual_blocked(self):
        # An ordinary D-state still uses the existing visual fallback. When
        # frozen, pass through to the guarded source read for wake/recovery.
        if not blocked(self.adb, self.device):
            return False
        state = self.state()
        return not (state and state[1])

    def run(self, operation):
        done = Event()
        def watch():
            if not done.wait(self.delay):
                self.probe(done)
        watcher = Thread(target=watch, daemon=True, name='uia-freeze-probe')
        watcher.start()
        try:
            return operation()
        finally:
            done.set()
            watcher.join()

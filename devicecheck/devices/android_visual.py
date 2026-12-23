"""ADB transport independent of Appium/UiAutomator2 for visual recovery."""
from devicecheck.runtime import runtime_metrics
import io
import os
from pathlib import Path
import re
import shutil
from PIL import Image
from devicecheck.runtime import cancellation

class AndroidVisual:
    def __init__(self, explorer):
        self.explorer=explorer
        self.control=cancellation.Control(explorer.stopped)
        self.serial=getattr(explorer,'device_id','')
        if not self.serial:raise ValueError('视觉恢复缺少目标设备序列号')
        sdk=Path(os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT') or Path.home()/'Library/Android/sdk')
        self.adb=shutil.which('adb') or str(sdk/'platform-tools/adb')
    def run(self,args,binary=False):
        tick=getattr(self.explorer,'progress_tick',None)
        if callable(tick):tick()
        try:
            result=self.control.run([self.adb,'-s',self.serial,*args],capture_output=True,text=not binary,timeout=12)
        except (OSError,TimeoutError,__import__('subprocess').TimeoutExpired):
            raise ValueError('ADB 视觉操作失败或超时，未重复执行') from None
        if result.returncode:raise ValueError('ADB 视觉操作失败，未重复执行')
        if callable(tick):tick()
        return result.stdout
    @runtime_metrics.timed('visual_foreground')
    def foreground(self):
        expected=getattr(self.explorer,'app_package','')
        if not expected:raise ValueError('无法确认被测 App 身份')
        text=self.run(['shell','dumpsys','window','windows'])
        lines=[s for s in text.splitlines() if 'mCurrentFocus=' in s]
        if not lines:
            text=self.run(['shell','dumpsys','activity','activities'])
            lines=[s for s in text.splitlines() if 'topResumedActivity=' in s or 'mResumedActivity:' in s]
        if not any(re.search(r'(?<![\w.])'+re.escape(expected)+r'/',s) for s in lines):
            activities=text if 'topResumedActivity=' in text else self.run(['shell','dumpsys','activity','activities'])
            resumed=[s for s in activities.splitlines() if 'topResumedActivity=' in s or 'mResumedActivity:' in s]
            if self.owned_document_save(activities):
                self.explorer.log('已确认系统文件保存窗口由被测 App 打开且返回同一 App。')
                return
            if self._owned_document_picker(activities, r'(?:OPEN_DOCUMENT|GET_CONTENT)'):
                self.explorer.log('已确认系统文件选择器由被测 App 打开且返回同一 App。')
                return
            component=r'com\.(?:google\.android|android)\.providers\.media\.module/(?:com\.android\.providers\.media\.photopicker)?\.PhotoPicker(?:GetContent)?Activity(?=[\s}])'
            active_picker=next((match.group() for line in resumed if (match:=re.search(component,line))),None)
            if active_picker:
                for block in re.split(r'(?=\s+\* Hist\s+#)',activities):
                    if (active_picker in block and 'launchedFromPackage='+expected+' ' in block
                            and re.search(r'resultTo=ActivityRecord\{[^\n]*\b'+re.escape(expected)+r'/',block)):
                        self.explorer.log('已确认系统照片选择器由被测 App 打开且返回同一 App。')
                        return
            raise ValueError('ADB 未确认前台为被测 App，未点击')
    def owned_document_save(self,activities=None):
        return self._owned_document_picker(activities, 'CREATE_DOCUMENT')

    def _owned_document_picker(self, activities, intent_action):
        expected=getattr(self.explorer,'app_package','')
        if not expected:return False
        if activities is None:activities=self.run(['shell','dumpsys','activity','activities'])
        component=r'com\.(?:google\.)?android\.documentsui/\.picker\.PickActivity'
        resumed=[s for s in activities.splitlines() if 'topResumedActivity=' in s or 'mResumedActivity:' in s]
        if not any(re.search(component,s) for s in resumed):return False
        for block in re.split(r'(?=\s+\* Hist\s+#)',activities):
            if (re.search(component,block) and 'launchedFromPackage='+expected+' ' in block
                    and re.search(r'Intent \{[^\n]*act=android\.intent\.action\.'+intent_action+r'\b[^\n]*cmp='+component,block)
                    and re.search(r'resultTo=ActivityRecord\{[^\n]*\b'+re.escape(expected)+r'/',block)):
                return True
        return False
    @runtime_metrics.timed('visual_capture')
    def screenshot(self):
        data=self.run(['exec-out','screencap','-p'],binary=True)
        try:
            with Image.open(io.BytesIO(data)) as image:
                image.verify()
        except Exception:raise ValueError('ADB 截图无效') from None
        monitor=getattr(self.explorer,'diagnostics_monitor',None)
        if monitor:
            try:monitor.observe_frame(data)
            except Exception:self.explorer.log('白屏采样记录失败，保留当前截图和操作结果。')
        return data

    def restore_from_launcher(self):
        """Recover only the OS launcher; never steal focus from another app."""
        expected=getattr(self.explorer,'app_package','')
        if not expected:return False
        resolved=self.run(['shell','cmd','package','resolve-activity','--brief','-a','android.intent.action.MAIN','-c','android.intent.category.HOME'])
        homes=[line.strip().split('/')[0] for line in resolved.splitlines() if '/' in line and ' ' not in line.strip()]
        activities=self.run(['shell','dumpsys','activity','activities'])
        resumed=[line for line in activities.splitlines() if 'ResumedActivity' in line or 'topResumedActivity=' in line]
        if not homes or not any(re.search(r'(?<![\w.])'+re.escape(home)+r'/',line) for home in homes for line in resumed):return False
        self.run(['shell','monkey','-p',expected,'-c','android.intent.category.LAUNCHER','1'])
        self.foreground()
        self.explorer.log('检测到退回系统桌面，已重新打开被测 App；重新观察当前页面，不重放业务操作。')
        return True

    def return_from_app_settings(self):
        """Return only from this app's own, explicitly launched details intent."""
        expected=getattr(self.explorer,'app_package','')
        if not re.fullmatch(r'[A-Za-z0-9_.]+',expected):return False
        dump=self.run(['shell','dumpsys','activity','activities'])
        resumed=[s for s in dump.splitlines() if 'topResumedActivity=' in s or 'mResumedActivity:' in s]
        record=next((re.search(r'ActivityRecord\{([^\s}]+).*?com\.android\.settings/[^\s}]+',s) for s in resumed if 'com.android.settings/' in s),None)
        if not record:return False
        owned=False
        for block in re.split(r'(?=\s+\* Hist\s+#)',dump):
            if ('ActivityRecord{'+record[1]+' ' in block and 'launchedFromPackage='+expected+' ' in block
                    and 'act=android.settings.APPLICATION_DETAILS_SETTINGS' in block
                    and re.search(r'dat=package:'+re.escape(expected)+r'(?:\s|})',block)):
                owned=True;break
        if not owned:return False
        self.explorer._last_owned_settings_frame=self.screenshot()
        self.run(['shell','input','keyevent','4'])
        self.control.sleep(.4)
        self.foreground()
        self.explorer.log('已核对本App发起的专属系统应用详情页，并仅执行返回；未修改权限。')
        return True

    def log_upload_callback(self,since):
        """Observe this app's explicit upload callback without exposing log bodies."""
        import time
        if not isinstance(since,(int,float)):return None
        package=getattr(self.explorer,'app_package','')
        if not re.fullmatch(r'[A-Za-z0-9_.]+',package):return None
        pids=self.run(['shell','pidof',package]).split()
        if len(pids)!=1 or not pids[0].isdigit():return None
        lines=self.run(['logcat','--pid='+pids[0],'-v','epoch','-d','-t','1000']).splitlines()
        matches=[]
        for line in lines:
            stamp=re.match(r'\s*(\d+\.\d+)',line)
            if not stamp or not since-2<=float(stamp[1])<=time.time()+5:continue
            if '提交日志 sucdess' in line:matches.append({'success':True,'epoch_ms':int(float(stamp[1])*1000),'source':'app_log_upload_callback'})
            elif '提交日志fail' in line:
                failure={'success':False,'epoch_ms':int(float(stamp[1])*1000),'source':'app_log_upload_callback'}
                code=re.search(r'提交日志fail\s+(-?\d+)',line)
                if code:failure['error_code']=int(code[1])
                matches.append(failure)
        if matches:return matches[-1]
        # Some builds persist Dio results but do not emit Flutter print to logcat.
        # Read only this debug app's current log; return no parameters or bodies.
        import datetime
        clock=self.run(['shell','date','+%F_%z']).strip().split('_')
        if len(clock)!=2 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',clock[0]) or not re.fullmatch(r'[+-]\d{4}',clock[1]):return None
        text=self.run(['shell','run-as',package,'tail','-n','600','app_flutter/logs/'+clock[0]+'.log'])
        endpoint='/api/merchant/mobile/log/v1/save'
        for line in text.splitlines():
            if endpoint not in line or not re.search(r'返回\s*=>',line):continue
            stamp=re.match(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]',line)
            response=re.split(r'返回\s*=>',line)[-1]
            code=re.search(r'code["\\\s:=]+(-?\d+)',response)
            if not stamp or not code:continue
            epoch=datetime.datetime.strptime(stamp[1]+' '+clock[1],'%Y-%m-%d %H:%M:%S %z').timestamp()
            if not since-2<=epoch<=time.time()+5:continue
            business_code=int(code[1])
            matches.append({'success':business_code in (0,610000),'business_code':business_code,'epoch_ms':int(epoch*1000),
                            'source':'app_file_http_response','endpoint':endpoint})
        return matches[-1] if matches else None
    @runtime_metrics.timed('visual_tap')
    def tap(self,x,y):
        monitor=getattr(self.explorer,'diagnostics_monitor',None)
        if monitor:monitor.before('POST','/visual/actions',{})
        self.explorer.log('视觉点击坐标：(%d,%d)'%(x,y))
        self.run(['shell','input','tap',str(x),str(y)])
        if monitor and monitor.enabled():
            self.control.sleep(.15)
            try:self.explorer._last_action_frame=(self.screenshot(),__import__('time').monotonic())
            except (OSError,ValueError):self.explorer.log('跳转早期截图失败，后续观察继续。')
    def scroll(self,width,height):
        self.run(['shell','input','swipe',str(width//2),str(int(height*.75)),str(width//2),str(int(height*.3)),'600'])

    @runtime_metrics.timed('keyboard_check')
    def hide_keyboard_if_visible(self):
        """Use IME state, never guess from the screenshot or send BACK blindly."""
        state=self.run(['shell','dumpsys','input_method'])
        requested=re.search(r'\bmInputShown=(true|false)\b',state)
        if requested and requested.group(1)=='false':return False
        view_state=re.search(r'\b(?:mIsInputViewShown|isInputViewShown)=(true|false)\b',state)
        if not (view_state.group(1)=='true' if view_state else re.search(r'\bmInputShown=true\b',state)):return False
        ime_sources=lambda dump:re.findall(r'InsetsSource[^\n]*\btype=(?:ime|secIme)\b[^\n]*',dump)
        window=self.run(['shell','dumpsys','window'])
        if not any(re.search(r'\bvisible=true\b',s) for s in ime_sources(window)):return False
        self.foreground()
        self.run(['shell','input','keyevent','4'])
        after=ime_sources(self.run(['shell','dumpsys','window']))
        hidden=bool(after) and not any(re.search(r'\bvisible=true\b',s) for s in after)
        self.explorer.log('本地键盘处理：已确认键盘显示，收起结果=%s；后续重新截图。'%hidden)
        return hidden

    def input_search(self,text,incremental=False):
        """Unicode input through the explicit test IME; restore user's keyboard."""
        import base64
        ime='com.devicecheck.input/.TestIME'
        installed=self.run(['shell','ime','list','-a','-s'])
        if ime not in installed:
            apk=Path(__file__).resolve().parents[2]/'.runtime/devicecheck-input/input.apk'
            if not apk.is_file():raise ValueError('缺少中文测试输入法，请运行 python3 android-input/build.py')
            self.run(['install','-r',str(apk)])
        previous=self.run(['shell','settings','get','secure','default_input_method']).strip()
        if not previous or previous=='null':raise ValueError('无法读取原输入法，未修改输入法')
        try:
            self.run(['shell','ime','enable',ime])
            self.run(['shell','ime','set',ime])
            self.control.sleep(.5)
            self.foreground()
            # Clear only the already focused, visually located store search field.
            self.run(['shell','am','broadcast','-p','com.devicecheck.input','-a','com.devicecheck.input.CLEAR'])
            # Remote selects can consume their first query as initialization.
            # Two real IME commits preserve normal input events and exact final text.
            chunks=[text[:-1],text[-1:]] if incremental and len(text)>1 else [text]
            for index,chunk in enumerate(chunks):
                payload=base64.b64encode(chunk.encode('utf-8')).decode('ascii')
                output=self.run(['shell','am','broadcast','-p','com.devicecheck.input','-a','com.devicecheck.input.TEXT','--es','msg',payload])
                if 'result=1' not in output:raise ValueError('测试输入法未确认输入成功，未继续选择门店')
                if index<len(chunks)-1:self.control.sleep(.6)
        finally:
            # Cleanup must run even when the job was cancelled.
            saved_control=self.control
            self.control=cancellation.Control()
            try:self.run(['shell','ime','set',previous])
            finally:self.control=saved_control

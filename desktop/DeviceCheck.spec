# Build on the target OS; do not bundle SDKs, credentials, source clones or reports.
import os
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_data_files
base=Path(SPECPATH).parent
assets=[(str(base/name),str(Path(name).parent)) for name in ('web/index.html','web/parsed_cases.js','web/cloud_library.js','cloud-defaults.json','catalog.json','model_credit_reference.json')]
assets.append((str(base/'web/h5_diagnostics.js'),'web'))
assets.append((str(base/'presets'),'presets'))
assets.append((str(base/'adapters'),'adapters'))
assets.extend((str(base/name), '.') for name in (
    'profile_menu_labels.json', 'home_entry_labels.json'
))
if cloud_defaults := os.environ.get('DEVICECHECK_BUILD_CLOUD_DEFAULTS'):
    assets.append((cloud_defaults, '.'))
assets+=collect_data_files('webview')
a=Analysis([str(base/'desktop_main.py')],pathex=[str(base)],datas=assets,
    hiddenimports=['webview','pdf_report','devicecheck.auth.windows_credentials','desktop.setup_runtime'],
    excludes=['PyQt5','PyQt6','PySide2','PySide6','gi','webview.platforms.gtk','webview.platforms.qt'],noarchive=False)
pyz=PYZ(a.pure)
# Application text and JSON files use UTF-8, including on Windows with a legacy code page.
python_options=[('X utf8',None,'OPTION')] if sys.platform=='win32' else []
exe=EXE(pyz,a.scripts,python_options,exclude_binaries=True,name='DeviceCheck',debug=False,strip=False,upx=False,console=False)
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='DeviceCheck')
if sys.platform=='darwin':
    app=BUNDLE(coll,name='巡测.app',bundle_identifier='com.devicecheck.desktop',
      info_plist={'CFBundleName':'巡测','CFBundleDisplayName':'巡测','CFBundleShortVersionString':'1.1.0','CFBundleVersion':'110',
        'NSHighResolutionCapable':True,'NSAppTransportSecurity':{'NSAllowsLocalNetworking':True},
        'NSHumanReadableCopyright':'DeviceCheck desktop'})

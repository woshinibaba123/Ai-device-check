"""Build native desktop payload; invoke with the dedicated desktop venv."""
import argparse
import json
import subprocess
import os
import sys
import tempfile
from pathlib import Path

root=Path(__file__).resolve().parents[1]
if sys.platform not in ('darwin','win32'):raise SystemExit('仅支持在 macOS / Windows 原生构建')
os.environ.setdefault('PYINSTALLER_CONFIG_DIR',str(root/'.runtime/pyinstaller-cache'))
parser = argparse.ArgumentParser()
parser.add_argument('--with-cloud-read-access', action='store_true',
                    help='Bundle read-only access to the company cloud library')
args = parser.parse_args()
env = os.environ.copy()
env.pop('DEVICECHECK_BUILD_CLOUD_DEFAULTS', None)
with tempfile.TemporaryDirectory(prefix='devicecheck-build-') as staging:
    if args.with_cloud_read_access:
        sys.path.insert(0, str(root))
        from devicecheck.cloud import cloud_library

        cfg = cloud_library.config(root)
        token = cfg.get('read_token')
        if not token or token == cfg.get('write_token'):
            parser.error('构建需要与发布令牌不同的只读令牌')
        if cfg['url'] != json.loads((root/'cloud-defaults.json').read_text())['url']:
            parser.error('当前云端地址与安装包默认地址不一致')
        defaults = Path(staging)/'cloud-read-defaults.private.json'
        cloud_library.write(defaults, {'url': cfg['url'], 'read_token': token}, private=True)
        env['DEVICECHECK_BUILD_CLOUD_DEFAULTS'] = str(defaults)
    subprocess.run([sys.executable,'-m','PyInstaller','--noconfirm','--clean','--distpath',str(root/'dist/desktop'),'--workpath',str(root/'.runtime/desktop-build'),str(root/'desktop/DeviceCheck.spec')],cwd=root,env=env,check=True)
print('桌面程序已构建：'+str(root/'dist/desktop'))

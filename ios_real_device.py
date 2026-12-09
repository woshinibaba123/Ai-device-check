"""Local Xcode discovery and WebDriverAgent configuration for iPhone/iPad."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import sys


def is_udid(value):
    return isinstance(value, str) and bool(re.fullmatch(
        r'(?:[0-9a-f]{8}-[0-9a-f]{16}|[0-9a-f]{40})', value, re.I))


def discover(run):
    if sys.platform != 'darwin':
        return []
    result = run(['xcrun', 'xcdevice', 'list', '--timeout', '2'])
    if not result.get('ok'):
        return []
    try:
        records = json.loads(result['output'])
    except (KeyError, ValueError, TypeError):
        return []
    if not isinstance(records, list):
        return []
    devices = {}
    for record in records:
        if (not isinstance(record, dict) or record.get('simulator') is not False
                or record.get('platform') != 'com.apple.platform.iphoneos'
                or record.get('available') is not True or record.get('ignored')):
            continue
        udid = record.get('identifier')
        if is_udid(udid):
            name = record.get('name') or 'iPhone / iPad'
            devices[udid.casefold()] = {'platform': 'iOS', 'id': udid, 'name': str(name),
                                        'ios_real_device': True}
    return list(devices.values())


def capabilities(config):
    if sys.platform != 'darwin':
        raise ValueError('iOS 真机测试需要 macOS 和 Xcode。')
    if config['execution_mode'] != 'installed':
        raise ValueError('iOS 真机目前请使用「已安装应用」，填写已装 App 的 Bundle ID。')
    signing = config.get('ios_wda', {})
    if not isinstance(signing, dict):
        raise ValueError('iOS 真机的 WebDriverAgent 签名配置无效。')
    team = signing.get('team_id') or os.environ.get('DEVICECHECK_IOS_TEAM_ID', '')
    bundle = signing.get('bundle_id') or os.environ.get('DEVICECHECK_IOS_WDA_BUNDLE_ID', '')
    if not isinstance(team, str) or not re.fullmatch(r'[A-Z0-9]{10}', team.strip()):
        raise ValueError('请在「iOS 真机签名」填写 10 位 Apple Developer Team ID。')
    if not isinstance(bundle, str) or not re.fullmatch(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+', bundle.strip()):
        raise ValueError('请填写开发团队可签名的 WebDriverAgent Bundle ID。')
    if bundle.strip().casefold() == config.get('bundle', '').strip().casefold():
        raise ValueError('WebDriverAgent Bundle ID 必须与被测 App 的 Bundle ID 不同。')
    return {'appium:xcodeOrgId': team.strip(), 'appium:xcodeSigningId': 'Apple Development',
            'appium:updatedWDABundleId': bundle.strip(), 'appium:useNewWDA': False,
            'appium:wdaLaunchTimeout': 180000}


def signing_options(run, home=None):
    """Return only local signing identifiers, never profiles, certificates or device lists."""
    if sys.platform != 'darwin':
        return {'teams': [], 'wda_profiles': []}
    identities = run(['/usr/bin/security', 'find-identity', '-v', '-p', 'codesigning'])
    valid = set(re.findall(r'^\s*\d+\) ([A-Fa-f0-9]{40}) "Apple Development:', identities.get('output', ''), re.M))
    valid = {value.upper() for value in valid}
    home = Path(home) if home is not None else Path.home()
    options = set()
    teams = set()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if valid:
        for folder in ('Library/MobileDevice/Provisioning Profiles',
                       'Library/Developer/Xcode/UserData/Provisioning Profiles'):
            for file in (home/folder).glob('*.mobileprovision'):
                result = run(['/usr/bin/security', 'cms', '-D', '-i', str(file)])
                if not result.get('ok'):
                    continue
                try:
                    profile = plistlib.loads(result['output'].encode())
                except (ValueError, plistlib.InvalidFileException):
                    continue
                expires = profile.get('ExpirationDate')
                entitlements = profile.get('Entitlements', {})
                if (not isinstance(expires, datetime) or expires <= now
                        or not entitlements.get('get-task-allow')
                        or not profile.get('ProvisionedDevices')
                        or not any(hashlib.sha1(cert).hexdigest().upper() in valid
                                   for cert in profile.get('DeveloperCertificates', []))):
                    continue
                app_id = entitlements.get('application-identifier', '')
                bundle = app_id.partition('.')[2].removesuffix('.xctrunner')
                for team in profile.get('TeamIdentifier', []):
                    if re.fullmatch(r'[A-Z0-9]{10}', team):
                        teams.add(team)
                        if 'webdriveragent' in bundle.casefold() and re.fullmatch(
                                r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+', bundle):
                            options.add((team, bundle))
    return {'teams': sorted(teams), 'wda_profiles': [
        {'team_id': team, 'bundle_id': bundle} for team, bundle in sorted(options)
    ]}

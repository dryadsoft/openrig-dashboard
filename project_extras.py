"""Opt-in offline cache and mobile probes. Never imported during normal dispatch."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from team_rig import require


def stage_cache(cwd):
    """Copy only the exact cached tarballs named by sha512 in this npm lock."""
    import base64
    lock = json.loads((cwd/'package-lock.json').read_text())
    require(lock.get('lockfileVersion') in (2,3) and '' in lock['packages'],'npm 잠금 파일 v2/v3 필요')
    cache = Path.home()/'.npm/_cacache/content-v2/sha512'
    total = 0
    for key,item in lock['packages'].items():
        if not key:
            continue
        url = item.get('resolved','')
        integrity = item.get('integrity','')
        require(url.startswith('https://registry.npmjs.org/') and integrity.startswith('sha512-')
                and not item.get('link'),'npm 레지스트리 잠금 및 무결성 정보 필요')
        value = base64.b64decode(integrity[7:],validate=True)
        require(len(value)==64,'npm 무결성 값 오류')
        h = value.hex()
        path = cache/h[:2]/h[2:4]/h[4:]
        require(path.resolve()==path and path.is_file(),'npm 로컬 캐시 누락')
        total += path.stat().st_size
        require(total<=256*1024*1024,'의존성 캐시 한도 초과')
        data = path.read_bytes()
        require(hashlib.sha512(data).digest()==value,'캐시 무결성 불일치')
        target = cwd/'.rig-cache'/'_cacache/content-v2/sha512'/h[:2]/h[2:4]/h[4:]
        target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        target.write_bytes(data)


def mobile(cwd,runner,source):
    import team_work
    require(team_work.safe_file(cwd,source),'컴파일 소스 확인 필요')
    if runner=='ios-compile':
        require(sys.platform=='darwin','iOS 시뮬레이터 SDK 필요')
        def xcrun(*args):
            return Path(subprocess.check_output(['/usr/bin/xcrun',*args],text=True,timeout=10).strip()).resolve(strict=True)
        sdk = xcrun('--sdk','iphonesimulator','--show-sdk-path')
        clang = xcrun('--find','clang')
        return [str(clang),'-target','arm64-apple-ios17.0-simulator','-isysroot',str(sdk),
                '-c',source,'-o','rig-ios.o'],sdk
    home = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT') or Path.home()/'Library/Android/sdk'
    jar = Path(home)/'platforms/android-36/android.jar'
    javac = shutil.which('javac')
    require(jar.is_absolute() and jar.resolve()==jar and jar.is_file() and javac and os.path.isabs(javac),
            'Android SDK 36 및 JDK 필요')
    return [javac,'-J-XX:-UsePerfData','-proc:none','-source','8','-target','8',
            '-bootclasspath',str(jar),'-d','.',source],jar


def device(op):
    target,bundle = op['args']
    ios = op['kind']=='ios-app'
    cmd = (['/usr/bin/xcrun','simctl','get_app_container',target,bundle,'app'] if ios else
           ['adb','-s',target,'shell','pm','path',bundle])
    proc = subprocess.run(cmd,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=30)
    require(proc.returncode==0 and (proc.stdout.strip().endswith('.app') if ios else
            proc.stdout.startswith('package:') and proc.stdout.strip().endswith('.apk')),
            '지정 기기 또는 설치 앱 미확인')
    return bundle+' · '+target+' · 설치 확인만 완료'

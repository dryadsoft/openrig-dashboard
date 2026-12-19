"""Render user service definitions for a fixed checkout. Never install or load them."""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
import sys

LABEL = 'local.openrig.dashboard.teams'


def render(platform, root, executable, search_path, *, runtime=False, promote=False, login=False):
    if login:
        if platform not in ('darwin','linux') or runtime or promote:
            raise ValueError('로그인 복구는 별도 옵션으로 실행하세요')
        if platform=='linux':
            return '\n'.join(['[Unit]', 'Wants=openrig-daemon.service',
                              'After=openrig-daemon.service rig-leads.service', '',
                              '[Service]', 'TimeoutStartSec=15min',
                              'ExecStartPre=/usr/bin/python3 -IB %h/.config/openrig-dashboard/login_entry.py',''])
        home = Path.home()
        script = home/'.config/openrig-dashboard/login_entry.py'
        logs = home/'Library/Logs/local.openrig.dashboard.login'
        return plistlib.dumps(dict(Label='local.openrig.dashboard.login',
            ProgramArguments=[executable,'-IB',str(script)], RunAtLoad=True,
            EnvironmentVariables={'PATH':search_path}, Umask=0o077,
            KeepAlive={'SuccessfulExit':False}, ThrottleInterval=30,
            StandardOutPath=str(logs)+'.Out.log',StandardErrorPath=str(logs)+'.Error.log')).decode()
    script = str(root / 'team_manager.py')
    args = [executable, '-B', script, 'serve', '--once']
    if promote and not runtime:
        raise ValueError('자동 전환은 런타임 감시에서만 사용합니다')
    if runtime:
        args = [executable, '-B', str(root/'runtime_compat.py'), 'watch']
        if promote:
            args.append('--promote')
    if platform == 'darwin':
        if runtime:
            return plistlib.dumps(dict(Label='local.openrig.dashboard.compatibility',
                                       ProgramArguments=args,EnvironmentVariables={'PATH':search_path},
                                       RunAtLoad=True,KeepAlive=True,ThrottleInterval=300)).decode()
        args.extend(['--teams','3','--seats','13'])
        return plistlib.dumps(dict(Label=LABEL, ProgramArguments=args,
                                   EnvironmentVariables={'PATH':search_path}, RunAtLoad=True,
                                   StartInterval=20)).decode()
    if not platform.startswith('linux'):
        raise ValueError('unsupported platform')
    def quote(value):
        if any(c in value for c in '\n\r\0'):
            raise ValueError('invalid service path')
        return '"' + value.replace('\\','\\\\').replace('"','\\"').replace('%','%%') + '"'
    command = args if runtime else args[:-1]
    description = 'runtime compatibility' if runtime else 'dynamic task manager'
    return '\n'.join(['[Unit]','Description=OpenRig '+description,'',
                     '[Service]','Type=simple','Environment='+quote('PATH='+search_path),
                     'ExecStart='+' '.join(quote(a).replace('$','$$') for a in command),
                     'Restart=on-failure','RestartSec=30s','',
                     '[Install]','WantedBy=default.target',''])


if __name__ == '__main__':
    # Pin the tool locations without exporting the user's entire environment.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--login',action='store_true')
    parser.add_argument('--runtime',action='store_true')
    parser.add_argument('--promote',action='store_true')
    options = parser.parse_args()
    dirs = []
    for tool in ('rig', 'node', 'tmux', 'git'):
        path = shutil.which(tool)
        if not path or not os.path.isabs(path):
            sys.exit('Missing executable: '+tool)
        dirs.append(str(Path(path).parent))
    dirs.append(str(Path.home()/'.local/share/openrig-dashboard-runtimes/bin'))
    for tool in ('npm','codex','agy','claude'):
        found = shutil.which(tool)
        if found and os.path.isabs(found):
            dirs.append(str(Path(found).parent))
    path = os.pathsep.join(dict.fromkeys(dirs+['/usr/bin','/bin','/usr/sbin','/sbin']))
    print(render(sys.platform,Path(__file__).resolve().parent,sys.executable,path,runtime=options.runtime,promote=options.promote,login=options.login))

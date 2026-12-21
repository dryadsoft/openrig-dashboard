"""Local install. Preserve existing shortcuts and restore the old plugin on failure."""
import re, shutil, subprocess, sys, tempfile
from pathlib import Path
if sys.version_info < (3,9):
    raise SystemExit('Python 3.9 이상이 필요합니다.')
import curses  # noqa: F401 - verify terminal support before touching the installation
import localrig

def cli(*args):
    return subprocess.check_output(['herdr',*args],text=True)

def main():
    home=Path.home()
    dest=home/'.local/share/openrig-dashboard'
    cfg=localrig.CONFIG
    status=cli('status','server')
    socket=re.search(r'^socket:\s*(.+)$',status,re.M)
    if not socket or 'status: running' not in status:
        raise SystemExit('먼저 로컬 Herdr를 실행하세요.')
    conf=Path(socket[1]).parent/'config.toml'
    if not conf.parent.is_dir(): raise SystemExit('Herdr 설정 경로를 확인하세요.')
    seats=localrig.fleet()
    _,leads=localrig.discover(seats,localrig.load_roles())
    print(f'로컬 좌석 {len(seats)}개 · Lead {len(leads)}명')
    cfg.mkdir(mode=0o700,parents=True,exist_ok=True)
    dest.parent.mkdir(parents=True,exist_ok=True)
    bak=Path(tempfile.mkdtemp(prefix='backup-',dir=cfg))
    if dest.is_symlink():
        raise SystemExit('설치 위치가 심볼릭 링크입니다.')
    if dest.exists():
        if not (dest/'herdr-plugin.toml').is_file() or 'id = "local.openrig"' not in (dest/'herdr-plugin.toml').read_text():
            raise SystemExit('설치 위치에 다른 파일이 있습니다.')
        shutil.copytree(dest,bak/'plugin',symlinks=True)
    original=conf.read_text() if conf.exists() else ''
    paths=cfg/'paths'
    if paths.exists(): shutil.copy2(paths,bak/'paths')
    if conf.exists(): shutil.copy2(conf,bak/'config.toml')
    bins=[shutil.which(k) for k in ('herdr','rig','tmux','node','python3')]
    dirs=list(dict.fromkeys(str(Path(b).parent) for b in bins if b))
    shortcut='local.openrig.open' in original
    conflict=re.search(r"""['"]prefix\+d['"]""",original,re.I)
    linked=False
    changed=False
    from release_files import FILES as files
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        stage = Path(folder)/'new'
        previous = Path(folder)/'previous'
        stage.mkdir(mode=0o700)
        for name in files:
            shutil.copy2(Path(__file__).resolve().parent/name, stage/name)
        # A directory swap retires obsolete modules, skills and cached bytecode.
        if dest.exists():
            dest.rename(previous)
        try:
            stage.rename(dest)
            paths.write_text('\n'.join(dirs)+'\n')
            cli('plugin','link',str(dest),'--enabled')
            linked=True
            if not shortcut and not conflict:
                changed=True
                with conf.open('a') as out:
                    out.write('\n[[keys.command]]\nkey = "prefix+d"\ntype = "plugin_action"\ncommand = "local.openrig.open"\n')
                shortcut=True
            cli('config','check')
            cli('server','reload-config')
            cli('plugin','action','list','--plugin','local.openrig')
        except BaseException:
            if dest.exists():
                dest.rename(Path(folder)/'failed')
            if previous.exists():
                previous.rename(dest)
            if (bak/'config.toml').exists(): shutil.copy2(bak/'config.toml',conf)
            else: conf.unlink(missing_ok=True)
            if (bak/'paths').exists(): shutil.copy2(bak/'paths',paths)
            else: paths.unlink(missing_ok=True)
            if linked and not dest.exists():
                subprocess.run(['herdr','plugin','unlink','local.openrig'],stdout=subprocess.DEVNULL)
            if linked and dest.exists():
                cli('plugin','link',str(dest),'--enabled')
            if changed: cli('server','reload-config')
            raise
    print('OpenRig Dashboard 3.0.1 설치 완료 · 백업',bak)
    print('실행 명령  herdr plugin action invoke local.openrig.open')
    if shortcut: print('Herdr 메뉴에서 사용 가능 · 기본 단축키는 prefix 후 소문자 d')
    else: print('prefix+d가 이미 사용 중이므로 변경하지 않았습니다.')
if __name__=='__main__': main()

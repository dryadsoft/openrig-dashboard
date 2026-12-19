"""Local install. Preserve existing shortcuts and restore the old plugin on failure."""
import os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
if sys.version_info < (3,9):
    raise SystemExit('Python 3.9 이상이 필요합니다.')
import curses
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
    if dest.exists():
        if not (dest/'herdr-plugin.toml').is_file() or 'id = "local.openrig"' not in (dest/'herdr-plugin.toml').read_text():
            raise SystemExit('설치 위치에 다른 파일이 있습니다.')
        shutil.copytree(dest,bak/'plugin')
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
    files=['login_entry.py', 'service_entry.py', 'service_setup.py', 'linux_host.py', 'linux_idle.py', 'mac_idle.py', 'mac_recovery.py', 'test_service_entry.py', 'test_linux_idle.py', 'test_mac_idle.py', 'test_mac_recovery.py','dashboard.py','management.py','recovery.py','versions.py','fleet_codex.py','runtime_base.py','runtime_registry.py','runtime_codex.py','runtime_agy.py','agy_versions.py','test_agy_versions.py','test_runtimes.py','test_management.py','test_recovery.py','test_versions.py','projects.py','project_picker.py','project_browser.py','project_grid.py','test_projects.py','test_project_picker.py','test_project_browser.py','test_project_grid.py','localrig.py','start.sh','herdr-plugin.toml','README.md','README.en.md','AI.md','AI.en.md','test_dashboard.py']
    for module in ('team_contract','team_batch','team_routes','team_delivery','seat_updates','team_login','runtime_compat','runtime_trial','team_advisors','team_lessons','team_manager','team_panel','team_policy','team_profiles','team_rig','team_switch','team_service','team_workspace'):
        files.extend([module+'.py','test_'+module+'.py'])
    files.append('TEAMS.md')
    try:
        dest.mkdir(mode=0o700,exist_ok=True)
        for name in files:
            if Path(name).resolve()!=(dest/name).resolve(): shutil.copy2(name,dest/name)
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
    except Exception:
        if changed:
            if (bak/'config.toml').exists(): shutil.copy2(bak/'config.toml',conf)
            else: conf.unlink(missing_ok=True)
        if (bak/'paths').exists(): shutil.copy2(bak/'paths',paths)
        else: paths.unlink(missing_ok=True)
        if linked: subprocess.run(['herdr','plugin','unlink','local.openrig'],stdout=subprocess.DEVNULL)
        if (bak/'plugin').exists():
            shutil.copytree(bak/'plugin',dest,dirs_exist_ok=True)
            cli('plugin','link',str(dest),'--enabled')
        if changed: cli('server','reload-config')
        raise
    print('OpenRig Dashboard 2.16.3 설치 완료 · 백업',bak)
    print('실행 명령  herdr plugin action invoke local.openrig.open')
    if shortcut: print('Herdr 메뉴에서 사용 가능 · 기본 단축키는 prefix 후 소문자 d')
    else: print('prefix+d가 이미 사용 중이므로 변경하지 않았습니다.')
if __name__=='__main__': main()

"""Build the self-contained source release with no machine state."""
from pathlib import Path
import zipfile,sys,hashlib
out=Path(sys.argv[1])
out.mkdir(exist_ok=True,parents=True)
files=['login_entry.py', 'service_entry.py', 'service_setup.py', 'linux_host.py', 'linux_idle.py', 'mac_idle.py', 'mac_recovery.py', 'test_service_entry.py', 'test_linux_idle.py', 'test_mac_idle.py', 'test_mac_recovery.py','dashboard.py','management.py','recovery.py','versions.py','fleet_codex.py','runtime_base.py','runtime_registry.py','runtime_codex.py','runtime_agy.py','agy_versions.py','test_agy_versions.py','test_runtimes.py','test_management.py','test_recovery.py','test_versions.py','projects.py','project_picker.py','project_browser.py','project_grid.py','test_projects.py','test_project_picker.py','test_project_browser.py','test_project_grid.py','localrig.py','start.sh','install.py','install.sh','herdr-plugin.toml','test_dashboard.py','README.md','README.en.md','AI.md','AI.en.md']
for module in ('team_contract','team_batch','team_routes','team_delivery','seat_updates','team_login','runtime_compat','runtime_trial','team_advisors','team_lessons','team_manager','team_panel','team_policy','team_profiles','team_rig','team_switch','team_service','team_workspace'):
    files.extend([module+'.py','test_'+module+'.py'])
files.append('TEAMS.md')
dest=out/'OpenRig-Dashboard-2.16.3.zip'
with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED) as z:
    for name in files:
        z.write(name,'OpenRig-Dashboard/'+name)
print(dest,hashlib.sha256(dest.read_bytes()).hexdigest())

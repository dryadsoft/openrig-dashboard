"""Explicit shared allowlist for installation and the source ZIP."""
PAIRED = """
agy_delivery agy_versions dashboard linux_idle mac_idle mac_recovery management pj_link
project_browser project_grid project_picker projects recovery runtime_compat runtime_trial
seat_updates service_entry team_activity team_advisors team_agy team_batch team_chat team_checks team_contract
team_delivery team_lessons team_login team_manager team_panel team_pj team_policy team_progress team_recovery
team_profiles team_rig team_routes team_runtime team_service team_switch team_tools
team_validation team_work team_workspace versions
""".split()
FILES = """
AI.en.md AI.md README.en.md README.md TEAMS.md fleet_codex.py herdr-plugin.toml
linux_host.py localrig.py login_entry.py project_extras.py project_mcp.py release_files.py
runtime_agy.py runtime_base.py runtime_codex.py runtime_registry.py service_setup.py
skills/pj/SKILL.md start.sh team_seats.py test_runtimes.py
""".split()
for module in PAIRED:
    FILES.extend([module+'.py','test_'+module+'.py'])

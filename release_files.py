"""Explicit shared allowlist for installation and the source ZIP."""
PAIRED = """
agy_versions dashboard linux_idle mac_idle mac_recovery management
lead_project project_browser project_grid project_picker projects recovery
project_hook project_inventory project_link project_panel project_review
seat_updates service_entry versions
""".split()
FILES = """
AI.en.md AI.md README.en.md README.md UPGRADE.md fleet_codex.py herdr-plugin.toml
linux_host.py localrig.py release_files.py runtime_agy.py runtime_base.py
runtime_codex.py runtime_registry.py service_setup.py start.sh test_runtimes.py
""".split()
for module in PAIRED:
    FILES.extend([module+'.py','test_'+module+'.py'])

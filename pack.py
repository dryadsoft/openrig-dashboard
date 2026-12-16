"""Build the self-contained source release with no machine state."""
from pathlib import Path
import zipfile,sys,hashlib
out=Path(sys.argv[1])
out.mkdir(exist_ok=True,parents=True)
files=['dashboard.py','management.py','recovery.py','versions.py','fleet_codex.py','test_management.py','test_recovery.py','test_versions.py','projects.py','localrig.py','start.sh','install.py','install.sh','herdr-plugin.toml','test_dashboard.py','README.md','README.en.md']
dest=out/'OpenRig-Dashboard-2.4.2.zip'
with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED) as z:
    for name in files:
        z.write(name,'OpenRig-Dashboard/'+name)
print(dest,hashlib.sha256(dest.read_bytes()).hexdigest())

"""Build the self-contained source release with no machine state."""
from pathlib import Path
import zipfile,sys,hashlib
out=Path(sys.argv[1])
out.mkdir(exist_ok=True,parents=True)
from release_files import FILES
files = [*FILES,'install.py','install.sh','test_install.py']
dest=out/'OpenRig-Dashboard-3.0.1.zip'
with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED) as z:
    for name in files:
        z.write(name,'OpenRig-Dashboard/'+name)
print(dest,hashlib.sha256(dest.read_bytes()).hexdigest())

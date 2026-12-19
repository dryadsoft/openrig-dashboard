"""Stable service entry. Resolve the active, verified GitHub checkout at launch."""
from pathlib import Path
import subprocess
import sys


def main():
    if sys.platform == 'darwin':
        loader = Path.home()/'.local/share/openrig/on-demand/manager.py'
    elif sys.platform.startswith('linux'):
        loader = Path.home()/'.openrig/ops/idle.py'
    else:
        raise RuntimeError('Unsupported platform')
    root = subprocess.check_output(['/usr/bin/python3', '-IB', str(loader), '--plugin-root'],
                                   text=True, timeout=20).strip()
    if not Path(root).is_absolute() or not (Path(root)/'team_login.py').is_file():
        raise RuntimeError('Dashboard recovery module unavailable')
    sys.path.insert(0, root)
    import team_login
    team_login.main()


if __name__ == '__main__':
    main()

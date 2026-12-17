"""Migrate existing host services without changing schedulers or active seats."""
import argparse
import fcntl
import os
from pathlib import Path
import shutil
import sys
import tempfile

from service_entry import active_root, owned, require


def targets(home, platform):
    config = home / '.config/openrig-dashboard'
    if platform == 'darwin':
        root = home / '.local/share/openrig/on-demand'
        return root/'manager.lock', [root/'manager.py', config/'recover']
    if platform.startswith('linux'):
        return home/'.local/state/rig-idle/lock', [home/'.openrig/ops/idle.py',config/'idle-bridge']
    raise RuntimeError('unsupported platform')


def replace(source, target, mode):
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as tmp:
        tmp.write(source.read_bytes())
    staged = Path(tmp.name)
    try:
        staged.chmod(mode)
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


def migrate(home, platform, apply=False, rollback=None):
    lock, paths = targets(home,platform)
    cfg = home/'.config/openrig-dashboard'
    for target in [lock,*paths]:
        owned(target.parent)
        owned(target)
        require(target.is_file() and target.stat().st_nlink == 1,'not a regular service file')
    if rollback:
        backup = Path(rollback).absolute()
        require(backup.parent == cfg and backup.name.startswith('service-backup-'),'invalid backup')
        owned(backup)
        for target in paths:
            owned(backup/target.name)
    else:
        root = active_root(home)
        require(root == Path(__file__).resolve().parent,'run service_setup.py from the active plugin')
        source = root/'service_entry.py'
        if all(target.read_bytes()==source.read_bytes() for target in paths):
            print('Already connected',root)
            return
        if not apply:
            print('Existing service entries:',*paths,sep='\n')
            return
    with lock.open('r') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = Path(tempfile.mkdtemp(prefix='service-backup-',dir=cfg))
        print('Backup',before,flush=True)
        for target in paths:
            shutil.copy2(target,before/target.name)
        try:
            for target in paths:
                if rollback:
                    old = backup/target.name
                    replace(old,target,old.stat().st_mode & 0o777)
                else:
                    replace(source,target,0o700)
            if not rollback:
                require(active_root(home)==root,'plugin changed during migration')
        except BaseException:
            for target in paths:
                old = before/target.name
                replace(old,target,old.stat().st_mode & 0o777)
            raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--apply',action='store_true')
    group.add_argument('--rollback',metavar='BACKUP')
    options = parser.parse_args()
    migrate(Path.home(),sys.platform,options.apply,options.rollback)

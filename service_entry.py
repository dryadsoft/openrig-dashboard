#!/usr/bin/python3 -IB
"""Stable entry for existing service paths. No lifecycle policy lives here."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def owned(path):
    info = path.lstat()
    require(info.st_uid == os.getuid() and not info.st_mode & 0o002
            and not path.is_symlink(), 'untrusted Herdr path')


def active_root(home):
    herdr = home / '.config/herdr'
    registry = herdr / 'plugins.json'
    owned(registry)
    matches = [item for item in json.loads(registry.read_text()) if item.get('plugin_id') == 'local.openrig']
    require(len(matches) == 1 and matches[0].get('enabled') is True, 'OpenRig Dashboard unavailable')
    plugin = matches[0]
    source = plugin['source']
    root = Path(plugin['plugin_root'])
    commit = source['resolved_commit']
    require((source['kind'], source['owner'], source['repo']) ==
            ('github', 'dryadsoft', 'openrig-dashboard'), 'unexpected plugin source')
    require(root.is_absolute() and root == Path(source['managed_path']) and root.resolve() == root
            and root.is_relative_to(herdr / 'plugins/github-installations')
            and root / 'herdr-plugin.toml' == Path(plugin['manifest_path']), 'unexpected checkout')
    for path in (root, root / '.git', root / '.git/HEAD'):
        owned(path)
    require(re.fullmatch('[a-f0-9]{40}', commit) and
            (root / '.git/HEAD').read_text().strip() == commit, 'plugin revision mismatch')
    # The timer must not run a partial update or a locally substituted Python module.
    files = subprocess.check_output(['/usr/bin/git','-C',str(root),'ls-tree',commit],
                                    text=True, timeout=8)
    tracked = {}
    for line in files.splitlines():
        meta, name = line.split('\t',1)
        if name.endswith('.py') or name == 'herdr-plugin.toml':
            tracked[name] = meta.split()[2]
    require({'mac_idle.py','mac_recovery.py','linux_idle.py','linux_host.py','herdr-plugin.toml'}
            <= tracked.keys(), 'plugin does not support service entry points')
    require({p.name for p in root.glob('*.py')} == set(tracked)-{'herdr-plugin.toml'},
            'unexpected plugin modules')
    for name, oid in tracked.items():
        path = root / name
        owned(path)
        data = path.read_bytes()
        require(hashlib.sha1(b'blob %d\0' % len(data)+data).hexdigest() == oid,
                'plugin file differs from installed revision')
    return root


def dispatch(entry, args, module_name):
    root = active_root(Path.home())
    if module_name == '__main__' and args == ['--plugin-root']:
        print(root)
        return 0
    if module_name=='__main__' and entry=='openrig-pj.py' and args==['hook']:
        sys.path.insert(0,str(root))
        return importlib.import_module('team_pj').run_hook()
    if module_name=='__main__' and entry=='openrig-client.py' and args in (['agy'],['claude']):
        sys.path.insert(0,str(root))
        return importlib.import_module('team_runtime').native_hook(args[0])
    target = {'manager.py':'mac_idle', 'recover':'mac_recovery',
              'idle.py':'linux_idle', 'idle-bridge':'linux_idle'}[entry]
    require(sys.platform.startswith('linux' if target == 'linux_idle' else 'darwin'),
            'wrong service platform')
    sys.path.insert(0,str(root))
    worker = importlib.import_module(target)
    if module_name != '__main__':
        # rig-flow imports idle.immediate; keep its host file and lesson policy.
        if entry == 'idle.py':
            import core
            worker.clean_file, worker.lesson = core.clean_file, core.lesson
        sys.modules[module_name] = worker
        return
    if target == 'linux_idle':
        return worker.cli((['bridge'] if entry == 'idle-bridge' else []) + args)
    return worker.main(args)


if __name__ in ('__main__','idle','manager'):
    try:
        result = dispatch(Path(__file__).name,sys.argv[1:],__name__)
    except Exception as exc:
        if __name__ != '__main__':
            raise
        sys.exit('OpenRig service unavailable · '+type(exc).__name__)
    if __name__ == '__main__':
        sys.exit(result)

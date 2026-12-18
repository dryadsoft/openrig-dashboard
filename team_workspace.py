"""Task-owned Git worktrees and immutable revision evidence."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess


class WorkspaceError(RuntimeError):
    pass


def _git(cwd, *args):
    # A caller's Git environment must not redirect operations into another repo.
    env = {key: value for key, value in os.environ.items()
           if key not in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR',
                          'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY',
                          'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE')}
    try:
        return subprocess.check_output(
            ['git', '-C', str(cwd), *args], stderr=subprocess.PIPE, env=env)
    except subprocess.CalledProcessError as exc:
        raise WorkspaceError(
            f'Git {args[0]} failed in {cwd}: {os.fsdecode(exc.stderr).strip()}') from exc


def _repo(path):
    path = Path(path).resolve(strict=True)
    if Path(os.fsdecode(_git(path, 'rev-parse', '--show-toplevel')).strip()).resolve() != path:
        raise WorkspaceError(f'Not a Git repository root: {path}')
    return path


def _head(cwd):
    return _git(cwd, 'rev-parse', '--verify', 'HEAD').strip().decode('ascii')


def _git_path(cwd, option):
    path = Path(os.fsdecode(_git(cwd, 'rev-parse', option)).strip())
    return str((cwd / path).resolve())


def _task_dir(root, task_id):
    if not isinstance(task_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', task_id):
        raise WorkspaceError('Invalid task ID')
    root = Path(root).resolve()
    task = root / task_id
    if task.is_symlink():
        raise WorkspaceError('Task directory is a symlink')
    return task


def _branch(task_id):
    return f'openrig/task/{task_id}'


def _gitlinks(cwd):
    """Read submodule baseline from the currently checked-out commit."""
    for record in _git(cwd, 'ls-tree', '-rz', 'HEAD').split(b'\0'):
        if not record:
            continue
        header, name = record.split(b'\t', 1)
        mode, kind, revision = header.split()
        if mode == b'160000':
            yield Path(os.fsdecode(name)), revision.decode('ascii')


def _prepare_submodules(source, target, branch):
    for name, revision in _gitlinks(target):
        module = source / name
        dest = target / name
        # An absent checkout cannot supply a reliable local baseline. Fail
        # before guessing a remote URL or changing the original project.
        if module.is_symlink() or not module.is_dir():
            raise WorkspaceError(f'Submodule checkout unavailable: {module}')
        module = _repo(module)
        if dest.is_symlink() or (dest.exists() and any(dest.iterdir())):
            raise WorkspaceError(f'Unexpected submodule destination: {dest}')
        _git(module, 'cat-file', '-e', f'{revision}^{{commit}}')
        _git(target, 'clone', '--no-hardlinks', '--no-checkout', '--', str(module), str(dest))
        _git(dest, 'checkout', '-b', branch, revision)
        _prepare_submodules(module, dest, branch)


def prepare(root: Path, task_id: str, project: Path) -> Path:
    """Create or recover a complete task-owned worktree at a pinned HEAD."""
    project = _repo(project)
    task = _task_dir(root, task_id)
    if project == task or project in task.parents:
        raise WorkspaceError('Task workspace must be outside the source repository')
    task.parent.mkdir(parents=True, exist_ok=True)
    try:
        task.mkdir(mode=0o700)
    except FileExistsError:
        return verify_owner(root, task_id, project)

    target = task / 'worktree'
    revision = _head(project)
    branch = _branch(task_id)
    _git(project, 'worktree', 'add', '-b', branch, str(target), revision)
    _prepare_submodules(project, target, branch)
    owner = {
        'task_id': task_id, 'project': str(project), 'worktree': str(target),
        'baseline': revision, 'branch': branch,
        'git_dir': _git_path(target, '--git-dir'),
        'common_dir': _git_path(target, '--git-common-dir'),
    }
    temp = task / 'owner.json.tmp'
    temp.write_text(json.dumps(owner, sort_keys=True) + '\n', encoding='utf-8')
    os.replace(temp, task / 'owner.json')
    return verify_owner(root, task_id, project)


def verify_owner(root: Path, task_id: str, project=None) -> Path:
    """Validate a task's completed ownership record before reuse or stop."""
    task = _task_dir(root, task_id)
    target = task / 'worktree'
    marker = task / 'owner.json'
    if marker.is_symlink() or target.is_symlink():
        raise WorkspaceError('Invalid workspace ownership path')
    try:
        owner = json.loads(marker.read_text(encoding='utf-8'))
        original = _repo(Path(owner['project']))
        expected = {
            'task_id': task_id, 'project': str(original), 'worktree': str(target),
            'branch': _branch(task_id),
            'git_dir': _git_path(_repo(target), '--git-dir'),
            'common_dir': _git_path(original, '--git-common-dir'),
        }
        if any(owner.get(key) != value for key, value in expected.items()):
            raise WorkspaceError('Workspace ownership mismatch')
        if project is not None and original != _repo(project):
            raise WorkspaceError('Workspace project mismatch')
        if owner['git_dir'] == owner['common_dir']:
            raise WorkspaceError('Workspace is not a linked worktree')
        if _git_path(target, '--git-common-dir') != owner['common_dir']:
            raise WorkspaceError('Workspace repository mismatch')
        if _git(target, 'symbolic-ref', 'HEAD').strip() != f"refs/heads/{owner['branch']}".encode():
            raise WorkspaceError('Workspace branch mismatch')
        _git(target, 'cat-file', '-e', f"{owner['baseline']}^{{commit}}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise WorkspaceError('Workspace ownership missing or unreadable') from exc
    return target


def _field(hasher, value):
    hasher.update(len(value).to_bytes(8, 'big'))
    hasher.update(value)


def _file_digest(cwd, name):
    path = cwd / os.fsdecode(name)
    for parent in path.parents:
        if parent == cwd:
            break
        if parent.is_symlink():
            raise WorkspaceError(f'File path crosses symlink: {path}')
    try:
        before = path.lstat()
    except FileNotFoundError:
        return b'missing'
    if stat.S_ISLNK(before.st_mode):
        return b'symlink:' + os.fsencode(os.readlink(path))
    if not stat.S_ISREG(before.st_mode):
        raise WorkspaceError(f'Unsupported workspace path type: {path}')
    hasher = hashlib.sha256()
    with path.open('rb') as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b''):
            hasher.update(data)
    after = path.lstat()
    if before != after:
        # atime changes from reading do not alter evidence.
        attrs = ('st_ino', 'st_dev', 'st_mode', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
        if any(getattr(before, attr) != getattr(after, attr) for attr in attrs):
            raise WorkspaceError(f'Workspace file changed while hashing: {path}')
    return b'file:' + str(before.st_mode & 0o111).encode() + b':' + hasher.digest()


def digest(cwd: Path) -> str:
    """Hash HEAD, index, tracked and non-ignored untracked content recursively."""
    cwd = _repo(cwd)
    hasher = hashlib.sha256()
    head = _head(cwd).encode()
    index = _git(cwd, 'ls-files', '--stage', '-z')
    untracked = _git(cwd, 'ls-files', '--others', '--exclude-standard', '-z')
    _field(hasher, b'openrig-workspace-v1')
    _field(hasher, head)
    _field(hasher, index)
    _field(hasher, untracked)
    paths = {}
    for record in index.split(b'\0'):
        if record:
            header, name = record.split(b'\t', 1)
            mode, _, _ = header.split()
            paths[name] = paths.get(name, False) or mode == b'160000'
    for name in untracked.split(b'\0'):
        if name:
            paths.setdefault(name, False)
    for name, module in sorted(paths.items()):
        _field(hasher, name)
        if module:
            target = cwd / os.fsdecode(name)
            if target.is_symlink() or not target.is_dir():
                raise WorkspaceError(f'Submodule checkout unavailable: {target}')
            _field(hasher, b'submodule:' + digest(target).encode())
        else:
            _field(hasher, _file_digest(cwd, name))
    if (head != _head(cwd).encode()
            or index != _git(cwd, 'ls-files', '--stage', '-z')
            or untracked != _git(cwd, 'ls-files', '--others', '--exclude-standard', '-z')):
        raise WorkspaceError('Workspace changed while hashing')
    return hasher.hexdigest()

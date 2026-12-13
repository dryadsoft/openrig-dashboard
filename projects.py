"""Machine-local project choices for Dashboard assignments."""
import json
import os
from pathlib import Path
import tempfile

import localrig as policy
from localrig import Notice


def valid_path(value):
    return isinstance(value, str) and value.isprintable() and Path(value).is_absolute()


def resolve(value):
    try:
        path = Path(value).expanduser()
        if valid_path(str(path)) and path.is_dir():
            canonical = str(path.resolve(strict=True))
            if valid_path(canonical):
                return canonical
    except (OSError, ValueError, RuntimeError):
        pass
    raise Notice('폴더를 확인하세요 · 절대 경로 또는 ~/ 경로를 사용하세요')


def load():
    try:
        data = json.loads((policy.CONFIG / 'projects.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None, []
    except (OSError, ValueError):
        raise Notice('projects.json 읽기 실패 · P로 다시 선택하세요')
    if isinstance(data, dict):
        selected, extra = data.get('selected'), data.get('extra', [])
        if (selected is None or valid_path(selected)) and isinstance(extra, list) and all(map(valid_path, extra)):
            return selected, extra
    raise Notice('projects.json 형식 오류 · P로 다시 선택하세요')


def save(selected, extra):
    directory = policy.CONFIG
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, delete=False) as f:
        try:
            json.dump(dict(selected=selected, extra=extra), f, ensure_ascii=False)
            f.close()
            os.replace(f.name, directory / 'projects.json')
        finally:
            Path(f.name).unlink(missing_ok=True)


def children(folder):
    try:
        return [p for p in folder.iterdir() if not p.name.startswith('.')
                and p.name not in ('node_modules', 'vendor', 'build', 'dist', 'Pods')
                and not p.is_symlink() and p.is_dir() and str(p).isprintable()]
    except OSError:
        return []


def discover(root):
    # Stop at repository boundaries, except for app workspaces and submodules.
    def visit(folder, depth):
        if (folder / '.git').exists():
            yield str(folder)
            apps = folder / 'apps'
            if not apps.is_symlink():
                for app in children(apps):
                    if (app / '.git').exists() or (app / 'package.json').is_file():
                        yield str(app)
            return
        if depth:
            for child in children(folder):
                yield from visit(child, depth - 1)
    return sorted(set(visit(root, 3)), key=str.casefold)


def task(selected, body):
    if selected is None:
        return body
    if resolve(selected) != selected:
        raise Notice('프로젝트 경로가 변경되었습니다 · P로 다시 선택하세요')
    return f'프로젝트 경로: {selected}\n작업 요청: {body}'

"""Read bounded project context and apply validated edits in an owned worktree."""
import difflib
import json
import os
from pathlib import Path
import re
import tempfile

from team_batch import SECRET, UNSAFE
from team_rig import require
from team_workspace import _git, digest

LIMIT = 512*1024
TYPES = set('md txt json js jsx ts tsx mjs cjs py go swift kt css html rs java c cpp h hpp cs rb php sh sql yaml yml toml xml vue svelte scss dart m mm gradle graphql proto'.split())


def allowed(name):
    return (isinstance(name,str) and name and name.isprintable() and len(name)<512 and
            not name.startswith(('/','-')) and '\\' not in name and ':' not in name and
            all(part and not part.startswith('.') for part in name.split('/')) and
            not UNSAFE.search(name) and not re.search('secret|credential|password|token|private.key|\\.env',name,re.I)
            and (Path(name).suffix.lower()[1:] in TYPES or Path(name).name in ('Makefile','Dockerfile')))


def safe_file(cwd,name):
    if not allowed(name):
        return False
    path = cwd/name
    return (path.resolve()==path and path.is_file() and path.stat().st_nlink==1
            and path.stat().st_size<=LIMIT)


def clean(raw,limit=LIMIT):
    require(len(raw)<=limit and b'\0' not in raw and not SECRET.search(raw),'AGY 파일 크기·바이너리·민감 정보 확인 필요')
    return raw.decode()


def read(cwd,name):
    require(safe_file(cwd,name),'AGY 파일 경로 또는 유형 확인 필요')
    return clean((cwd/name).read_bytes())


def catalog(cwd):
    raw = _git(cwd,'ls-files','--cached','--others','--exclude-standard','-z')
    return sorted({n for n in raw.decode().split('\0') if allowed(n)})


def context(cwd,request,*,build=False):
    files = catalog(cwd)
    mentioned = [n for n in files if n in request]
    docs = [n for n in files if n=='AGENTS.md' or n.endswith('/AGENTS.md') and
            any(m.startswith(n[:-9]) for m in mentioned)]
    paths = sorted(files,key=lambda n:(n not in mentioned,n not in docs,n))
    selected = {}
    for name in dict.fromkeys(docs+mentioned+(paths[:12] if build and not mentioned else [])):
        if not safe_file(cwd,name) and name not in docs:
            continue
        if name not in docs and sum(len(v.encode()) for v in selected.values())+(cwd/name).stat().st_size>LIMIT:
            continue
        selected[name] = read(cwd,name)
        require(sum(len(v.encode()) for v in selected.values())<=LIMIT,'AGY 파일 문맥 한도 초과')
    return dict(files=paths[:200],file_count=len(paths),sources=selected)


def changes(cwd,base='HEAD',end=None,*,links=(),limit=8*LIMIT):
    refs = [base]+([end] if end else [])
    diff = ['diff','--no-ext-diff','--no-textconv','--no-renames']
    names = _git(cwd,*diff,'--name-only','-z',*refs,'--').decode().split('\0')[:-1]
    others = [] if end else _git(cwd,'ls-files','--others','--exclude-standard','-z').decode().split('\0')[:-1]
    require(all(n in links or allowed(n) for n in names+others),'AGY 검토할 수 없는 파일 포함')
    for rev in refs:
        if names:
            entries = _git(cwd,'--literal-pathspecs','ls-tree','-z',rev,'--',*names).split(b'\0')[:-1]
            for entry in entries:
                mode,name = entry.split(b'\t',1)
                require(mode.startswith((b'100644 ',b'100755 ')) or name.decode() in links,
                        'AGY 특수 파일 검토 불가')
    if not end:
        for n in names:
            if n not in links and os.path.lexists(cwd/n):
                require(safe_file(cwd,n),'AGY 검토 경로 오류')
    patch = clean(_git(cwd,*diff,*refs,'--'),limit)
    require('Binary files ' not in patch,'AGY 바이너리 검토 불가')
    for n in others:
        text = read(cwd,n)
        patch += '\nNew file '+n+'\n'+''.join(difflib.unified_diff([],text.splitlines(True),'/dev/null',n))
        require(len(patch.encode())<=limit,'AGY 검토 한도 초과')
    require(patch,'검토할 변경 없음')
    return names+others,patch


def replace(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            tmp.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o644)
            os.replace(tmp,path)
        finally:
            tmp.unlink(missing_ok=True)


def apply(cwd,request,context,data,baseline):
    edits = data.get('edits')
    if edits is None and 'before' in data and len(context['sources'])==1:
        edits = [dict(path=next(iter(context['sources'])),before=data['before'],after=data['after'])]
    require(isinstance(edits,list) and 1<=len(edits)<=64 and isinstance(data.get('summary'),str)
            and data['summary'].strip(),'AGY 변경 목록 또는 요약 누락')
    originals,updates = {},{}
    for edit in edits:
        name = edit['path']
        require(allowed(name) and Path(name).name not in ('AGENTS.md','LEARNED.md')
                and not name.startswith(('node_modules/','vendor/')),'AGY 수정 범위 확인 필요')
        path = cwd/name
        require(path.resolve()==path and not path.is_symlink(),'AGY 수정 경로 변경')
        if 'create' in edit:
            require(set(edit)=={'path','create'} and name not in originals and not path.exists()
                    and name not in catalog(cwd),'AGY 신규 파일 충돌')
            originals[name] = None
            updated = edit['create']
            for parent in path.parents:
                if parent==cwd:
                    break
                require(not (parent/'.git').exists(),'AGY 하위 저장소 변경 불가')
        else:
            require(set(edit)=={'path','before','after'} and name in context['sources'],
                    'AGY 수정 전에 파일 조회 필요')
            original = context['sources'][name]
            originals[name] = original
            old = updates.get(name,original)
            before,after = edit['before'],edit['after']
            require(isinstance(before,str) and before and isinstance(after,str) and before!=after
                    and old.count(before)==1,'AGY 치환 위치 불명확')
            updated = old.replace(before,after)
        require(isinstance(updated,str) and updated and updated!=originals[name],'AGY 빈 변경')
        clean(updated.encode())
        updates[name] = updated
    for name,text in updates.items():
        if name.endswith('.json'):
            json.loads(text)
    require(digest(cwd)==baseline,'AGY 수정 직전 작업 폴더 변경')
    done = []
    try:
        for name,text in updates.items():
            path = cwd/name
            path.parent.mkdir(parents=True,exist_ok=True)
            require(path.resolve()==path,'AGY 파일 경로 변경')
            if originals[name] is None:
                with path.open('xb') as out:
                    out.write(text.encode())
            else:
                require(read(cwd,name)==originals[name],'AGY 수정 대상 변경')
                replace(path,text.encode())
            done.append(name)
        _git(cwd,'diff','--check','HEAD','--')
        names,patch = changes(cwd)
        require(set(updates)<=set(names) and all(read(cwd,n)==s for n,s in updates.items()),
                'AGY 변경 누락 또는 Git 제외 파일')
        return dict(summary=data['summary']+' · '+str(len(updates))+' files · git diff --check PASS')
    except Exception:
        for name in reversed(done):
            if safe_file(cwd,name) and (cwd/name).read_bytes()==updates[name].encode():
                if originals[name] is None:
                    (cwd/name).unlink()
                else:
                    replace(cwd/name,originals[name].encode())
        raise

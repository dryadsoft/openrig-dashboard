"""Keep the official Dashboard's pj skill local to its unattended Master."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import localrig
import projects
import service_entry

ROOT = Path.home()/'.local/state/openrig-dashboard/teams'
PLUGIN = Path(__file__).resolve().parent
SKILL = 'skills/pj/SKILL.md'
ENTRY = '.codex/openrig-pj.py'
RECEIPT = '.openrig-pj.json'
TRUST = 'Master에서 /hooks 신뢰 상태를 확인하고 $pj를 입력하세요.'
OBSERVED = '.openrig-pj-observed'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(master, name):
    path = master/name
    if path.resolve()!=path or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError('연결 대상 경로 확인 필요 · '+name)
    return path


def merged_hook(raw, managed, repair):
    obj = projects._object(raw,{})
    hooks = obj.setdefault('hooks',{})
    if not isinstance(hooks,dict):
        raise ValueError('기존 hooks 설정 형식 확인 필요')
    groups = hooks.setdefault('UserPromptSubmit',[])
    if not isinstance(groups,list):
        raise ValueError('기존 UserPromptSubmit 설정 형식 확인 필요')
    # Use a stable path even when the service and interactive shells use different Pythons.
    command = 'python3 -IB "$HOME/.local/state/openrig-dashboard/teams/master/'+ENTRY+'" hook'
    group = dict(hooks=[dict(type='command',command=command,timeout=30)])
    matches = [g for g in groups if 'openrig-pj.py' in json.dumps(g)]
    if matches == [group]:
        return raw
    if matches or 'team_pj.py' in json.dumps(groups):
        raise ValueError('기존 pj 훅 변경 또는 중복 · 사용자 설정 보존')
    if managed and not repair:
        raise ValueError('pj 훅이 제거되었습니다 · 연결 복구에서 확인하세요')
    groups.append(group)
    return projects._encode(obj)


def plan(master, skill, repair=False):
    receipt = checked(master,RECEIPT)
    old = projects._read(receipt)
    record = projects._object(old,{})
    if old is not None and record.get('format')!=1:
        raise ValueError('pj 연결 기록 형식 확인 필요')
    target = {'format':1}
    changes = []
    for name,data in (('.agents/'+SKILL,skill),(ENTRY,(PLUGIN/'service_entry.py').read_bytes())):
        path = checked(master,name)
        before = projects._read(path)
        target[name] = digest(data)
        if before!=data:
            if before is not None and digest(before)!=record.get(name):
                raise ValueError('사용자 파일 보존 · '+name)
            changes.append((path,before,data))
    hooks = checked(master,'.codex/hooks.json')
    raw = projects._read(hooks)
    new = merged_hook(raw,old is not None,repair)
    if raw!=new:
        changes.append((hooks,raw,new))
    if record!=target:
        changes.append((receipt,old,projects._encode(target)))
    return changes


def apply(changes):
    done = []
    try:
        for path,before,after in changes:
            if before is not None:
                projects._backup(path,before)
            projects._write(path,after,before)
            done.append((path,before,after))
    except Exception:
        for path,before,after in reversed(done):
            if projects._read(path)!=after:
                continue
            if before is None:
                path.unlink()
            else:
                projects._write(path,before,after)
        raise


def synchronize(master,skill,*,write,repair=False):
    if master.resolve()!=master:
        raise ValueError('Master 경로 확인 필요')
    handle = os.open(master,os.O_RDONLY)
    try:
        fcntl.flock(handle,fcntl.LOCK_EX | fcntl.LOCK_NB)
        changes = plan(master,skill,repair)
        if changes and write:
            apply(changes)
        return [str(p.relative_to(master)) for p,_,_ in changes]
    finally:
        os.close(handle)


def official_skill():
    if service_entry.active_root(Path.home())!=PLUGIN:
        raise ValueError('활성 GitHub 플러그인에서 확인하세요')
    # active_root verifies the top-level Python modules. Read the nested skill from Git.
    return subprocess.check_output(['/usr/bin/git','-C',str(PLUGIN),'show','HEAD:'+SKILL],
                                   stderr=subprocess.PIPE,timeout=5)


def evidence(master):
    return digest((master/RECEIPT).read_bytes()+(master/'.codex/hooks.json').read_bytes()).encode()


def mark_used(master):
    # Never fail a submitted task because its optional status marker could not be saved.
    try:
        path = checked(master,OBSERVED)
        projects._write(path,evidence(master),projects._read(path))
    except (OSError,ValueError,localrig.Notice):
        pass


def inspect_link(*,write=False,repair=False,creating=False):
    master = ROOT/'master'
    owner = ROOT/'rigs/team-master/owner.json'
    if not owner.is_file() or not master.is_dir():
        return ['무인 Master 생성 시 자동 연결됩니다']
    if os.getenv('OPENRIG_SESSION_NAME'):
        return ['좌석 밖의 로컬 Dashboard에서 확인하세요']
    info = projects._object(projects._read(owner),{})
    if info.get('agy',{}).get('master'):
        return ['AGY Master · T → J에서 프로젝트 선택']
    if (info.get('unattended') is not True or info.get('roles')!=['master']
            or info.get('cwd')!=str(master) or owner.resolve()!=owner):
        return ['무인 Master 소유권 또는 작업 경로 확인 필요']
    if not creating and not (ROOT/'enabled').is_file():
        return ['Master 관리 비활성 · 연결 변경 없음']
    changes = synchronize(master,official_skill(),write=write,repair=repair)
    if changes:
        return ['Master $pj · '+('동기화 완료' if write else '연결 필요'),*changes,TRUST]
    marker = checked(master,OBSERVED)
    if projects._read(marker)==evidence(master):
        when = time.strftime('%Y-%m-%d %H:%M',time.localtime(marker.stat().st_mtime))
        return ['Master $pj · 연결 파일 최신','최근 명령 처리 · '+when]
    return ['Master $pj · 연결 파일 최신','명령 처리 기록 미확인',TRUST]


def auto_connect(*,creating=False):
    # A conflict must not prevent Master startup, service ticks or Dashboard access.
    try:
        return inspect_link(write=True,creating=creating)
    except Exception as exc:
        reason = str(exc) if isinstance(exc,(ValueError,localrig.Notice,RuntimeError)) else type(exc).__name__
        print('Master $pj 연결 보류 · '+reason[:200],file=sys.stderr)
        return ['Master $pj 연결 보류',reason[:200]]

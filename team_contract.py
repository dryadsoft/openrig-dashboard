"""One bounded repair for a verified Production Loop v3 delivery."""
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

import team_delivery
from team_delivery import require

BASE = 'docs/00_governance/multi-agent'
RUNS = BASE+'/runs'
NOTICE = '\n검증된 작업의 누락된 done-contract 한 건과 필요한 문서 이력 링크를 Master 검토 후 원본에 추가합니다. Git 실행은 별도 승인합니다.'
HISTORY = 'docs/history.md'
FIELDS = ('acceptance','exceptions','manual','risk','rollback','harness')


def notice(request):
    return NOTICE if team_delivery.intent(request)=='all-commit-push' else ''


def read(root, name):
    path = root/name
    require(path.resolve()==path and path.is_file() and path.stat().st_size<=2**21,
            '완료 문서 근거 파일 확인 필요 · '+name)
    return path.read_text(encoding='utf-8')


def history(root,target):
    """Match the project's generated execution-record list, with only one insertion."""
    path = root/HISTORY
    require(path.resolve()==path and path.is_file() and path.stat().st_nlink==1,
            '문서 이력 경로 확인 필요')
    raw = path.read_bytes()
    relative = target.removeprefix('docs/')
    title = Path(target).stem.replace('done-contract-','task-brief-',1)+' 완료 기록'
    link = f'- [{title}]({relative}) - `draft`\n'.encode()
    original = raw.replace(link,b'',1)
    require(relative.encode() not in original and b'## Execution records\n' in original,
            '기존 문서 이력 충돌')
    lines = original.splitlines(keepends=True)
    positions = [(i,m[1]) for i,line in enumerate(lines)
                 if (m:=re.search(rb'\]\((00_governance/multi-agent/runs/[^)]+)\)',line))]
    require(positions,'문서 이력 형식 확인 필요')
    index = next((i for i,name in positions if name>relative.encode()),positions[-1][0]+1)
    lines.insert(index,link)
    updated = b''.join(lines)
    require(raw in (original,updated),'문서 이력 순서 충돌')
    return original,updated


def verified(root,spec,run,original=None):
    folder = '.production-loop/runs/'+run+'/'
    records = [json.loads(read(root,folder+key+'.json')) for key in ('run','closure','verification')]
    meta,closure,check = records
    require(all(r['run_id']==run for r in records)
            and meta['execution_status']=='success' and meta['verification_status']=='passed'
            and meta['closure_status']=='closed' and closure['status']=='closed'
            and closure['outcome']=='verified' and check['recording_status']=='clear'
            and check['status']==check['checks_status']=='passed'
            and check['results'] and closure['checks']
            and all(x['status']=='passed' for x in check['results']+closure['checks']),
            'Production Loop 종료·검증 결과 확인 필요')
    require(meta['git_commit_after']==spec['repos'][-1]['head']
            and meta['fingerprint_version']==check['fingerprint_version']==3
            and meta['worktree_fingerprint_after']
            and meta['worktree_fingerprint_after']==check['worktree_fingerprint'],
            'Run 기준 커밋 또는 검증 지문 불일치')
    states = {}
    for repo in spec['repos']:
        for name,entry in repo['files'].items():
            key = str(Path(repo['path'])/name)
            path = root/key
            require(path.resolve()==path,'검증 경로 변경')
            if entry is None:
                require(not path.exists(),'삭제 파일 변경')
                states[key] = 'missing'
            else:
                require(path.is_file() and path.stat().st_size<=10*1024*1024,'검증 파일 확인 필요')
                prefix = f'file:{path.stat().st_mode & 0o111}\0'.encode()
                content = original if key==HISTORY and original is not None else path.read_bytes()
                states[key] = hashlib.sha256(prefix+content).hexdigest()
    require(len(check['verified_file_states'])==len(states) and dict(check['verified_file_states'])==states,
            'Run 검증 파일과 현재 변경 불일치 · 재검증 필요')
    return len(check['results']),hashlib.sha256(json.dumps(records,sort_keys=True).encode()).hexdigest()


def candidate(project,spec, *, installed=False):
    if not spec or spec.get('action')!='all-commit-push':
        return None
    root = Path(project)
    files = spec['repos'][-1]['files']
    keys = [m[1] for name in files if (m:=re.fullmatch(RUNS+r'/task-brief-(\d{8}-[a-z0-9][a-z0-9-]{0,90})\.md',name))]
    if not keys or not (root/'AGENTS.md').is_file() or 'done-contract' not in read(root,'AGENTS.md'):
        return None
    require(len(keys)==1,'여러 작업의 완료 문서는 개별 검토 필요')
    key = keys[0]
    target = f'{RUNS}/done-contract-{key}.md'
    dest = root/target
    require(dest.resolve()==dest,'완료 문서 경로 확인 필요')
    if not installed and dest.exists():
        require(dest.is_file(),'완료 문서 경로 충돌')
        return None
    require(target not in files and not team_delivery.git(root,'ls-files','--',target),
            '기존 완료 문서 삭제 또는 변경 확인 필요')
    brief,handoff = [f'{RUNS}/{kind}-{key}.md' for kind in ('task-brief','handoff')]
    require(files.get(brief) and files.get(handoff),'동일 작업의 계획서와 인계서 필요')
    ids = []
    for name in (brief,handoff):
        body = read(root,name)
        require('id: '+Path(name).stem in body,'작업 문서 ID 불일치')
        ids.append(set(re.findall(r'\bRUN-\d{8}-[A-Z0-9]{8}\b',body)))
    require(len(ids[0])==1 and ids[0]==ids[1],'단일 Production Run 연결 확인 필요')
    run = next(iter(ids[0]))
    original = None
    if (root/HISTORY).exists():
        require(files.get(HISTORY),'문서 이력이 기존 검증 범위에 없습니다')
        original,updated = history(root,target)
        if not installed:
            require((root/HISTORY).read_bytes()==original,'기존 이력 항목 확인 필요')
    try:
        count,signature = verified(root,spec,run,original)
    except (KeyError,TypeError,AttributeError,IndexError) as exc:
        raise ValueError('Production Loop 검증 기록 형식 확인 필요') from exc
    return dict(file=target,brief=brief,handoff=handoff,run=run,count=count,
                signature=signature,history=original is not None)


def check(task, *, installed=False):
    project,spec = task['project'],task['delivery']
    current = team_delivery.snapshot(project,spec['action'])
    info = task['contract']
    if installed:
        import team_batch
        require(read(Path(project),info['file'])==task['draft'],'완료 문서 변경 감지')
        # Normalize only the exact generated link and the unstaged document.
        original = json.loads(json.dumps(current))
        require(original['repos'][-1]['files'].pop(info['file'],None),'새 완료 문서가 Git 범위에 없습니다')
        if info['history']:
            history(Path(project),info['file'])
            original['repos'][-1]['files'][HISTORY] = spec['repos'][-1]['files'][HISTORY]
        original.pop('digest')
        require(team_batch.digest(original)==spec['digest'],'작성 중 다른 변경 감지')
    else:
        require(current==spec,'검토 이후 변경 감지 · Git 재검토 필요')
    require(candidate(project,spec,installed=installed)==info,'완료 문서 근거 변경')
    return current


def workspace(store,t,create=False):
    require(re.fullmatch('[0-9a-f]{16}',t['id']),'작업 ID 오류')
    path = store.root.resolve()/'contract-jobs'/t['id']
    require(path.resolve()==path,'문서 작업 경로 변경')
    if create:
        path.mkdir(mode=0o700,parents=True,exist_ok=True)
    require(path.is_dir() and (create or str(path)==t.get('cwd')),'문서 작업 폴더 확인 필요')
    return path


def render(t,data):
    info = t['contract']
    require(set(data)==set(FIELDS) and all(isinstance(v,str) and v.isprintable() and 3<=len(v.strip())<=800 and v.strip().lower() not in ('plain text','todo','tbd')
            and not re.search(r'(?i)https?://|/Users/|/home/|/private/|/tmp/|[<>\x60]|\]\(|ghp_|api[_-]?key|private key',v)
            for v in data.values()),'문서 초안에 누락·민감 정보 또는 허용되지 않은 형식')
    today = date.today().isoformat()
    return f"""---
id: {Path(info['file']).stem}
title: {Path(info['brief']).stem} 완료 기록
owner: platform
status: draft
source_of_truth: false
last_reviewed: {today}
tags: [multi-agent, done-contract]
related:
  - {info['brief']}
  - {info['handoff']}
---

# 작업 완료 기록

## Completion
- Ticket: {Path(info['brief']).stem}
- Production Run: {info['run']}
- Final owner: Master Lead (완료 문서 검토)
- Completion date: {today}

## Acceptance Check
- {data['acceptance']}

## Validation Outcome
- Run closure outcome: closed (verified), {info['count']}/{info['count']} PASS
- Acceptance exceptions: {data['exceptions']}
- Manual or external proof: {data['manual']}
- Harness audit verdict: {data['harness']}

## Release Risk
- Risk level: {data['risk']}
- Rollback notes: {data['rollback']}

## Delivery
- 하위 저장소 우선, 논리 단위별 커밋과 메시지는 Git 검토 및 승인 대기 중입니다.
- Delivery state: local-only
"""


def publish(t):
    require(hashlib.sha256(t['draft'].encode()).hexdigest()==t['frozen'],'승인한 초안 변경 감지')
    dest = Path(t['project'])/t['contract']['file']
    if not dest.exists():
        check(t)
        with tempfile.NamedTemporaryFile(dir=dest.parent,mode='w',encoding='utf-8') as tmp:
            tmp.write(t['draft'])
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name,dest)
    current = check(t,installed=True)
    if t['contract']['history']:
        root = Path(t['project'])
        path = root/HISTORY
        original,updated = history(root,t['contract']['file'])
        if path.read_bytes()!=updated:
            with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
                tmp.write(updated)
                tmp.flush()
                os.fsync(tmp.fileno())
            try:
                os.chmod(tmp.name,stat.S_IMODE(path.stat().st_mode))
                require(path.read_bytes()==original,'이력 편집 감지 · 덮어쓰기 중단')
                os.replace(tmp.name,path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
            current = check(t,installed=True)
        require(path.read_bytes()==updated,'이력 반영 실패')
    return current


def start(store,t,result):
    info = t['contract']
    require(set(result)=={'repair','digest','proof'} and result['repair']=='done-contract'
            and result['digest']==t['delivery']['digest'] and isinstance(result['proof'],str)
            and result['proof'].strip() and not t.get('repair_started'),'완료 문서 보완 승인 확인 필요')
    check(t)
    return store.plan(t['id'],'docs','normal','기존 증거만 사용해 완료 문서 한 건 작성',
                      checks=['docs:verify'],resources=['contract:'+t['project']],
                      scope=dict(route='contract',file=info['file'],proof=result['proof']))


def advance(manager,t):
    store = manager.store
    if t['state']=='contract_publish':
        try:
            spec = publish(t)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            return store.save(t,'contract_hold',state='contract_hold',
                              error=str(exc)[:160]+' · 원본과 문서 확인 후 C로 종료')

        return store.save(t,'contract_added',state='inbox',route='git',phase=None,sent=[],
                          contract_added=t['contract'],contract_source=t['delivery'],contract=None,attempt=t['attempt']+1,
                          delivery=spec,review=None,scope={},resources=[])
    if t['state']=='closing':
        snapshot = manager.rig.stop(t['name'])
        return store.save(t,'contract_stopped',state='contract_publish',snapshot=snapshot)
    require(manager.rig.status(t['name'])=='ready','문서 작성 좌석 확인 필요')
    if t['state']=='dispatch':
        t = store.save(t,'contract_build',state='running',phase='build',sent=[],repair_started=True)
    phase = t['phase']
    t,data = manager.exchange(t,phase,'build' if phase=='build' else 'master')
    if not data:
        return
    try:
        require(not data.get('escalate'),'담당 좌석이 문서 보완을 보류했습니다')
        check(t)
        if phase=='build':
            data.pop('lesson',None)
            draft = render(t,data)
            return store.save(t,'contract_draft',state='evaluation',phase='verdict',draft=draft,
                              frozen=hashlib.sha256(draft.encode()).hexdigest())
        require(data.get('verdict')=='approve' and data.get('digest')==t['frozen']
                and isinstance(data.get('reason'),str) and data['reason'].strip(),
                'Master 완료 문서 승인 보류')
        return store.save(t,'contract_approved',state='closing',approval=data['reason'])
    except (ValueError,KeyError,OSError,TypeError) as exc:
        return store.save(t,'contract_blocked',state='interrupted',error=str(exc)[:180])


def verify_added(t):
    source = dict(t,delivery=t['contract_source'],contract=t['contract_added'])
    current = check(source,installed=True)
    info = source['contract']
    if info['history']:
        root = Path(t['project'])
        require((root/HISTORY).read_bytes()==history(root,info['file'])[1],'문서 이력 링크 확인 필요')
    require(current==t['delivery'],'완료 문서 검증 중 범위 변경 · 재검토 필요')

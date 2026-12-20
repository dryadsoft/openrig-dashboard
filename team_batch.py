"""Reviewed worktree delivery, children first. No model-supplied commands or Git options."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

from team_delivery import EmptyScope, git, repository, require

UNSAFE = re.compile(r'(?i)(^|/)(?:\.env(?:\.|$)|\.npmrc$|\.netrc$|id_(?:rsa|ed25519)|credentials|'
                    r'node_modules/|dist/|build/|\.git(?:/|modules$)|\.DS_Store$)|'
                    r'\.(?:pem|key|p12|jks|keystore|ipa|apk|aab|bundle|pyc)$')
SECRET = re.compile(rb'-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:ghp_|github_pat_|sk-live-|AKIA)[A-Za-z0-9_]{16,}')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def entries(path, names, revision=None):
    args = ['ls-tree',revision] if revision else ['ls-files','--stage']
    result = {}
    for row in git(path,*args,'-z','--',*names).split('\0')[:-1]:
        meta,name = row.split('\t',1)
        mode,second,third = meta.split()
        require(revision or third=='0','병합 충돌 해결 필요')
        result[name] = [mode,third if revision else second]
    return result


def blob(path, name):
    item = path/name
    require(item.resolve()==item and not item.is_symlink(), '심볼릭 링크 직접 검토 필요 · '+name)
    if not item.exists():
        return None
    require(item.is_file() and item.stat().st_size<=10*1024*1024,'대용량 또는 특수 파일 직접 검토 필요 · '+name)
    raw = item.read_bytes()
    require(b'\0' not in raw and not SECRET.search(raw),'바이너리 또는 민감 정보 직접 검토 필요 · '+name)
    return ['100755' if item.stat().st_mode & 0o100 else '100644',
            git(path,'hash-object','--no-filters','--',name)]


def collect(root, path, action, repos):
    require(Path(git(path,'rev-parse','--show-toplevel')).resolve()==path,'저장소 경로 확인 필요')
    status = git(path,'status','--porcelain=v1','-z','--no-renames','-uall','--ignore-submodules=none')
    changes = {line[3:]:line[:2] for line in status.split('\0')[:-1]}
    if not changes:
        raise EmptyScope('변경 파일 없음 · 기존 커밋은 푸시로 따로 요청하세요')
    for name in changes:
        require(name.isprintable() and not Path(name).is_absolute() and '..' not in Path(name).parts,
                '파일 경로 직접 확인 필요')
        require(not UNSAFE.search(name),'민감 파일·생성물 검토 필요 · '+name)
    require(len(status.encode())<=16000,'변경 목록이 너무 큽니다. 범위를 나눠주세요')
    spec = repository(path,action)
    spec.pop('digest')
    index = entries(path,changes)
    before = entries(path,changes,'HEAD')
    files,links = {},{}
    for name,code in sorted(changes.items()):
        item = path/name
        if any(info and info[0]=='160000' for info in (index.get(name),before.get(name))):
            require(index.get(name)==before.get(name) and item.resolve()==item and item.is_dir()
                    and git(item,'rev-parse','HEAD')==before[name][1]
                    and Path(git(item,'rev-parse','--show-superproject-working-tree')).resolve()==path,
                    '서브모듈 기준점 또는 연결 확인 필요 · '+name)
            collect(root,item,action,repos)
            links[name] = str(item.relative_to(root))
        else:
            require(code=='??' or ' ' in code,'부분 스테이징 또는 충돌 확인 필요 · '+name)
            files[name] = blob(path,name)
            if code[0]!=' ' and code!='??':
                require(index.get(name)==files[name],'스테이징 내용과 작업 파일 불일치 · '+name)
    git(path,'diff','--check','HEAD','--')
    spec.update(path=str(path.relative_to(root)),files=files,links=links,index=digest(index))
    repos.append(spec)


def capture(project,action):
    root = Path(project)
    repos = []
    collect(root,root,action,repos)
    spec = dict(action=action,repos=repos,checks=required_checks(root))
    require(len(json.dumps(spec,ensure_ascii=False).encode())<=16000,'검토 범위를 나눠주세요')
    spec['digest'] = digest(spec)
    return spec


def required_checks(root):
    checks = ['review','tests']
    guide = root/'AGENTS.md'
    if guide.is_file() and not guide.is_symlink():
        rules = guide.read_text()
        for key in ('scope:audit','quality:delivery','Production Loop','docs:verify'):
            if key in rules:
                checks.append(key)
    return checks


def validate(spec, result):
    require(set(result)=={'digest','groups','checks'} and result['digest']==spec['digest'],
            '검토 대상 또는 응답 형식 변경')
    validate_checks(spec['checks'],result['checks'])
    validate_groups(spec,result['groups'])


def validate_checks(required, checks):
    require(isinstance(checks,dict) and set(required)<=set(checks),'필수 검사 결과 누락')
    for name,entry in checks.items():
        require(isinstance(entry,dict) and entry.get('status')=='PASS'
                and isinstance(entry.get('proof'),str) and entry['proof'].strip()
                and entry['proof'].strip().lower() not in ('actual evidence','pass','ok','todo','n/a'),
                '미통과 검사 · '+name)


def validate_groups(spec, groups):
    require(isinstance(groups,list) and groups,'논리별 커밋 계획 누락')
    remaining = {r['path']:set(r['files'])|set(r['links']) for r in spec['repos']}
    for group in groups:
        require(isinstance(group,dict) and set(group)=={'repo','files','subject'},'커밋 계획 형식 확인 필요')
        repo,names,subject = group['repo'],group['files'],group['subject']
        require(isinstance(repo,str) and repo in remaining and isinstance(subject,str)
                and subject.isprintable() and 0<len(subject.strip())<=160 and subject.strip()==subject
                and isinstance(names,list) and names,'저장소·제목·파일 확인 필요')
        for name in names:
            require(isinstance(name,str) and name in remaining[repo],'검토 범위 외 파일 또는 중복')
            remaining[repo].remove(name)
    require(not any(remaining.values()),'검토 파일 누락')


def describe(task):
    spec = task['delivery']
    validate(spec,task['review'])
    lines = [task['project'],spec['action']+' · 미추적 파일 포함']
    if task.get('progress'):
        lines.extend(['이미 확인한 작업 · 커밋 반복 안 함',*task['progress'],'원격 확인 후 남은 작업만 실행'])
    steps = remaining(task)
    for repo,head,groups in steps:
        lines.append(repo['path']+' · '+repo['branch']+' · '+head[:12])
        if 'remote' in repo:
            url = git(Path(task['project'])/repo['path'],'remote','get-url','--push','origin')
            lines.append('origin → '+re.sub(r'://[^/]*@','://',url).split('?')[0]+' '+repo['ref'])
        for group in groups:
            lines.append('  '+group['subject'])
            for n in group['files']:
                label = '하위 커밋' if n in repo['links'] else '삭제' if repo['files'][n] is None else '반영'
                lines.append('    '+label+' · '+n)
    lines.append('Master 검증 근거')
    lines.extend(name+' · '+v['proof'] for name,v in task['review']['checks'].items())
    return '\n'.join(lines)


def verify_target(path,repo,head, *, allow_sent=False):
    require(git(path,'rev-parse','HEAD')==head and
            git(path,'symbolic-ref','HEAD')=='refs/heads/'+repo['branch'],'HEAD 또는 브랜치 변경 감지')
    if 'remote' in repo:
        url = git(path,'remote','get-url','--push','--all','origin')
        require(hashlib.sha256(url.encode()).hexdigest()==repo['remote']
                and url==git(path,'remote','get-url','--all','origin'),'원격 주소 변경 감지')
        remote = git(path,'ls-remote','--exit-code','origin',repo['ref']).split()
        if allow_sent and remote==[head,repo['ref']]:
            return True
        require(remote==[repo['base'],repo['ref']],'원격 기준점 변경 감지')
    return False


def commit_group(path,repo,group,head,heads):
    names = group['files']
    expected = {}
    for name in names:
        if name in repo['links']:
            expected[name] = ['160000',heads[repo['links'][name]]]
            require(git(path/name,'rev-parse','HEAD')==expected[name][1],'하위 저장소 변경 감지')
        else:
            require(blob(path,name)==repo['files'][name],'승인 이후 파일 변경 · '+name)
            if repo['files'][name] is not None:
                expected[name] = repo['files'][name]
    require(git(path,'rev-parse','HEAD')==head and git(path,'symbolic-ref','--short','HEAD')==repo['branch'],
            '커밋 기준점 변경 감지')
    # --only preserves staged paths belonging to subsequent groups.
    staged = entries(path,names)
    unstaged = [n for n in names if n in expected or n in staged]
    if unstaged:
        git(path,'add','-A','--',*unstaged)
    require(entries(path,names)==expected,'스테이징 결과 변경 · 인덱스 확인 필요')
    git(path,'diff','--cached','--check','HEAD','--',*names)
    git(path,'commit','--only','-m',group['subject'],'--',*names)
    new = git(path,'rev-parse','HEAD')
    changed = git(path,'diff','--no-renames','--name-only','-z',head,new,'--').split('\0')[:-1]
    require(set(changed)==set(names) and entries(path,names,new)==expected
            and git(path,'rev-list','--parents','-n','1',new)==new+' '+head
            and git(path,'log','-1','--format=%s',new)==group['subject'],'커밋 결과 불일치 · 푸시 중지')
    return new


def remaining(task):
    # A durable receipt, never a model response, is the only reason to skip a commit.
    root = Path(task['project'])
    spec = task['delivery']
    require(digest({k:v for k,v in spec.items() if k!='digest'})==spec['digest'],'승인 기록 손상')
    validate(spec,task['review'])
    steps = []
    for repo in spec['repos']:
        label = repo['path']
        path = root/label
        groups = [g for g in task['review']['groups'] if g['repo']==label]
        commits = [x.rsplit(' ',1)[-1] for x in task.get('progress',[])
                   if x.rsplit(' ',1)[0]==label+' commit']
        groups = groups[len(commits):]
        head = commits[-1] if commits else repo['head']
        require(path.resolve()==path and git(path,'rev-parse','HEAD')==head
                and git(path,'symbolic-ref','--short','HEAD')==repo['branch'],'저장소 또는 브랜치 변경')
        if task.get('progress'):
            pending = {n for group in groups for n in group['files']}
            raw = git(path,'status','--porcelain=v1','-z','--no-renames','-uall','--ignore-submodules=none')
            changes = {line[3:]:line[:2] for line in raw.split('\0')[:-1]}
            require(set(changes)==pending,'승인 이후 변경 목록 불일치 · 직접 검토 필요')
            for name,code in changes.items():
                require(code=='??' or ' ' in code,'부분 스테이징 확인 필요')
                if name in repo['files']:
                    require(blob(path,name)==repo['files'][name],'승인 이후 파일 변경 · '+name)
        steps.append((repo,head,groups))
    return steps


def deliver(store,task):
    root = Path(task['project'])
    spec = task['delivery']
    heads,progress = {},list(task.get('progress',[]))
    try:
        steps = remaining(task)
        for repo,head,groups in steps:
            verify_target(root/repo['path'],repo,head,allow_sent=not groups)
        if not progress:
            require(capture(str(root),spec['action'])==spec,'승인 이후 변경 감지')
        for repo,head,groups in steps:
            label = repo['path']
            path = root/label
            sent = verify_target(path,repo,head,allow_sent=not groups)
            require(sent or label+' push '+head not in progress,'기존 푸시 결과 변경 · 직접 검토 필요')
            for group in groups:
                head = commit_group(path,repo,group,head,heads)
                progress.append(label+' commit '+head)
                task = store.save(task,'git_commit',progress=list(progress))
            if 'remote' in repo and not sent:
                verify_target(path,repo,head)
                git(path,'-c','remote.origin.mirror=false','push','--no-follow-tags',
                    '--recurse-submodules=no','origin',head+':'+repo['ref'])
                require(git(path,'ls-remote','--exit-code','origin',repo['ref']).split()==[head,repo['ref']],
                        '원격 반영 미확인')
            if 'remote' in repo and label+' push '+head not in progress:
                progress.append(label+' push '+head)
                task = store.save(task,'git_push',progress=list(progress))
            heads[label] = head
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        return store.save(task,'git_uncertain',state='git_check',
                          error=str(exc)[:140]+' · 진행 기록과 인덱스·원격 확인 필요 · 자동 재실행 안 함')
    return store.save(task,'stopped',state='archived',report=spec['action']+' 완료 · '+heads['.'],
                      frozen=heads['.'],result=dict(digest=heads['.'],summary=progress))

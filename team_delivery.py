"""Explicit dashboard approval for one reviewed Git index or existing HEAD."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import localrig
import projects


def intent(request):
    text = re.sub(r'\s+', '', request.lower()).strip('.!')
    text = re.sub(r'(진행해줘|진행해|해줘|해주세요|진행)$', '', text)
    return {'커밋':'commit','커밋푸시':'commit-push','커밋후푸시':'commit-push','푸시':'push',
            'commit':'commit','commit-push':'commit-push','commitpush':'commit-push',
            'push':'push'}.get(text.lstrip('$'))


def git(project, *args):
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_TERMINAL_PROMPT'] = '0'
    try:
        result = subprocess.run(['git','-C',str(project),*args],env=env,stdin=subprocess.DEVNULL,
                                capture_output=True,timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Git 응답 시간 초과') from exc
    if result.returncode:
        raise ValueError('Git '+args[0]+' 실패 · 저장소와 인증 상태 확인 필요')
    return result.stdout.decode().rstrip('\n')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def snapshot(project, action):
    localrig.local_only()
    require(action in ('commit','commit-push','push'),'Git 작업 확인 필요')
    require(project in projects.load()[1] and str(Path(project).resolve(strict=True))==project
            and str(Path(git(project,'rev-parse','--show-toplevel')).resolve())==project,
            '등록된 저장소 루트 확인 필요')
    branch = git(project,'symbolic-ref','--short','HEAD')
    require(git(project,'symbolic-ref','HEAD')=='refs/heads/'+branch,'현재 브랜치 확인 필요')
    head = git(project,'rev-parse','HEAD')
    require(branch.isprintable() and not branch.startswith('-'),'브랜치 확인 필요')
    for marker in ('MERGE_HEAD','CHERRY_PICK_HEAD','REVERT_HEAD','rebase-apply','rebase-merge','sequencer'):
        require(not (Path(project)/git(project,'rev-parse','--git-path',marker)).exists(),
                '진행 중인 Git 작업 확인 필요')
    result = dict(action=action,branch=branch,head=head)
    if action in ('commit','commit-push'):
        names = git(project,'diff','--cached','--no-renames','--name-only','-z','HEAD','--').split('\0')[:-1]
        require(names and all(n.isprintable() for n in names),'스테이징된 파일을 확인하세요')
        require(not any(re.search(r'(?i)(^|/)(\.env($|\.)|id_rsa|credentials)|\.(pem|key|p12)$',n)
                        for n in names),'민감 파일 포함 가능성 · 직접 검토 필요')
        git(project,'diff','--cached','--check','HEAD','--')
        result.update(files=names,tree=git(project,'write-tree'))
    if action in ('push','commit-push'):
        ref = 'refs/heads/'+branch
        require(git(project,'rev-parse','--symbolic-full-name','@{u}')=='refs/remotes/origin/'+branch,
                '같은 이름의 origin 추적 브랜치가 필요합니다')
        url = git(project,'remote','get-url','--push','--all','origin')
        require(url.isprintable() and url==git(project,'remote','get-url','--all','origin')
                and not url.startswith('-') and '::' not in url,'단일 origin 주소 확인 필요')
        base = git(project,'rev-parse','@{u}')
        require(git(project,'merge-base',head,base)==base,'원격 브랜치 분기 확인 필요')
        require((base==head)==(action=='commit-push'),'기존 미푸시 커밋은 별도 푸시로 처리하세요')
        result.update(remote=hashlib.sha256(url.encode()).hexdigest(),ref=ref,base=base)
        if action=='push':
            commits = git(project,'rev-list',base+'..'+head).splitlines()
            require(bool(commits),'푸시할 커밋을 확인하세요')
            result.update(commits=commits)
    require(len(json.dumps(result,ensure_ascii=False).encode())<=16000,'검토 대상이 너무 큽니다. 요청을 나눠주세요')
    result['digest'] = hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
    return result


def preview(task):
    spec = task['delivery']
    project = task['project']
    require(not os.getenv('OPENRIG_SESSION_NAME'),'로컬 Dashboard에서만 승인 가능합니다')
    require(task['state']=='git_review' and spec['action']==intent(task['request'])
            and snapshot(project,spec['action'])==spec,'Git 대상 변경 · 다시 요청하세요')
    lines = [project,spec['action']+' · '+spec['branch'],spec['head']]
    if 'tree' in spec:
        lines.extend([task['subject'],'스테이징된 파일',*spec['files']])
    if 'remote' in spec:
        url = git(project,'remote','get-url','--push','origin')
        lines.extend(['origin → '+re.sub(r'://[^/]*@','://',url).split('?')[0],
                      spec['ref'],*spec.get('commits',[])])
    lines.extend(['Master 검토 근거',task['reason']])
    return '\n'.join(lines)


def execute(store, task):
    """Only called by the foreground UI after the user approves the displayed snapshot."""
    preview(task)
    spec = task['delivery']
    project = task['project']
    saved = store.save(task,'git_authorized',state='git_running',git_pid=os.getpid())
    head = spec['head']
    try:
        if 'remote' in spec:
            remote = git(project,'ls-remote','--exit-code','origin',spec['ref']).split()
            require(remote==[spec['base'],spec['ref']],'원격 변경 감지')
        require(snapshot(project,spec['action'])==spec,'Git 대상 변경 감지')
        if 'tree' in spec:
            git(project,'commit','-m',task['subject'])
            head = git(project,'rev-parse','HEAD')
            require(git(project,'rev-parse',head+'^{tree}')==spec['tree']
                    and git(project,'rev-list','--parents','-n','1',head)==head+' '+spec['head'],
                    '커밋 내용 변경 감지 · 푸시 중지')
            require(git(project,'log','-1','--format=%s',head)==task['subject'],'커밋 제목 변경 확인 필요')
        if 'remote' in spec:
            url = git(project,'remote','get-url','--push','--all','origin')
            require(hashlib.sha256(url.encode()).hexdigest()==spec['remote']
                    and git(project,'symbolic-ref','--short','HEAD')==spec['branch']
                    and git(project,'rev-parse','HEAD')==head,'푸시 대상 변경')
            git(project,'-c','remote.origin.mirror=false','push','--no-follow-tags','--recurse-submodules=no','origin',head+':'+spec['ref'])
            require(git(project,'ls-remote','--exit-code','origin',spec['ref']).split()==[head,spec['ref']],
                    '원격 커밋 미확인')
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        return store.save(saved,'git_uncertain',state='git_check',error='자동 재실행 안 함 · HEAD와 원격 확인 필요 · '+
                          (str(exc) if isinstance(exc,ValueError) else type(exc).__name__))
    return store.save(saved,'stopped',state='archived',report=spec['action']+' 확인 · '+head,
                      frozen=head,result=dict(digest=head,summary=task['reason']))

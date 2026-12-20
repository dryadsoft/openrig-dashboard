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
    # Only explicit action requests may enter delivery. Never infer "all" from a bare commit.
    text = re.sub(r'\s+', '', request.lower()).strip('.!')
    text = re.sub(r'(?:진행|실행|처리|부탁)?(?:해줘|해주세요|해줘요|해|드립니다|합니다|해줄래)?$', '', text)
    text = text.removeprefix('$')
    action = r'(?:git)?(?:커밋|commit)(?:(?:후에?|하고|한뒤|한후|하고나서|및|이랑|해서|[-,→])?(?:git)?(?:푸시|푸쉬|push))?'
    if re.fullmatch(r'(?:git)?(?:푸시|푸쉬|push)', text):
        return 'push'
    if re.fullmatch(action,text):
        return 'commit-push' if text.endswith(('푸시','푸쉬','push')) else 'commit'
    scope = (r'(?:현재|지금|이번|작업한|프로젝트의|이프로젝트의|수정한|변경한|변경된|수정된|'
             r'변경사항|변경내용|변경분|변경파일|수정사항|파일들?|내용|사항|서브모듈|포함해서|포함|'
             r'까지|도|을|를|의|모두|전부|다|전체|all|changed|changes|files?)+')
    match = re.fullmatch('('+scope+')('+action+')',text)
    if not match:
        match = re.fullmatch('('+action+')('+scope+')',text)
        if not match:
            return None
        command,scope_text = match.groups()
    else:
        scope_text,command = match.groups()
    if re.search('모두|전부|전체|다|all|변경사항|변경분|변경내용|변경된파일|수정된파일|changes',scope_text):
        return 'all-commit-push' if command.endswith(('푸시','푸쉬','push')) else 'all-commit'
    return None


def git(project, *args):
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_TERMINAL_PROMPT='0',GIT_LITERAL_PATHSPECS='1',GIT_OPTIONAL_LOCKS='0')
    try:
        result = subprocess.run(['git','-C',str(project),*args],env=env,stdin=subprocess.DEVNULL,
                                capture_output=True,timeout=120)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Git 응답 시간 초과') from exc
    if result.returncode:
        command = 'push' if args[0]=='-c' and 'push' in args else args[0]
        help_text = {'commit':'커밋 훅과 인덱스 확인','push':'원격 변경·권한·훅 확인 후 대화에서 재개 검토',
                     'diff':'변경 내용과 공백 오류 확인','ls-remote':'원격 연결과 읽기 권한 확인'}
        raise ValueError('Git '+command+' 실패 · '+help_text.get(command,'저장소 상태 확인 필요'))
    return result.stdout.decode().rstrip('\n')


class EmptyScope(ValueError):
    """A previous Git request has no current files to approve."""


def require(ok, message):
    if not ok:
        raise ValueError(message)


def snapshot(project, action):
    localrig.local_only()
    require(action in ('commit','commit-push','push','all-commit','all-commit-push'),'Git 작업 확인 필요')
    require(project in projects.load()[1] and str(Path(project).resolve(strict=True))==project
            and str(Path(git(project,'rev-parse','--show-toplevel')).resolve())==project,
            '등록된 저장소 루트 확인 필요')
    if action.startswith('all-'):
        from team_batch import capture
        return capture(project,action)
    return repository(project,action)


def repository(project, action):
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
        if not names:
            raise EmptyScope('스테이징된 파일을 확인하세요')
        require(all(n.isprintable() for n in names),'스테이징된 파일을 확인하세요')
        require(not any(re.search(r'(?i)(^|/)(\.env($|\.)|id_rsa|credentials)|\.(pem|key|p12)$',n)
                        for n in names),'민감 파일 포함 가능성 · 직접 검토 필요')
        git(project,'diff','--cached','--check','HEAD','--')
        result.update(files=names,tree=git(project,'write-tree'))
    if action in ('push','commit-push','all-commit-push'):
        ref = 'refs/heads/'+branch
        require(git(project,'rev-parse','--symbolic-full-name','@{u}')=='refs/remotes/origin/'+branch,
                '같은 이름의 origin 추적 브랜치가 필요합니다')
        url = git(project,'remote','get-url','--push','--all','origin')
        require(url.isprintable() and url==git(project,'remote','get-url','--all','origin')
                and not url.startswith('-') and '::' not in url,'단일 origin 주소 확인 필요')
        base = git(project,'rev-parse','@{u}')
        require(git(project,'merge-base',head,base)==base,'원격 브랜치 분기 확인 필요')
        require((base==head)==(action!='push'),'기존 미푸시 커밋은 별도 푸시로 처리하세요')
        result.update(remote=hashlib.sha256(url.encode()).hexdigest(),ref=ref,base=base)
        if action=='push':
            commits = git(project,'rev-list',base+'..'+head).splitlines()
            require(bool(commits),'푸시할 커밋을 확인하세요')
            result.update(commits=commits)
    require(len(json.dumps(result,ensure_ascii=False).encode())<=16000,'검토 대상이 너무 큽니다. 요청을 나눠주세요')
    result['digest'] = hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
    return result


def retry_action(task):
    if task['state']=='git_proposed':
        return task.get('suggestion')
    if (task['state']=='git_review' or (task['state'] in ('planning','inbox') and task.get('error'))
            or (task['state']=='git_check' and not task.get('progress') and (task.get('git_hold') or 'repos' in (task.get('delivery') or {})))):
        return confirmed_action(task)


def confirmed_action(task):
    action = intent(task['request'])
    if action=='commit-push' and task.get('confirmed_scope')=='all-commit-push' and task.get('chat_expanded'):
        return 'all-commit-push'
    return action or task.get('confirmed_scope')


def inspect_scope(project, action):
    require(not os.getenv('OPENRIG_SESSION_NAME'),'로컬 Dashboard 전용입니다')
    return read_scope(project,action)


def read_scope(project,action):
    import team_batch
    import team_contract
    spec = snapshot(project,action)
    if 'repos' not in spec:
        # Check every outgoing change, including secrets deleted in a later commit.
        for revision in spec.get('commits',[None]):
            args = (['diff',spec['head'],spec['tree']] if revision is None else
                    ['diff-tree','--root','-m','-r','--no-commit-id',revision])
            flags = ['--no-renames','--no-textconv','--no-ext-diff']
            names = git(project,*args,*flags,'--name-only','-z','--').split('\0')[:-1]
            require(all(n.isprintable() and not team_batch.UNSAFE.search(n) for n in names),
                    '민감 파일 또는 생성물 확인 필요')
            diff = git(project,*args,*flags,'-p','--')
            require('Binary files ' not in diff and not team_batch.SECRET.search(diff.encode()),
                    '바이너리 또는 민감 정보 확인 필요')
    return dict(delivery=spec,contract=team_contract.candidate(project,spec),
                required=spec.get('checks') or team_batch.required_checks(Path(project)))


def consent(project,event,request,attempt,scope):
    from team_batch import digest
    return digest([project,event,request,attempt,scope])


def verify_consent(task):
    added = task.get('contract_added')
    inherited = added and not task.get('approved_after_repair')
    scope = dict(delivery=task['contract_source'] if inherited else task['delivery'],
                 contract=added if inherited else task.get('contract'),required=task['required'])
    require(task['git_consent']==consent(task['project'],task['event'],task['request'],
                                         task['attempt']-int(bool(inherited)),scope),'승인 범위 변경')
    current = inspect_scope(task['project'],task['delivery']['action'])
    require(current==dict(delivery=task['delivery'],contract=task.get('contract'),required=task['required']),
            '승인 후 Git 대상 변경 · 재검토 필요')
    if added:
        import team_contract
        team_contract.verify_added(task)


def reviewed(store,task,**fields):
    if task.get('git_consent'):
        return execute(store,task,reviewed_fields=fields)
    return store.save(task,'git_review',state='git_review',route='git',**fields)


def retry(store,task,*,approved=None,expand=False):
    localrig.local_only()
    action = retry_action(task)
    require(action and task.get('unattended',True) and not os.getenv('OPENRIG_SESSION_NAME'),'Dashboard Git 재검토 대상이 아닙니다')
    if expand:
        require(task['state']=='git_proposed' and action=='commit-push' and approved and
                task.get('chat_decision',{}).get('yes'),'전체 범위 재승인 필요')
        action = 'all-commit-push'
    scope = inspect_scope(task['project'],action)
    require(approved is None or approved==scope,'승인 후 대상 변경 · 다시 확인하세요')
    if task.get('contract_added'):
        import team_contract
        team_contract.verify_added(task)
        require(scope['delivery']==task['delivery'],'문서 보완 후 범위 변경 · 새 요청 필요')
    contract = scope['contract']
    grant = consent(task['project'],task['event'],task['request'],task['attempt']+1,scope) if approved else None
    require(not (contract and task.get('repair_started')),'완료 문서 재생성 차단 · 직접 확인 필요')
    return store.save(task,'git_retry',state='inbox',attempt=task['attempt']+1,route='git',
                      contract=contract,confirmed_scope=action,chat_expanded=bool(expand or task.get('chat_expanded')),routing=1,unattended=True,
                      delivery=scope['delivery'],required=scope['required'],git_consent=grant,
                      approved_after_repair=bool(task.get('contract_added')),git_hold=False,declined=False,
                      review=None,subject=None,reason=None)


def resumable(task):
    return task['state']=='git_check' and bool(task.get('progress')) and 'repos' in (task.get('delivery') or {})


def preview(task):
    require(not os.getenv('OPENRIG_SESSION_NAME'),'로컬 Dashboard에서만 승인 가능합니다')
    return read_preview(task)


def read_preview(task):
    spec = task['delivery']
    project = task['project']
    localrig.local_only()
    require(project in projects.load()[1] and spec['action']==confirmed_action(task),
            '등록 경로 또는 Git 요청 변경')
    if task.get('contract_added') and not resumable(task):
        import team_contract
        team_contract.verify_added(task)
    if not resumable(task):
        require(task['state']=='git_review' and snapshot(project,spec['action'])==spec,
                'Git 대상 변경 · 범위를 다시 확인하세요')
    if 'repos' in spec:
        from team_batch import describe
        return describe(task)
    lines = [project,spec['action']+' · '+spec['branch'],spec['head']]
    if 'tree' in spec:
        lines.extend([task['subject'],'스테이징된 파일',*spec['files']])
    if 'remote' in spec:
        url = git(project,'remote','get-url','--push','origin')
        lines.extend(['origin → '+re.sub(r'://[^/]*@','://',url).split('?')[0],
                      spec['ref'],*spec.get('commits',[])])
    lines.extend(['Master 검토 근거',task['reason']])
    return '\n'.join(lines)


def execute(store, task, *, reviewed_fields=None):
    """Claim the exact ledger version before any Git side effect."""
    if reviewed_fields is not None:
        verify_consent(task)
    fields = reviewed_fields or {}
    preview(dict(task,state='git_review',**fields) if reviewed_fields else task)
    spec = task['delivery']
    project = task['project']
    saved = store.save(task,'git_authorized',state='git_running',git_pid=os.getpid(),route='git',**fields)
    task = saved
    if 'repos' in spec:
        from team_batch import deliver
        return deliver(store,saved)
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

"""Revalidate the ledger, Git target and existing Run proofs for a managed AGY review."""
from pathlib import Path

import team_checks
import team_work
import team_batch
import team_contract
import team_delivery
import team_policy
from team_rig import require
from team_workspace import _git


def confirm(root,body):
    import team_manager as tm
    store = tm.Ledger(root.parent)
    try:
        task = store.get(body['task'])
    finally:
        store.db.close()
    phase = body['phase']
    expected = team_policy.plan_body(task) if phase=='plan' else team_policy.work(task,phase)
    require(expected==body and task.get('unattended') and task['state'] in
            ('inbox','planning','running','evaluation'),'AGY Git 또는 문서 요청 불일치')
    if task.get('contract'):
        team_contract.check(task)
    elif task.get('contract_added'):
        team_contract.verify_added(task)
    else:
        spec = task['delivery']
        require(team_delivery.snapshot(task['project'],spec['action'])==spec,'AGY Git 검토 범위 변경')
    return task


def inspect(root,body,owner):
    task = confirm(root,body)
    project = Path(task['project'])
    spec = task['delivery']
    context = {}
    proof = {}
    contract = task.get('contract') or task.get('contract_added')
    if contract:
        context['documents'] = {k:team_work.read(project,contract[k]) for k in ('brief','handoff')}
        context['verified_run'] = contract
        if task.get('contract_added'):
            context['documents']['draft'] = task['draft']
        if body['phase']=='build':
            require(owner['cwd']==str(root.parent/'contract-jobs'/body['task']),'문서 작업 위치 불일치')
    context['repositories'] = {}
    for repo in spec.get('repos',[spec]):
        name = repo.get('path','.')
        path = project/name
        require(path.resolve()==path and path.is_relative_to(project),'Git 저장소 위치 불일치')
        info = {}
        if (path/'AGENTS.md').exists():
            info['rules'] = team_work.read(path,'AGENTS.md')
        if spec['action']=='push':
            require(not _git(path,'status','--porcelain','-z','--untracked-files=all'),'푸시 검증은 깨끗한 작업 폴더 필요')
            info['commits'] = {}
            for commit in spec['commits']:
                info['commits'][commit] = team_work.changes(path,commit+'^',commit)[1]
        else:
            if not spec['action'].startswith('all-'):
                require(not _git(path,'diff','--name-only','-z','--') and
                        not _git(path,'ls-files','--others','--exclude-standard','-z'),'스테이징 외 변경 확인 필요')
            names,info['diff'] = team_work.changes(path,links=repo.get('links',{}))
            require(set(names)==set(repo['files'])|set(repo.get('links',{})),'AGY Git 변경 목록 불일치')
        context['repositories'][name] = info
    if not task.get('contract'):
        required = set(body['response'].get('checks') or team_batch.required_checks(project))-{'review'}
        if task.get('contract_added'):
            for item in ('Production Loop','done-contract'):
                if item in required:
                    proof[item] = contract['run']+' verified · '+contract['signature']
                    required.remove(item)
        proof.update(team_checks.checks(project,list(spec.get('files',[])),required))
        context['observed'] = proof
    return context,proof

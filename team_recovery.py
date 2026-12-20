"""Bounded recovery decisions for local team verdicts. No model-supplied commands."""
import hashlib
import json
import re

import team_policy
from team_rig import require


def failures(task):
    return {name:item for name,item in task['evidence'].items() if item['status']=='FAIL'}


def signature(task):
    # A changed candidate or changed proof deserves a fresh independent assessment.
    payload = [task['frozen'],failures(task)]
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()


def dependency_block(task):
    """Only wait on dependencies with a matching host observation and environmental evidence."""
    if task.get('qa_retry') or task.get('operations') or not team_policy.qa_blocked(task['evidence']):
        return False
    for role in ('review','qa'):
        item = task['evidence'].get(role,{})
        sample = task.get('preflights',{}).get(team_policy.queue_id(task,role),{})
        if (sample.get('state') in ('missing','unverified') and item.get('cause')=='environment'
                and re.search(r'node_modules|dependencies|의존성|cannot find module',item['proof'],re.I)):
            return True
    return False


def source(store,task):
    if task.get('verification_source'):
        return task['verification_source']
    if task.get('repair_context'):
        return None
    # Legacy plans may name a different candidate than the checkout used for QA.
    if str(store.root/'jobs')+'/' in task['criteria']:
        return store.verification_source(task)
    return None


def repair_context(store,task):
    require(task['state']=='interrupted' and task.get('phase')=='verdict'
            and (task.get('repair_required') or (task.get('attempt')==3
                 and task.get('error')=='3회 반려 · 자동 재시도 중단'))
            and task.get('unattended') and task.get('chat_origin') and task.get('route')=='team'
            and not any(task.get(k) for k in ('delivery','operations','qa_resume','formal_staged',
                                               'qa_hold','validation','repair_context'))
            and (task.get('result') or {}).get('digest')==task.get('frozen')
            and task['result']['checks']==task['evidence'] and failures(task),
            '검증 반려가 확인된 작업만 수정할 수 있습니다')
    pin = source(store,task)
    require(pin and store.candidates(task).get(pin['id'])==pin['digest'],
            '기존 구현 후보를 확인할 수 없습니다')
    resources = sorted(set(task['resources']+task.get('released_devices',[])))
    return dict(parent=task['id'],source=pin,checks=task['checks'],resources=resources,
                risk=task['risk'],verification_scope=task['criteria'],
                findings=task['feedback'][:2000],signature=signature(task))


def request_repair(store,key,token,paths):
    task = store.get(key)
    prefix = 'pj-'+token+'-'
    require(task['event'].startswith(prefix) and task['project'] in paths,
            '같은 Master 대화의 등록 프로젝트에서만 수정 요청이 가능합니다')
    event = prefix+'repair-'+key
    child = hashlib.sha256(event.encode()).hexdigest()[:16]
    if store.db.execute('SELECT 1 FROM tasks WHERE id=?',(child,)).fetchone():
        saved = store.get(child)
        require(saved['event']==event and saved.get('parent')==key,'수정 요청 ID 충돌')
        return saved
    context = repair_context(store,task)
    return store.request(task['project'],event,'검증에서 확인된 로컬 결함만 수정하고 기존 필수 검사를 모두 재실행해.',
                         parent=key,from_prompt=True,repair=context)


def check_parent(store,child):
    context = child['repair_context']
    task = store.get(context['parent'])
    require(task['project']==child['project'] and task['id']==child['parent']
            and context==repair_context(store,task),'수정 대상 또는 검증 근거가 변경되었습니다')
    return context['source']

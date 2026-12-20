"""Local Master progress reports. No agent turns, queue writes or task mutations."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import time
import sqlite3
from contextlib import closing

import team_activity
import team_chat
import team_panel

INTERVAL = 300
STALLED = 600
FINISHED = {'archived','cancelled','duplicate'}
PHASE = dict(job='팀 계획',build='구현',checks='리뷰·QA',summary='결과 취합',verdict='최종 판정')


PICKUP = {'locked':('잠금 대기','Production Loop 잠금'),
          'waiting':('인수 지연','좌석 안전 확인 대기'),
          'retry':('복구 중','인수 재알림'),
          'uncertain':('확인 필요','재알림 전송 미확인'),
          'failed':('인수 실패','재알림 후 미인수')}


def pickup_labels(task):
    if task.get('state')!='running' or not task.get('pickup_alerts'):
        return {}
    from team_policy import queue_id
    roles = {'build':('build',),'checks':('review','qa')}.get(task.get('phase'),())
    result = {}
    for role in roles:
        key = queue_id(task,role)
        alert = task['pickup_alerts'].get(key,{})
        if alert.get('status') in PICKUP:
            short,reason = PICKUP[alert['status']]
            result[key] = (alert['seat'],short,role.upper()+' '+reason)
    return result


def pickup_display(jobs,db_path):
    pending = {q['qitemId']:q['destinationSession'] for q in jobs
               if q.get('state')=='pending' and q.get('sourceSession')=='dashboard@external'
               and q.get('qitemId','').startswith('qitem-')}
    if not pending or not db_path.is_file():
        return {}
    result = {}
    try:
        with closing(sqlite3.connect(db_path.as_uri()+'?mode=ro',uri=True,timeout=0.03)) as db:
            for task_id in {key.split('-')[1] for key in pending}:
                row = db.execute('SELECT data FROM tasks WHERE id=?',(task_id,)).fetchone()
                if row:
                    for key,(seat,label,_) in pickup_labels(json.loads(row[0])).items():
                        if pending.get(key)==seat:
                            result[seat] = (label,4)
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError):
        return {}
    return result


def project(task):
    return ''.join(c for c in Path(task['project']).name if c.isprintable())[:48]


def snapshot(task, previous, now, labels, inventories=None, testers=None):
    state = task['state']
    phase = task.get('phase') if state=='running' else None
    attempt = task.get('attempt',1)
    key = [state,phase,attempt]
    if task.get('qa_retry'):
        key.append(task['qa_retry']['round'])
    if phase=='build' and task.get('verification_round'):
        import team_policy
        key.append(team_policy.queue_id(task,phase) in task.get('sent',[]))
    since = previous['since'] if previous and previous['key']==key else min(now,task['updated'])
    prior = previous if previous and previous['key']==key else {}
    activity = prior.get('activity')
    testing = prior.get('testing')
    if phase and inventories is not None:
        at, running = team_activity.observe(task,inventories.get(task.get('name'),{}),since,now,testers)
        testing = now if running else None
        activity = max(activity or 0,at or 0,testing or 0) or None
    if testing and not 0<=now-testing<120:
        testing = None
    if activity and not since<=activity<=now:
        activity = None
    label = PHASE.get(phase,labels.get(state,state))
    if phase=='build' and task.get('verification_round'):
        label = '정식 검증 큐 접수 확인' if key[-1] else '정식 검증 배정 대기'
    if phase=='checks' and task.get('qa_retry'):
        label = '리뷰·QA 재검증' if task.get('review_round')==task['qa_retry']['round'] else 'QA 재검증'
    if attempt>1 and phase:
        label = f'{attempt}차 '+label
    error = task.get('error') or ''
    if state in FINISHED:
        label = {'archived':'완료','cancelled':'취소','duplicate':'중복 요청 정리'}[state]
    elif state=='closing':
        label = ('문서' if task.get('route')=='contract' else '개발')+' 승인 완료 · 팀 정리 '+('보류' if error else '중')
    elif task.get('formal_staged') and not error:
        label = '정식 검증 배정 대기'
    elif state=='interrupted' and task.get('validation') in ('requested','running'):
        label = '격리 환경 준비 중'
        error = ''
    elif state=='interrupted' and task.get('dependency_wait'):
        label = 'Node 의존성 대기'
    elif state=='interrupted' and task.get('repair_required'):
        label = '결함 수정 승인 대기'
    elif state=='interrupted' and task.get('repeated_failure'):
        label = '동일 실패 반복 중단'
    elif state=='interrupted' and task.get('qa_hold') and not task.get('qa_resume'):
        label = 'QA 재검증 보류'
    elif task.get('qa_resume') and not error:
        label = 'QA 재검증 접수'
    elif task.get('chat_decision'):
        label = '승인 접수'
    elif team_panel.needs_reply(task):
        label = '승인 대기'
    elif error or state in ('interrupted','contract_hold','git_check'):
        label += ' 보류'
    elif testing:
        label += ' · 검사 실행 중'
    elif now-(activity or since)>=STALLED:
        label += ' 정체 의심'
    alerts = pickup_labels(task)
    if alerts:
        label = ' / '.join(entry[2] for entry in alerts.values())+' · '+label
    # Never persist or display raw worker text in a terminal notification.
    if error=='필수 검사 목록 불일치':
        label += ' · 검사 목록 불일치'
    return dict(key=key,since=since,label=label,activity=activity,testing=testing,error=hashlib.sha256(error.encode()).hexdigest() if error else '')


def summary(store, labels, now, inventories=None):
    row = store.db.execute('SELECT at,data FROM progress_reports ORDER BY seq DESC LIMIT 1').fetchone()
    last, old = (row[0],json.loads(row[1])) if row else (0,{})
    sample = store.db.execute('SELECT data FROM progress_sample WHERE singleton=1').fetchone()
    previous = json.loads(sample[0]) if sample else old
    testers = lru_cache(maxsize=1)(team_activity.testing_parents)
    active, changes, tasks = {}, {}, {}
    rows = store.rows()
    repairs = {r['parent']:r for r in rows if r.get('repair_context')}
    for task in rows:
        if not task.get('chat_origin'):
            continue
        key = task['id']
        if task['state'] in FINISHED and key not in old:
            continue
        tasks[key] = task
        item = snapshot(task,previous.get(key),now,labels,inventories,testers)
        resolved = False
        if key in repairs and task['state']=='interrupted':
            item.update(label='검증 반려 · 후속 수정 연결',error='')
            if repairs[key]['state']=='archived':
                if key not in old:
                    continue
                resolved = True
                item.update(label='후속 수정 완료')
        if task['state'] not in FINISHED and not resolved:
            active[key] = item
        # Timing changes and short test runs belong in the digest, not a new alert.
        before = old.get(key,{})
        if (any(item[k]!=before.get(k) for k in ('key','error')) or
                item['label'].removesuffix(' · 검사 실행 중')!=before.get('label','').removesuffix(' · 검사 실행 중')):
            changes[key] = item
    return last,active,changes,tasks


def notify(store, seat, labels, inventories=None):
    now = time.time()
    last,active,changes,tasks = summary(store,labels,now,inventories)
    if active or changes:
        with store.db:
            store.db.execute('''INSERT INTO progress_sample VALUES (1,?)
                             ON CONFLICT(singleton) DO UPDATE SET data=excluded.data
                             WHERE data<>excluded.data''',(json.dumps(active),))
    if not changes and (not active or 0<=now-last<INTERVAL):
        return
    with store.db:
        store.db.execute('INSERT INTO progress_reports(at,data,changes) VALUES (?,?,?)',
                         (now,json.dumps(active),json.dumps(changes)))
        store.db.execute('DELETE FROM progress_reports WHERE seq <= (SELECT max(seq)-100 FROM progress_reports)')
    # Prefer new problems over ongoing ones. Use one message per tick, including simultaneous changes.
    items = {**changes,**active}
    def priority(key):
        item = items[key]
        warning = item['error'] or any(s in item['label'] for s in ('대기','보류','정체','잠금','미인수','재알림'))
        return (key not in changes,not warning)
    ordered = sorted(items,key=priority)
    # A second task for the same app must not hide a linked server on narrow terminals.
    if len(ordered)>2:
        first = ordered[0]
        for other in ordered[1:]:
            if tasks[other]['project']!=tasks[first]['project'] and (other in changes or not changes):
                ordered[1] = other
                break
    parts = []
    for key in ordered[:2]:
        item = items[key]
        short = item['label'].split(' · ')[0]
        if item['key'][0]=='closing':
            short = '승인·정리 대기' if item['error'] else '승인·정리 중'
        elif '보류' in short:
            short = '오류' if item['error'] else '보류'
        elif '정체' in short:
            short = '정체 의심'
        elif item['label'].endswith('검사 실행 중'):
            short = '검사 실행 중'
        name = project(tasks[key])
        if len(name)>11:
            name = name.removeprefix('app-').removesuffix('-server')
        parts.append((name if len(name)<=11 else name[:10]+'…')+' '+short)
    extra = ' +'+str(len(items)-2) if len(items)>2 else ''
    team_chat.display(seat,'/'.join(parts)+extra+' $pj progress')


def report(store, paths, labels, history=False):
    now = time.time()
    _,active,_,tasks = summary(store,labels,now)
    visible = {t['id']:t for t in (store.rows() if history else tasks.values())
               if t.get('chat_origin') and t['project'] in paths}
    if history:
        lines = []
        for at,data,changes in store.db.execute('SELECT at,data,changes FROM progress_reports ORDER BY seq DESC'):
            entries = json.loads(changes) or json.loads(data)
            parts = [project(visible[k])+' '+k[:6]+' '+v['label'] for k,v in entries.items() if k in visible]
            if parts:
                lines.append(time.strftime('%m-%d %H:%M',time.localtime(at))+'\n  '+'\n  '.join(parts))
            if len(lines)>=10:
                break
        return '\n'.join(lines) or '진행 알림 기록 없음'
    lines = []
    repairs = {r['parent']:r for r in store.rows() if r.get('repair_context')}
    for key,item in active.items():
        if key in visible:
            elapsed = max(0,int((now-item['since'])/60))
            lines.append(f"{project(visible[key])} · {key}\n  {item['label']} · 단계 경과 {elapsed}분")
            task = visible[key]
            if task.get('repair_context'):
                lines.append('  검증 원작업 · '+task['parent'])
            if key in repairs:
                child = repairs[key]
                lines.append('  후속 수정 · '+child['id']+' · '+labels.get(child['state'],child['state']))
                continue
            if task.get('dependency_wait') and task['state']=='interrupted':
                lines.append('  Node 의존성 확인 후 자동 재검증 · 자동 설치 없음')
                if task.get('error','').startswith('Node 의존성'):
                    continue
            if task.get('error')=='공유 자원 대기' and task['state']=='waiting':
                import team_manager
                for owner in store.rows():
                    if owner['state'] not in team_manager.ACTIVE:
                        continue
                    shared = sorted(set(owner.get('resources',[])).intersection(visible[key]['resources']))
                    if shared:
                        names = ', '.join(''.join(c for c in r if c.isprintable())[:60] for r in shared)
                        lines.append(f"  공유 자원 대기 · {names} · 점유 작업 {owner['id']}")
                continue
            if visible[key].get('released_devices'):
                lines.append('  기기 예약 반납 · '+', '.join(visible[key]['released_devices']))
            if item['error'] or '보류' in item['label'] or item['label']=='승인 대기':
                lines.append('  🔴 확인 필요')
            elif '정체 의심' in item['label']:
                minutes = int((now-(item['activity'] or item['since']))/60)
                lines.append(f'  🟡 {minutes}분간 활동 미확인')
            elif item['testing']:
                lines.append('  🔵 검사 프로세스 실행 확인')
            elif item['activity']:
                age = int(now-item['activity'])
                ago = f'{age}초' if age<60 else f'{age//60}분'
                lines.append(f'  🟢 마지막 활동 {ago} 전')
            elif item['key'][1]:
                lines.append('  활동 기록 없음')
            if visible[key]['state']=='interrupted':
                import team_validation
                task = visible[key]
                if task.get('phase')=='verdict' and task.get('feedback') and task.get('evidence'):
                    import team_recovery
                    import localrig
                    try:
                        context = team_recovery.repair_context(store,task)
                    except (ValueError,KeyError,localrig.Notice):
                        context = None
                    if context:
                        lines.append('  '+''.join(c for c in context['findings'] if c.isprintable())[:180])
                        lines.append('  기존 후보 사본에서 결함 수정과 재검증을 승인하려면 같은 대화에서 입력하세요.')
                        lines.append('  $pj repair '+key)
                if team_validation.recovery_run(task) and task.get('validation') not in ('requested','running'):
                    lines.append('  '+(task.get('validation_reason') or '검증 환경 준비 필요'))
                    lines.append('  의존성 복제 · 필요한 가상 기기 부팅 · 실패 검사 재실행')
                    lines.append('  $pj retry '+key+' environment')
            if visible[key].get('qa_retry') and visible[key]['state']=='interrupted':
                detail = visible[key].get('error','').removeprefix('QA 재검증 보류 · ')
                if detail:
                    lines.append('  '+''.join(c for c in detail if c.isprintable())[:160])
                if visible[key].get('qa_hold') and not visible[key].get('qa_resume'):
                    lines.append('  원인 해소 후 같은 코드로 다시 검증할까요?\n  $pj retry '+key)
            if item['label']=='승인 대기':
                lines.append('  해당 프로젝트에서 $pj review '+key)
    return '\n'.join(lines) or '진행 중인 작업 없음'

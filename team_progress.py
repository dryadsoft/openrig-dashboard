"""Local Master progress reports. No agent turns, queue writes or task mutations."""
import hashlib
import json
from pathlib import Path
import time

import team_chat
import team_panel

INTERVAL = 300
STALLED = 600
FINISHED = {'archived','cancelled','duplicate'}
PHASE = dict(job='팀 계획',build='구현',checks='리뷰·QA',summary='결과 취합',verdict='최종 판정')


def project(task):
    return ''.join(c for c in Path(task['project']).name if c.isprintable())[:48]


def snapshot(task, previous, now, labels):
    state = task['state']
    phase = task.get('phase') if state=='running' else None
    attempt = task.get('attempt',1)
    key = [state,phase,attempt]
    if task.get('qa_retry'):
        key.append(task['qa_retry']['round'])
    since = previous['since'] if previous and previous['key']==key else min(now,task['updated'])
    label = PHASE.get(phase,labels.get(state,state))
    if phase=='checks' and task.get('qa_retry'):
        label = 'QA 재검증'
    if attempt>1 and phase:
        label = f'{attempt}차 '+label
    error = task.get('error') or ''
    if state in FINISHED:
        label = {'archived':'완료','cancelled':'취소','duplicate':'중복 요청 정리'}[state]
    elif state=='closing':
        label = ('문서' if task.get('route')=='contract' else '개발')+' 승인 완료 · 팀 정리 '+('보류' if error else '중')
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
    elif now-since>=STALLED:
        label += ' 정체 의심'
    # Never persist or display raw worker text in a terminal notification.
    if error=='필수 검사 목록 불일치':
        label += ' · 검사 목록 불일치'
    return dict(key=key,since=since,label=label,error=hashlib.sha256(error.encode()).hexdigest() if error else '')


def summary(store, labels, now):
    row = store.db.execute('SELECT at,data FROM progress_reports ORDER BY seq DESC LIMIT 1').fetchone()
    last, old = (row[0],json.loads(row[1])) if row else (0,{})
    active, changes, tasks = {}, {}, {}
    for task in store.rows():
        if not task.get('chat_origin'):
            continue
        key = task['id']
        if task['state'] in FINISHED and key not in old:
            continue
        tasks[key] = task
        item = snapshot(task,old.get(key),now,labels)
        if task['state'] not in FINISHED:
            active[key] = item
        if item!=old.get(key):
            changes[key] = item
    return last,active,changes,tasks


def notify(store, seat, labels):
    now = time.time()
    last,active,changes,tasks = summary(store,labels,now)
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
        warning = item['error'] or any(s in item['label'] for s in ('대기','보류','정체'))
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
    for key,item in active.items():
        if key in visible:
            elapsed = max(0,int((now-item['since'])/60))
            lines.append(f"{project(visible[key])} · {key}\n  {item['label']} · 단계 경과 {elapsed}분")
            if visible[key].get('qa_retry') and visible[key]['state']=='interrupted':
                detail = visible[key].get('error','').removeprefix('QA 재검증 보류 · ')
                if detail:
                    lines.append('  '+''.join(c for c in detail if c.isprintable())[:160])
                if visible[key].get('qa_hold') and not visible[key].get('qa_resume'):
                    lines.append('  원인 해소 후 같은 코드로 다시 검증할까요?\n  $pj retry '+key)
            if item['label']=='승인 대기':
                lines.append('  해당 프로젝트에서 $pj review '+key)
    return '\n'.join(lines) or '진행 중인 작업 없음'

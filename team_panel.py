"""Dashboard's opt-in local task, profile and evidence browser."""
from collections import Counter
import curses as c
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

import team_profiles
import team_routes
import team_delivery


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def task_detail(task, history, labels):
    fields = [
        f"작업 {task['id']} · {labels.get(task['state'], task['state'])}",
        f"프로젝트 {task['project']}",
        f"팀 {task.get('name', '미배정')} · 시도 {task.get('attempt', 1)}",
        f"요청 {task['request']}",
        f"완료 기준 {task.get('criteria') or '계획 대기'}",
    ]
    for name in ('operations','ops_results','ops_digest','client','master_advisors','master_advice','advisors','route','scope','escalation','cwd','contract','contract_added','approval','delivery','subject','review','progress','suggestion','unattended', 'phase', 'advice', 'instructions', 'build', 'evidence', 'recommendation', 'checks', 'resources', 'after', 'profiles', 'result', 'feedback',
                 'reason', 'report', 'error'):
        if task.get(name):
            fields.append(f'{name}\n{_json(task[name])}')
    fields.append('처리 기록')
    for event in history:
        at = datetime.fromtimestamp(event['at']).strftime('%m-%d %H:%M:%S')
        fields.append(f"{at} {event['action']}\n{_json(event['data'])}")
    return '\n\n'.join(fields)


def profile_detail(settings, project):
    lines = [f'프로젝트 {project or "미선택"}',
             '향후 배정에 적용 · 수행 중인 팀 프로필 유지']
    for row in settings:
        if row['scope'] == 'project' and row['target'] != project:
            continue
        lines.append(f"{row['scope']} / {row['target']} / {row['role']} / {row['mode']}\n"
                     + _json(row['value']))
    if len(lines) == 2:
        lines.append('수동 설정 없음 · 기본 실행 프로필\n' + _json(team_profiles.defaults()))
    return '\n\n'.join(lines)


def _input(ui, win, title):
    return ui.read_line(win, title).strip()


def _configure(ui, win, root, project, task):
    ui.ask(win, '좌석 실행 프로필', profile_detail(team_profiles.settings(root), project),
           mode='detail')
    scope = _input(ui, win, '범위 template / project / task / seat (Esc 취소)')
    if not scope:
        return ''
    if scope == 'template':
        target = ''
    elif scope == 'project':
        if not project:
            raise ValueError('P 메뉴에서 프로젝트를 선택하세요')
        target = project
    elif scope == 'task':
        if not task or task['state'] not in ('inbox', 'planning'):
            raise ValueError('아직 계획 확정 전인 작업을 선택하세요')
        target = task['id']
    elif scope == 'seat':
        target = _input(ui, win, '좌석 주소 (role@rig)')
        if not target:
            return ''
    else:
        raise ValueError('지원하지 않는 범위')
    import team_advisors
    roles = (('master',) if scope=='template' else ()) + team_profiles.ROLES + (team_advisors.ROLES if scope in ('project','task') else ())
    role = _input(ui, win, '역할 ' + ' / '.join(roles))
    if not role:
        return ''
    mode = _input(ui, win, 'manual 수동 고정 / clear 고정 해제')
    if not mode:
        return ''
    value = None
    if mode == 'manual':
        raw = _input(ui, win, '관리 좌석은 agy 입력 또는 프로필 JSON')
        if not raw:
            return ''
        if raw=='agy' and role in (*team_profiles.ROLES,'master'):
            model = _input(ui,win,'AGY 모델 ID (예: gemini-4-neon-medium)')
            if not model:
                return ''
            value = dict(runtime='agy-managed',model=model,effort=model.rsplit('-',1)[-1],runtime_version='1.6.0')
        else:
            value = json.loads(raw)
    elif mode != 'clear':
        raise ValueError('manual 또는 clear를 선택하세요')
    body = f'{scope} {target}\n{role} · {mode}\n' + (_json(value) if value else '')
    if mode=='manual' and not isinstance(value,dict):
        raise ValueError('프로필 JSON 객체가 필요합니다')
    if role not in roles:
        raise ValueError('역할 범위 확인 필요')
    if role in (*team_profiles.ROLES,'master') and value and value.get('runtime')!='codex':
        import team_agy
        team_agy.validate(team_profiles._validate_profile(value))
        team_agy.binary(value)
        body+='\n전용 agy-managed 실행기를 로컬 OpenRig에 등록합니다.'
        body+='\nAGY로 요청, 작업 증거 및 역할에 필요한 파일·변경 내용을 보냅니다. 기존 좌석은 유지합니다.'
        if role=='build':
            body+='\nBuild는 독립 작업 폴더에서 여러 소스 파일을 수정하거나 새로 만듭니다.'
        if role=='qa':
            body+='\nQA는 격리된 복사본에서 지원하는 테스트와 빌드를 실행합니다.'
        if role in ('master','review'):
            body+='\n변경 내용은 지원 파일에 한해 최대 512KiB까지 검토합니다.'
        if role=='master':
            body+='\nGit 검토와 완료 문서 복구에 필요한 증거를 확인합니다. Git 실행은 별도 승인 범위에 따릅니다.'
            body+='\n새 Master 생성 시에만 적용합니다.'
    if role in team_advisors.ROLES and value:
        if role not in roles or not value.get('runtime_version'):
            raise ValueError('프로젝트 또는 작업별 버전 고정 필요')
        team_advisors.validate(team_profiles._validate_profile(value))
        body+='\n이 범위의 무인 작업 요청 원문이 선택한 외부 모델로 전달됩니다. 독립 검증은 유지됩니다.'
    if ui.ask(win, '향후 배정 설정을 변경할까요?', body,mode='conversation'):
        if value and value.get('runtime')=='agy-managed':
            import team_agy
            team_agy.install()
        team_profiles.configure(root, scope, target, role, mode, value)
        return '실행 프로필 설정 저장됨'
    return ''


def _statistics(ui, win, root, task):
    if not task or not task.get('profiles'):
        raise ValueError('실행 프로필이 확정된 작업을 선택하세요')
    role = _input(ui, win, '성과 조회 역할 ' + ' / '.join(team_profiles.ROLES) + ' / team')
    if not role:
        return ''
    base = task['profiles'] if role == 'team' else task['profiles'].get(role)
    if base is None:
        raise ValueError('해당 역할의 프로필이 없습니다')
    project, category, risk = (task[key] for key in ('project', 'category', 'risk'))
    checks = task.get('checks', [])
    args = (root, project, category, risk, role, checks)
    if role=='team':
        comparison = team_profiles.compare_teams(root,task)
        ui.ask(win,'최근 90일 팀 비교 · 자동 변경 없음',
               f'{project}\n{category} / {risk}\n필수 검사 {_json(checks)}\n'
               f'버전 미확인 {comparison["unversioned"]}건\n'+_json(comparison['teams']),mode='detail')
        return ''
    stats = team_profiles.report(*args, base)
    ui.ask(win, '최근 90일 성과 · 검증 결과',
           f'{project}\n{category} / {risk} / {role}\n'
           f'필수 검사 {_json(checks)}\n기준 프로필\n{_json(base)}\n{_json(stats)}',
           mode='detail')
    if not ui.ask(win, '후보 프로필 비교', '현재 작업의 기준과 동일 검사 범위에서 비교합니다.'):
        return ''
    raw = _input(ui, win, '후보 JSON (model_version / runtime_version 포함)')
    if not raw:
        return ''
    candidate = team_profiles._validate_profile(json.loads(raw))
    recommendations = team_profiles.recommend(*args, base, [candidate])
    recommendation = recommendations[0]
    ui.ask(win, '프로젝트 실행 프로필 추천', _json(recommendation), mode='detail')
    if recommendation['eligible'] and ui.ask(
            win, '추천 프로필을 고정할까요?', f'{project}\n{role}\n{_json(candidate)}',mode='conversation'):
        team_profiles.configure(root, 'project', project, role, 'manual', candidate)
        return '추천 프로필을 프로젝트에 고정했습니다'
    return '비교 완료'


def register(ui,win,ledger,project,body,waiting=''):
    event = uuid.uuid4().hex
    action = team_delivery.intent(body)
    if action:
        scope = ask_scope(ui,win,project,body,action,waiting)
        if not scope:
            return '등록하지 않았습니다'
        task = ledger.request(project,event,body,approved=scope)
    else:
        if not ui.ask(win,'이 요청을 등록할까요?',project+'\n'+body+waiting,mode='conversation'):
            return '등록하지 않았습니다'
        task = ledger.request(project,event,body)
    return '등록됨 · '+task['id']


def ask_scope(ui,win,project,body,action,waiting=''):
    scope = team_delivery.inspect_scope(project,action)
    question,summary = describe_scope(project,body,action,scope,waiting)
    answer = ui.ask(win,question,summary,mode='conversation')
    return scope if answer is True else (False if answer is False else None)


def describe_scope(project,body,action,scope,waiting=''):
    spec = scope['delivery']
    labels = {'commit':'스테이징 파일 커밋','commit-push':'스테이징 파일 커밋·푸시',
              'push':'기존 커밋 푸시','all-commit':'전체 커밋','all-commit-push':'전체 커밋·푸시'}
    lines = [project+waiting,'요청  '+body,labels[action]]
    if 'repos' in spec:
        lines.append('파일 '+str(sum(len(r['files']) for r in spec['repos']))+'개 · 하위 저장소 '+
                     str(len(spec['repos'])-1)+'개 · 미추적 파일 포함')
    for repo in spec.get('repos',[spec]):
        path = repo.get('path','.')
        lines.append(path+' · '+repo['branch']+' · '+repo['head'][:12])
        if 'remote' in repo:
            url = team_delivery.git(Path(project)/path,'remote','get-url','--push','origin')
            import hashlib
            if hashlib.sha256(url.encode()).hexdigest()!=repo['remote']:
                raise ValueError('원격 주소 변경 · 다시 확인하세요')
            lines.append('origin → '+re.sub(r'://[^/]*@','://',url).split('?')[0])
        files = repo.get('files',[])
        for name in files:
            lines.append(('  삭제 · ' if isinstance(files,dict) and files[name] is None else '  ')+name)
        lines.extend('  하위 커밋 · '+name for name in repo.get('links',[]))
        lines.extend('  '+name for name in repo.get('commits',[]))
    if scope['contract']:
        lines.append('검토 후 추가할 문서  '+scope['contract']['file'])
        if scope['contract']['history']:
            lines.append('docs/history.md 링크 한 줄 추가')
    lines.append('필수 검사  '+', '.join(scope['required']))
    return '검증 통과 후 추가 확인 없이 '+labels[action]+' 작업을 진행할까요?', '\n'.join(lines)


def needs_reply(task):
    if task.get("chat_decision"):
        return False
    return (task['state'] in ('tool_review','intake','git_proposed','git_review','recommendation')
            or team_delivery.resumable(task) or bool(team_delivery.retry_action(task)))


def respond(ui,win,ledger,task,*,retry=False):
    import localrig
    localrig.local_only()
    context = task['id']+' · '+task['request']+'\n'
    if task.get('client'):
        context = '['+task['client']+'] '+context
    if task['state']=='tool_review':
        import team_tools
        answer = ui.ask(win,'이 작업에만 다음 범위를 승인할까요?',
                        context+task['project']+'\n'+team_tools.describe(task['operations']),mode='conversation')
        if answer is True:
            if team_tools.parse(task['project'],task['request'])!=task['operations']:
                raise ValueError('승인 전 원본 변경 · 재접수 필요')
            ledger.save(task,'tools_approved',state='inbox',ops_approved=True,declined=False)
            return '추가 작업 승인 완료'
        if answer is False:
            ledger.save(task,'tools_rejected',state='cancelled')
            return '추가 작업을 거절했습니다'
    elif task['state']=='intake':
        answer = ui.ask(win,'이 요청을 무인 Master에 배정할까요?',context+task['project'],mode='conversation')
        if answer is True:
            ledger.save(task,'intake_approved',state='inbox',declined=False)
            return '승인한 요청 등록 완료'
        if answer is False:
            ledger.save(task,'intake_rejected',state='cancelled')
            return '접수를 거절했습니다'
    elif task['state']=='recommendation':
        if task.get('implementation_followup'):
            roles = [' · '.join((role,p['runtime'],p['model'],p['effort']))
                     for role,p in task['profiles'].items()]
            summary = '\n'.join([task['project'],'분석 작업 '+task['parent'],'구현 계획',task['criteria'],
                                  '필수 검사 · '+', '.join(task['checks']),*roles,task['recommendation']])
        else:
            summary = context+task['project']+'\n'+task['recommendation']+'\n'+_json(task['profiles'])
        answer = ui.ask(win,'이 팀 구성으로 배정할까요?',summary,mode='conversation')
        if answer is True:
            ledger.accept(task)
            return '승인한 프로필로 배정 대기'
    elif not retry and (team_delivery.resumable(task) or task['state']=='git_review'):
        summary = team_delivery.preview(task)
        answer = ui.ask(win,'표시된 Git 작업을 실행할까요?',context+summary,mode='conversation')
        if answer is True:
            done = team_delivery.execute(ledger,task)
            return done.get('report') or done['error']
    else:
        scope = ask_scope(ui,win,task['project'],context+task.get('error',''),team_delivery.retry_action(task))
        answer = scope
        if scope:
            team_delivery.retry(ledger,task,approved=scope)
            return '재검토 등록 · 검증 통과 후 자동 실행'
    if answer is False:
        ledger.save(task,'declined',declined=True,error=task.get('error',''))
        return '거절했습니다 · 자동 실행 없음'
    return '보류했습니다 · T에서 해당 작업을 선택해 대화를 다시 열 수 있습니다'


def pending_dialog(ui,win,ledger=None):
    import team_manager as tm
    if ledger is None:
        if not (tm.ROOT/'master'/'tasks.sqlite').is_file():
            return
        ledger = tm.Ledger()
        try:
            return pending_dialog(ui,win,ledger)
        finally:
            ledger.db.close()
    seen = getattr(win,'_master_questions',None)
    if not isinstance(seen,set):
        seen = win._master_questions = set()
    for task in ledger.rows():
        key = (task['id'],task.get('version'))
        if key not in seen and not task.get('chat_origin') and not task.get('declined') and needs_reply(task):
            seen.add(key)
            try:
                return respond(ui,win,ledger,task)
            except team_delivery.EmptyScope:
                # Only skip automatic prompts. Manual review still explains the empty scope.
                continue


def project_chat(ui,win,ledger):
    import team_runtime
    team_runtime.ensure_local()
    session = getattr(win,'_pj_session',None) or uuid.uuid4().hex
    win._pj_session = session
    prompt = '/pj'
    while prompt:
        answer = team_runtime.dispatch(ledger,'dashboard',session,uuid.uuid4().hex,prompt)
        if answer and answer.startswith('접수 · '):
            return
        prompt = ui.conversation(win,'번호 또는 작업 요청을 입력하세요',answer or '예) 로그인 오류 수정해줘 · 명시적 접수는 /pj request 작업 내용',
                                 project_input=True)


def panel(ui, win, project):
    """Browse task history and explicitly request, cancel or configure tasks."""
    import team_manager as tm
    import localrig

    ledger = tm.Ledger()
    index = 0
    message = ''
    try:
        while True:
            try:
                message = pending_dialog(ui,win,ledger) or message
            except (ValueError,RuntimeError,OSError,sqlite3.Error,localrig.Notice) as exc:
                message = str(exc)
            rows = ledger.rows()
            index = min(index, max(0, len(rows) - 1))
            task = rows[index] if rows else None
            enabled = (tm.ROOT / 'enabled').is_file()
            heartbeat = tm.ROOT/'heartbeat'
            fresh = heartbeat.is_file() and time.time()-heartbeat.stat().st_mtime < 90
            status = ('서비스 활성' if fresh else '응답 확인 필요') if enabled else '서비스 비활성'
            if tm.Rig(tm.ROOT/'rigs').unattended:
                status = '무인 · '+status
            h, w = win.getmaxyx()
            win.erase()
            ui.put(win, 0, 1, f'Master Lead · {status}', 1, True)
            counts = Counter(row['state'] for row in rows)
            ui.put(win, 1, 1, '  '.join(f'{tm.LABEL.get(key, key)} {n}' for key, n in counts.items()), 3)
            ui.put(win, 2, 1, f'선택 프로젝트 {project or "미선택"}', 3)
            size = max(1, (h - 8) // 2)
            start = max(0, index - size + 1)
            for i, row in enumerate(rows[start:start+size], start):
                y = 4 + (i-start)*2
                prefix = '› ' if i == index else '  '
                route = team_routes.LABELS.get(row.get('route'),row.get('name',''))
                ui.put(win, y, 1, prefix + f"{tm.LABEL.get(row['state'], row['state'])} · "
                       f"{row['id']} · {route}", 5 if i == index else 1)
                phase = {'job':'계획','build':'구현','checks':'검증','summary':'취합','verdict':'판정'}
                stage = phase.get(row.get('phase')) if row['state'] in ('running','evaluation') else None
                note = ('[거절] ' if row.get('declined') else '') + ('['+stage+'] ' if stage else '') + (row.get('error') or row.get('report') or row['request'])
                ui.put(win, y+1, 3, note, 4 if row.get('error') else 3)
            if not rows:
                ui.put(win, 4, 1, '등록된 작업 없음', 2)
            ui.put(win, h-4, 1, message, 2)
            dialog = task and needs_reply(task)
            enter = '대화' if dialog else '상세'
            ui.put(win,h-3,1,'↑↓ 선택  Enter '+enter+'  D 상세  N 접수  C 취소',1)
            retry = team_delivery.retry_action(task) if task else None
            hint = 'G Git 재검토  ' if retry else ''
            ui.put(win, h-2, 1, hint+'J /pj  P 실행 프로필  S 성과·추천  R 새로고침  Esc 뒤로', 1)
            win.refresh()
            win.timeout(3000)
            try:
                key = win.get_wch()
            except c.error:
                continue
            if key in ('\x1b', '\x03', 'x', 'X'):
                return
            if key in (c.KEY_DOWN, c.KEY_UP, '\t') and rows:
                index = (index + (-1 if key == c.KEY_UP else 1)) % len(rows)
                continue
            message = ''
            try:
                if key in ('\n','\r',c.KEY_ENTER) and dialog:
                    message = respond(ui,win,ledger,task)
                elif key in ('d','D','\n','\r',c.KEY_ENTER) and task:
                    ui.ask(win, '작업 상세', task_detail(task, ledger.history(task['id']), tm.LABEL),
                           mode='detail')
                elif key in ('g','G') and retry:
                    message = respond(ui,win,ledger,task,retry=True)
                elif key in ('n', 'N'):
                    localrig.local_only()
                    if not project:
                        raise ValueError('P 메뉴에서 프로젝트를 먼저 선택하세요')
                    body = ui.read_line(win, 'Master Lead 작업 요청', require_text=True)
                    waiting = '' if enabled else '\n서비스 비활성 · 접수 후 서비스 시작 대기'
                    if body:
                        message = register(ui,win,ledger,project,body,waiting)
                elif key in ('c', 'C') and task:
                    localrig.local_only()
                    if ui.ask(win, '이 작업을 취소할까요?', f"{task['id']}\n{task['request']}",mode='conversation'):
                        ledger.cancel(task['id'])
                        message = '취소 요청 저장됨 · 처리 상태를 확인하세요'
                elif key in ('j','J'):
                    project_chat(ui,win,ledger)
                elif key in ('p', 'P'):
                    localrig.local_only()
                    message = _configure(ui, win, ledger.home, project, task)
                elif key in ('s', 'S'):
                    localrig.local_only()
                    message = _statistics(ui, win, ledger.home, task)
            except (ValueError, RuntimeError, OSError, sqlite3.Error, localrig.Notice) as exc:
                message = str(exc)
    finally:
        ledger.db.close()
        win.timeout(250)

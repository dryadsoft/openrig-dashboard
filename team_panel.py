"""Dashboard's opt-in local task, profile and evidence browser."""
from collections import Counter
import curses as c
from datetime import datetime
import json
import sqlite3
import time
import uuid

import team_profiles
import team_routes
import team_delivery
import team_contract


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
    for name in ('route','scope','escalation','cwd','contract','contract_added','approval','delivery','subject','review','progress','suggestion','unattended', 'phase', 'advice', 'instructions', 'build', 'evidence', 'recommendation', 'checks', 'resources', 'after', 'profiles', 'result', 'feedback',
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
    roles = team_profiles.ROLES + (team_advisors.ROLES if scope in ('project','task') else ())
    role = _input(ui, win, '역할 ' + ' / '.join(roles))
    if not role:
        return ''
    mode = _input(ui, win, 'manual 수동 고정 / clear 고정 해제')
    if not mode:
        return ''
    value = None
    if mode == 'manual':
        raw = _input(ui, win, '프로필 JSON {"runtime":"codex","model":"...","effort":"high"}')
        if not raw:
            return ''
        value = json.loads(raw)
    elif mode != 'clear':
        raise ValueError('manual 또는 clear를 선택하세요')
    body = f'{scope} {target}\n{role} · {mode}\n' + (_json(value) if value else '')
    if role in team_advisors.ROLES and value:
        if role not in roles or not value.get('runtime_version'):
            raise ValueError('프로젝트 또는 작업별 버전 고정 필요')
        team_advisors.validate(team_profiles._validate_profile(value))
        body+='\n이 범위의 무인 작업 요청 원문이 선택한 외부 모델로 전달됩니다. 독립 검증은 유지됩니다.'
    if ui.ask(win, '향후 배정 설정 변경', body):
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
    stats = team_profiles.report(*args, base)
    ui.ask(win, '최근 90일 성과 · 검증 결과',
           f'{project}\n{category} / {risk} / {role}\n'
           f'필수 검사 {_json(checks)}\n기준 프로필\n{_json(base)}\n{_json(stats)}',
           mode='detail')
    if role == 'team':
        return ''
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
            win, '추천 프로필 수동 고정', f'{project}\n{role}\n{_json(candidate)}'):
        team_profiles.configure(root, 'project', project, role, 'manual', candidate)
        return '추천 프로필을 프로젝트에 고정했습니다'
    return '비교 완료'


def panel(ui, win, project):
    """Browse task history and explicitly request, cancel or configure tasks."""
    import team_manager as tm
    import localrig

    ledger = tm.Ledger()
    index = 0
    message = ''
    try:
        while True:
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
                note = ('['+stage+'] ' if stage else '') + (row.get('error') or row.get('report') or row['request'])
                ui.put(win, y+1, 3, note, 4 if row.get('error') else 3)
            if not rows:
                ui.put(win, 4, 1, '등록된 작업 없음', 2)
            ui.put(win, h-4, 1, message, 2)
            resume = task and team_delivery.resumable(task)
            approval = {'git_review':'  Y Git 검토·승인','recommendation':'  Y 추천 승인'}
            suffix = '  Y Git 재개 검토' if resume else approval.get(task['state'] if task else '','')
            ui.put(win, h-3, 1, '↑↓ 선택  Enter 상세  N 접수  C 취소'+suffix, 1)
            retry = team_delivery.retry_action(task) if task else None
            hint = 'G Git 재검토  ' if retry else ''
            ui.put(win, h-2, 1, hint+'P 실행 프로필  S 성과·추천  R 새로고침  Esc 뒤로', 1)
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
                if key in ('\n', '\r', c.KEY_ENTER) and task:
                    ui.ask(win, '작업 상세', task_detail(task, ledger.history(task['id']), tm.LABEL),
                           mode='detail')
                elif key in ('g','G') and retry:
                    scope = '모든 변경 및 하위 저장소 · 미추적 파일 포함' if retry.startswith('all-') else '기존 Git 대상'
                    if retry=='all-commit-push':
                        scope += team_contract.NOTICE
                    if ui.ask(win,'Git 재검토 요청 · 실행은 검토 후 별도 승인',
                              '\n'.join([task['project'],task['request'],retry,scope])):
                        team_delivery.retry(ledger,task)
                        message='새 검토 요청 등록 · 기존 실행 승인 없음'
                elif key in ('y','Y') and task and (resume or task['state']=='git_review'):
                    summary = team_delivery.preview(task)
                    if ui.ask(win,'Git 실행 승인 · 표시된 대상에만 적용',summary,mode='git'):
                        done = team_delivery.execute(ledger,task)
                        message = done.get('report') or done['error']
                elif key in ('y','Y') and task and task['state']=='recommendation':
                    localrig.local_only()
                    if ui.ask(win, '추천 팀 승인', task['recommendation']+'\n'+_json(task['profiles'])):
                        ledger.accept(task)
                        message='승인한 프로필로 배정 대기'
                elif key in ('n', 'N'):
                    localrig.local_only()
                    if not project:
                        raise ValueError('P 메뉴에서 프로젝트를 먼저 선택하세요')
                    body = ui.read_line(win, 'Master Lead 작업 요청', require_text=True)
                    waiting = '' if enabled else '\n서비스 비활성 · 접수 후 서비스 시작 대기'
                    if body and ui.ask(win, '작업 등록 확인', f'{project}\n\n{body}{waiting}'+team_contract.notice(body)):
                        new = ledger.request(project, str(uuid.uuid4()), body)
                        message = f"작업 등록됨 · {new['id']}"
                elif key in ('c', 'C') and task:
                    localrig.local_only()
                    if ui.ask(win, '선택 작업 취소 요청', f"{task['id']}\n{task['request']}"):
                        ledger.cancel(task['id'])
                        message = '취소 요청 저장됨 · 처리 상태를 확인하세요'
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

"""Render the selected release separately from the versions running in seats."""
from dataclasses import dataclass
import subprocess
import localrig
import sys
import fleet_codex as fleet
import versions
import recovery
import seat_updates
import runtime_registry as runtimes

SOURCE = "npm" if versions.TARGET==versions.LINUX else "Homebrew"


def info():
    state = versions.status(versions.ROOT)
    current = state['active']
    for value in (current, state['previous']):
        if value is not None:
            versions.version(value)
    try:
        installed = versions.source_for(None)[0]
    except (ValueError, OSError, subprocess.SubprocessError, KeyError):
        installed = None
    return current, installed, state['previous'], fleet.pinned()


def newer(current, installed):
    def key(s):
        return tuple(map(int,versions.version(s).split('.')))
    return bool(installed and (not current or key(installed)>key(current)))


@dataclass
class Report:
    summary: list
    lines: list
    pending: int = 0
    unknown: int = 0
    agy: int = 0


def header(data):
    active, installed, _, pinned = data
    if not installed:
        message = SOURCE+' 설치 버전 미확인'
    elif newer(active,installed):
        message = 'Codex 업데이트 가능  →  '+installed+' ('+SOURCE+')'
    elif active == installed:
        message = SOURCE+' 설치 버전과 동일'
    else:
        message = SOURCE+' 설치 버전  '+installed+' · 전용 버전이 높음'
    return ['적용 목표  Codex '+(active or '미설정'), message,
            '데몬  전용 경로 사용 중' if pinned else '데몬  전용 경로 미적용 · 재시작 필요']


SECTIONS = {'master_pj':'Master $pj', 'codex':'Codex', 'codex_versions':'Codex 버전', 'codex_seats':'좌석 적용',
            'agy_versions':'AGY 버전 관리', 'updates':'업데이트 관리', 'people':'세션 및 보류 관리', 'more':'고급 설정'}


def update_status(data, report):
    active, installed, _, pinned = data
    if newer(active, installed):
        return (active or '미설정')+' → '+installed
    if not installed:
        return '설치 버전 미확인'
    if not pinned:
        return '데몬 재시작 필요'
    if report.pending:
        return f'미적용 {report.pending}개'
    if report.unknown:
        return f'미확인 {report.unknown}개'
    return '설치 기준 최신 ✓' if active == installed else '전용 버전이 높음'


def parent_menu(section):
    if section in ('codex_versions', 'codex_seats', 'master_pj'):
        return 'codex', section
    if section in ('codex', 'agy_versions'):
        return 'updates', section
    return '', section


def section_title(section):
    titles = []
    while section:
        titles.append(SECTIONS[section])
        section, _ = parent_menu(section)
    return ' / '.join(reversed(titles)) or '복구·업데이트'


def menu(data, report, held, section='', follow=''):
    if section == 'master_pj':
        return [('pj_status','연결 상태 확인'),('pj_repair','연결 복구'),('back','돌아가기')]
    if section == 'agy_versions':
        return [('agy_status','설치·배포 버전 확인'), ('agy_update','AGY 업데이트'),
                ('agy_rollback','AGY 이전 버전 복원'), ('back','돌아가기')]
    if section == 'updates':
        labels = [('codex', 'Codex  · '+update_status(data, report))]
        if report.agy:
            labels.append(('agy_versions', 'AGY'))
        return labels + [('rig', 'OpenRig CLI 업데이트 확인'), ('compat', '런타임 호환성'),
                         ('back', '돌아가기')]
    if section in ('codex', 'codex_versions', 'codex_seats'):
        options = actions(data, report)
        seats = [(k, label) for k, label in options if k in ('diagnose', 'apply', 'restart')]
        if (seat_updates.directory()/'state.json').exists():
            seats.append(('update_history','좌석별 적용 기록'))
            try:
                if seat_updates.load()['pending']:
                    seats.append(('cancel_updates','자동 재시도 취소'))
            except (OSError,ValueError,KeyError):
                pass
        if section == 'codex':
            labels = [('codex_versions', '버전 관리')]
            if seats:
                labels.append(('codex_seats', '좌석 적용 및 복구'))
            labels.append(('master_pj','Master $pj'))
        elif section == 'codex_seats':
            labels = seats or [('refresh', '적용할 좌석 없음 · 새로고침')]
        else:
            labels = [(k, label) for k, label in options if k in ('update', 'refresh', 'rollback')]
        return labels + [('back', '돌아가기')]
    if section == 'people':
        return [('sessions','세션 종료·정리'), ('blocked','보류 항목 관리  '+held+'  [B]'),
                ('back','돌아가기')]
    if section == 'more':
        labels = [('continuity','재부팅 전 대화 점검'), ('recover','복구만 실행')]
        if report.agy:
            labels.insert(1, ('agy_repair','AGY 연결 점검·복구'))
        if sys.platform=='darwin' and (localrig.CONFIG/'recover').exists():
            labels.append(('show','실행 중인 에이전트 표시'))
        return labels + [('back','돌아가기')]
    primary = ('guide','점검 및 자동 복구')
    if follow == 'retry':
        primary = ('guide','다시 점검하고 남은 작업 진행')
    elif follow == 'restart' and data[0]:
        primary = ('resume','다음  데몬 재시작 후 좌석 적용')
    people = ('people', SECTIONS['people']+'  · 보류 '+held)
    if follow == 'blocked':
        people = ('blocked','다음  보류 항목 처리  '+held+'  [B]')
    elif follow == 'sessions':
        people = ('sessions','다음  세션 상태 확인')
    return [primary, ('updates',SECTIONS['updates']+'  · Codex '+update_status(data, report)),
            people, ('more',SECTIONS['more'])]


def actions(data, report=None):
    active, installed, previous, pinned = data
    labels = []
    if newer(active,installed):
        labels.append(('update','Codex 업데이트  →  '+installed))
    if active and report and (report.pending or report.unknown):
        labels.append(('diagnose','미적용 좌석 원인 확인'))
        if pinned and report.pending:
            labels.append(('apply','미적용 좌석 업데이트  →  '+active))
    if active and not pinned:
        labels.append(('restart','데몬 재시작 및 좌석 복구'))
    elif active and report and report.pending and sys.platform=='darwin':
        labels.append(('restart','데몬 재시작 · 홈 경로 반영'))
    labels.append(('refresh','Codex 버전 및 좌석 새로고침'))
    labels.append(('rig','OpenRig CLI 업데이트 확인'))
    if previous:
        labels.append(('rollback','이전 버전으로 복원  →  '+previous))
    return labels


def summarize(rows, active):
    groups, details = [], []
    pending = unknown = total = 0
    counts = {}
    recovery.display_states(rows)
    teams = {r["rigName"] for r in rows if r["rigName"] != "kernel"}
    for kernel,title in [(True,'Kernel'),(False,'일반 좌석')]:
        group = [r for r in rows if (r['rigName']=='kernel')==kernel]
        live = matched = 0
        for r in group:
            name = r['logicalId'] if kernel or len(teams)==1 else r['logicalId']+'@'+r['rigName']
            label = r['_display'][0]
            if r['sessionStatus']!='running':
                counts[label] = counts.get(label,0)+1
                details.append('  —          '+name+' · '+label)
                continue
            live += 1
            version = fleet.actual(r)
            if version in ('확인 필요','미확인'):
                mark = '?'
                unknown += 1
            elif not active:
                mark = ' '
            elif version == active:
                mark = '✓'
                matched += 1
            else:
                mark = '!'
                pending += 1
            details.append(f'{mark} {version:<9}  '+name+' · '+label)
        total += live
        groups.append(f'{title} {matched}/{live}' if live and active else f'{title} {live}개 실행')
    if not active:
        status = '전용 버전 미설정'
    elif not total:
        status = '실행 중인 Codex 좌석 없음'
    elif pending:
        status = f'적용 미완료 · 미적용 {pending}개'
    elif unknown:
        status = '좌석 적용 확인 필요'
    else:
        status = f'Codex 실행 {total}/{len(rows)} · 실행 좌석 적용 완료'
    if unknown:
        status += f' · 미확인 {unknown}개'
    other = '  '.join(f'{label} {count}' for label,count in counts.items())
    if other:
        groups.append(other)
    return Report([status, '  '.join(groups)], ['Codex 버전  ✓ 일치  ! 미적용  ? 미확인']+details,
                  pending, unknown)


def seats(output, active):
    try:
        rows = fleet.all_rows(output)
        report = summarize([r for r in rows if r['runtime'] == 'codex'], active)
        agents = [r for r in rows if runtimes.family(r) == 'agy']
        if agents:
            report.agy = len(agents)
            recovery.display_states(agents)
            live = sum(r['sessionStatus'] == 'running' for r in agents)
            sleeping = sum(r['_display'][0] == '휴면' for r in agents)
            details = [f'AGY 실행 {live}/{len(agents)} · 휴면 {sleeping}']
            details.extend('  '+r['canonicalSessionName']+' · '+r['_display'][0] for r in agents)
            report.lines[:0] = details
    except (localrig.Notice,RuntimeError,OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        return Report(['좌석 적용 상태 미확인','R 새로고침'],['좌석 조회 실패',str(exc)[:100]],unknown=1)
    if sys.platform.startswith('linux'):
        try:
            timer = localrig.run('systemctl','--user','is-active','rig-idle.timer',timeout=3).strip()
            report.lines.append('유휴 좌석 관리  '+('활성' if timer=='active' else '상태 확인 필요'))
        except (OSError,subprocess.SubprocessError):
            report.lines.append('유휴 좌석 관리  미확인')
    return report


def diagnose(data, output, progress):
    active, _, _, pinned = data
    lines = ['재시작 사전 검사 · 변경 없음']
    if not pinned:
        lines.append('전용 경로 미적용 · 데몬 재시작 필요')
    home_drift = False
    targets = fleet.rows(output)
    for r in targets:
        if r['sessionStatus']!='running':
            continue
        version = fleet.actual(r)
        if version==active:
            continue
        seat = r['canonicalSessionName']
        progress(seat+' 재시작 조건 확인 중')
        if version in ('미확인','확인 필요'):
            lines.append(seat+' · '+(fleet.resume_failure(r) or '실행 버전 미확인'))
            continue
        reason = fleet.plan_refusal(output, fleet.restart_command(seat), active)
        blocker = fleet.seat_blocker(r)
        if fleet.dynamic(r['rigName']):
            blocker = '동적 팀 실행 중'
        elif r['rigName']=='team-master':
            blocker = fleet.master_guard(targets,active) or blocker
        if blocker:
            lines.append(seat+' · '+blocker)
        if reason:
            home_drift |= 'CODEX_HOME' in reason
            lines.extend([seat, '  '+reason])
        elif not blocker:
            lines.append(seat+' · 사전 검사 통과')
    if home_drift and sys.platform=='darwin':
        lines[1:1] = ['데몬 재시작 · 홈 경로 반영 후 재검사',
                      '불일치가 계속되면 계정별 설정을 확인하세요.']
    return lines


RETRY_NOTICE = '관리 서비스가 작업 중인 좌석을 24시간 내 유휴 시 자동 재시작합니다. 같은 대화와 버전에만 적용합니다.'


def confirm(action,data, guided_run=False):
    current, installed, previous, pinned = data
    target = {'update':installed,'rollback':previous,'apply':current}[action]
    lines = ['대상  Kernel 및 일반 Codex 좌석',
             ('적용할 버전  '+target if action=='apply' else f'{current or "미설정"} → {target}')]
    if target in versions.RESUME_FIX and versions.TARGET!=versions.LINUX:
        lines += ['주의  이 버전에서 Build·QA 복구 실패 이력 있음',
                  '오류  Cannot confirm --add-dir']
    if pinned or guided_run:
        lines.append('버전이 다른 유휴 좌석만 재시작합니다.')
        if (seat_updates.TEAMS/'enabled').is_file():
            lines.append(RETRY_NOTICE)
    else:
        lines.append('전용 버전만 변경합니다. 실행 중인 좌석은 유지합니다.')
    return lines


def execute(action,data,output,progress,cancel):
    localrig.local_only()
    if info()!=data:
        return ['버전 또는 데몬 상태 변경 · 다시 확인하세요.']
    current, installed, previous, pinned = data
    target = {'update':installed,'rollback':previous,'apply':current}[action]
    if action=='update':
        progress(f'1/3  {target} 패키지 준비 및 무결성 확인 중')
        import runtime_compat
        if runtime_compat.managed():
            versions.stage(versions.ROOT,target,launcher=False)
            runtime_compat.require_verified(target)
        else:
            versions.stage(versions.ROOT,target)
    if action=='apply' and pinned:
        import runtime_compat
        if runtime_compat.managed():
            runtime_compat.require_verified(target)
        cancel()
        progress(f'전용 버전 {target} 실행 파일 확인 중')
        versions.verify_staged(versions.ROOT,target)
    if action!='apply':
        cancel()
        progress(f'2/3  전용 버전을 {target}으로 변경 중' if action=='update' else '이전 버전 복원 중')
        versions.switch(versions.ROOT,target)
    if not pinned:
        return [f'전용 버전 변경 완료  {target}', '좌석 적용 대기 · 현재 실행 버전은 유지됩니다.',
                '데몬이 전용 경로로 시작되면 적용됩니다.']
    if target in versions.RESUME_FIX and action!='update':
        cancel()
        versions.refresh_launcher(versions.ROOT)
    prefix = '3/3  ' if action=='update' else ''
    progress(prefix+'좌석별 적용 상태 확인 중')
    try:
        report = fleet.migrate(output,lambda msg:progress(prefix+msg),cancel,expected=target)
    except (localrig.Notice,RuntimeError,ValueError,KeyError,OSError,subprocess.SubprocessError,KeyboardInterrupt) as exc:
        return [f'전용 버전  {target} · 좌석 적용 중단',str(exc)[:120] or '취소됨', '새로고침으로 좌석 상태를 확인하세요.']
    pending = any(any(word in line for word in ('보류','중단')) for line in report)
    return [f'전용 버전  {target}', '일부 좌석 적용 대기' if pending else '좌석 적용 완료']+report


def guided(data, output, progress, cancel, approve, restart_first=False):
    """One local run. A daemon interruption always needs its own consent."""
    localrig.local_only()
    active, installed = data[:2]
    upgrade = not restart_first and newer(active, installed)
    target = installed if upgrade else active
    log = []
    if not restart_first:
        plan = ['이 장비의 Kernel과 Lead를 복구하고 대화 연결을 확인합니다.']
        if target:
            plan += confirm('update' if upgrade else 'apply', data, guided_run=True)
        plan.append('데몬 재시작은 필요할 때 따로 묻습니다.')
        if not approve('점검·복구 시작', plan):
            return [], ''
        if info() != data:
            raise localrig.Notice('버전 또는 데몬 상태 변경 · 다시 확인하세요.')
        log = recovery.recover(progress, cancel)
        current = info()
        if current[:3] != data[:3]:
            return ['버전 변경 감지 · 적용 중단'] + log, 'retry'
        if upgrade:
            log = execute('update', current, output, progress, cancel) + log
    current = info()
    if current[0] != target or (restart_first and current != data):
        return ['적용 목표 변경 · 다시 확인하세요.'] + log, 'retry'
    restart = restart_first or (target and not current[3])
    if restart:
        progress('데몬 재시작 전 작업·입력 상태 확인 중')
        summary = []
        recovery.restart_stamp(cancel, summary)
        if not approve('데몬 재시작 및 좌석 적용', summary + [
                '이 장비의 연결이 잠시 끊깁니다.',
                '복구 후 유휴 좌석에 Codex '+target+'을 적용합니다.', RETRY_NOTICE]):
            return ['데몬 재시작 취소 · 좌석 적용 대기'] + log, 'restart'
        if info() != current:
            raise localrig.Notice('버전 또는 데몬 상태 변경 · 다시 확인하세요.')
        log = recovery.restart(progress, cancel)
        current = info()
        if current[0] != target or not current[3]:
            return ['데몬 전용 경로 또는 버전 확인 필요'] + log, 'retry'
    if target and (restart or not upgrade):
        report = seats(output, target)
        if report.pending:
            log = execute('apply', current, output, progress, cancel) + log
    progress('실행 버전과 저장 대화 확인 중')
    report = seats(output, target)
    issues = []
    checks = recovery.continuity_report(progress, issues)
    if issues:
        return [checks[0]] + issues + log, 'sessions'
    if report.pending or report.unknown:
        details = diagnose(current, output, progress) if target else report.lines
        follow = next_step(current, details, allow_restart=not restart)
        return [report.summary[0], checks[0]] + details + log, follow
    return [checks[0]] + log, ''


def next_step(data, details, allow_restart=True):
    # This hint only changes focus. Each action still runs its own checks.
    if any('보류 작업' in line for line in details) and localrig.blocked_items():
        return 'blocked'
    drift = sys.platform=='darwin' and any('CODEX_HOME' in line for line in details)
    if allow_restart and data[0] and (not data[3] or drift):
        return 'restart'
    return 'retry'


def rig_versions():
    localrig.local_only()
    current = versions.version(localrig.run(localrig.RIG,'--version').split()[0])
    latest = versions.version(localrig.run('npm','view','@openrig/cli','version',
        '--registry=https://registry.npmjs.org','--fetch-retries=0',timeout=15).strip())
    return current, latest


def upgrade_rig(pair):
    """Never replace a daemon's installed program while it is in use."""
    from pathlib import Path
    import os
    if rig_versions()!=pair or not newer(*pair):
        raise localrig.Notice('버전이 변경되었습니다. 다시 확인하세요.')
    root = Path(localrig.run('npm','root','-g').strip())/'@openrig/cli'
    if not Path(localrig.RIG).resolve().is_relative_to(root.resolve()):
        raise localrig.Notice('현재 npm 설치 경로와 rig 경로가 다릅니다.')
    if os.environ.get('OPENRIG_SESSION_NAME') or fleet.DAEMON.exists():
        raise localrig.Notice('데몬 실행 정보가 남아 있습니다. 작업 종료 후 점검 시간에 업데이트하세요.')
    processes = localrig.run('ps','-axo','command=')
    if str(root/'daemon') in processes or 'openrig-daemon' in processes:
        raise localrig.Notice('데몬이 실행 중입니다. 업데이트를 보류했습니다.')
    localrig.run('npm','install','--global','@openrig/cli@'+pair[1],
                 '--registry=https://registry.npmjs.org',timeout=300)
    if localrig.run(localrig.RIG,'--version').split()[0]!=pair[1]:
        raise localrig.Notice('설치 후 버전을 확인할 수 없습니다.')
    return ['OpenRig CLI 업데이트 완료  '+pair[1],'OpenRig 복구에서 데몬을 시작하세요.']

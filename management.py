"""Render the selected release separately from the versions running in seats."""
from collections import Counter
import subprocess
import localrig
import sys
import fleet_codex as fleet
import versions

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


def header(data):
    active, installed, _, pinned = data
    if not installed:
        message = '업데이트 확인 불가 · '+SOURCE+' 경로 확인'
    elif newer(active,installed):
        message = '업데이트 가능  →  '+installed
    elif active == installed:
        message = '업데이트 없음 · '+SOURCE+' 버전과 동일'
    else:
        message = '업데이트 없음 · 전용 버전이 더 높음'
    return ['OpenRig 전용 Codex    '+(active or '미설정'),
            SOURCE+' 설치 버전    '+(installed or '미확인'), message,
            '전용 버전 사용 중' if pinned else '데몬 전용 경로 미적용 · 좌석 전환 대기']


def actions(data):
    active, installed, previous, pinned = data
    labels = [('recover','OpenRig 복구'), ('refresh','버전 및 좌석 새로고침')]
    if sys.platform=='darwin' and (localrig.CONFIG/'recover').exists():
        labels.append(('show','실행 중인 에이전트 표시'))
    if newer(active,installed):
        labels.append(('update','Codex 업데이트  →  '+installed))
    labels.append(('rig','OpenRig CLI 업데이트 확인'))
    if active and pinned:
        labels.append(('apply','보류 좌석에 '+active+' 다시 적용'))
    if previous:
        labels.append(('rollback','이전 버전으로 복원  →  '+previous))
    return labels


def seats(output):
    try:
        rows = fleet.rows(output)
        lines = []
        for kernel,title in [(True,'Kernel'),(False,'일반 좌석')]:
            values = [(r,fleet.actual(r)) for r in rows if (r['rigName']=='kernel')==kernel]
            counts = Counter(v for _,v in values)
            if not values:
                continue
            lines += [title+'   '+'   '.join(f'{v} × {n}' for v,n in counts.items())]
            for r,v in values:
                name = r['logicalId'] if kernel else r['canonicalSessionName']
                state = ' · 작업 중' if r.get('inProgressWorkCount') else ''
                lines.append('  '+v.ljust(10)+name+state)
        if sys.platform.startswith('linux'):
            try:
                timer = localrig.run('systemctl','--user','is-active','rig-idle.timer',timeout=3).strip()
                lines.append('유휴 좌석 관리  '+('활성' if timer=='active' else '상태 확인 필요'))
            except (OSError,subprocess.SubprocessError):
                lines.append('유휴 좌석 관리  미확인')
        return ['좌석별 실제 실행 버전']+lines if lines else ['등록된 Codex 좌석 없음']
    except (localrig.Notice,RuntimeError,OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        return ['좌석 조회 실패 · 새로고침으로 재시도',str(exc)[:100]]


def confirm(action,data):
    current, installed, previous, pinned = data
    target = {'update':installed,'rollback':previous,'apply':current}[action]
    lines = ['대상  Kernel 및 일반 Codex 좌석',
             ('적용할 버전  '+target if action=='apply' else f'{current or "미설정"} → {target}')]
    if target=='0.178.0' and versions.TARGET!=versions.LINUX:
        lines += ['주의  이 버전에서 Build·QA 복구 실패 이력 있음',
                  '오류  Cannot confirm --add-dir']
    if pinned:
        lines.append('유휴 좌석만 재시작합니다. 작업 중인 좌석은 보류합니다.')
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
        versions.stage(versions.ROOT,target)
    if action!='apply':
        cancel()
        progress(f'2/3  전용 버전을 {target}으로 변경 중' if action=='update' else '이전 버전 복원 중')
        versions.switch(versions.ROOT,target)
    if not pinned:
        return [f'전용 버전 변경 완료  {target}', '좌석 적용 대기 · 현재 실행 버전은 유지됩니다.',
                '데몬이 전용 경로로 시작되면 적용됩니다.']
    prefix = '3/3  ' if action=='update' else ''
    progress(prefix+'좌석별 적용 상태 확인 중')
    try:
        report = fleet.migrate(output,lambda msg:progress(prefix+msg),cancel)
    except (localrig.Notice,RuntimeError,ValueError,KeyError,OSError,subprocess.SubprocessError,KeyboardInterrupt) as exc:
        return [f'전용 버전  {target} · 좌석 적용 중단',str(exc)[:120] or '취소됨', '새로고침으로 좌석 상태를 확인하세요.']
    pending = any(any(word in line for word in ('보류','중단','다음 실행')) for line in report)
    return [f'전용 버전  {target}', '일부 좌석 적용 대기' if pending else '좌석 적용 완료']+report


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

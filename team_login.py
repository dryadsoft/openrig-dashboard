"""Login and queue restoration. Never create tasks, bootstrap a new team or stop a seat."""
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
from contextlib import contextmanager
import sys
import subprocess
import time

import localrig
import mac_recovery
import recovery
import runtime_compat
import team_manager as tm
from team_rig import write_json

RESUMABLE = {'expanding','launching','dispatch','running','evaluation','approved','reporting','closing'}


def before_boot(row, boot):
    return timestamp_before(row.get('sessionStartedAt'),boot)


def timestamp_before(value, boot):
    try:
        stamp = datetime.fromisoformat(value.replace('Z','+00:00'))
        return bool(stamp.tzinfo and 0 < stamp.timestamp() < boot <= time.time())
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def eligible(row, boot):
    if (not before_boot(row, boot) or row.get('intentionallyStopped') is not False
            or row.get('needsAttention') is not False or row.get('heldReason')
            or row.get('terminalActive') or row.get('arbitratedNeedsInput')
            or (row.get('runtime'),row.get('resumeType')) not in
               (('codex','codex_id'),('agy-managed','community:agy-managed'))
            or row.get('restorePolicy') != 'resume_if_possible' or not row.get('resumeToken')):
        return False
    if row['sessionStatus'] != 'detached':
        return recovery.eligible(row)
    return row.get('lifecycleState') == 'recoverable'


def safe_input(name):
    state = localrig.rig('seat','status',name)
    guard = state.get('typingGuard') or {}
    sessions = localrig.run('tmux','list-sessions','-F','#{session_name}').splitlines()
    return (name not in sessions and state.get('origin')=='launched'
            and (state.get('nativeInput') or {}).get('unresolved')==[]
            and guard.get('heldCount')==0 and guard.get('pending') is False
            and localrig.rig('seat','held-messages',name).get('total')==0)


def resume(rig, name, role, row, boot, journal, save):
    key = row['nodeId']
    seat = row['canonicalSessionName']
    if row.get('intentionallyStopped'):
        print(seat, '수동 중지 유지')
        return
    agy = row.get('runtime')=='agy-managed'
    if agy:
        import team_agy
        profile = rig._state(name)['agy'][role]
    if row['sessionStatus']=='running':
        if agy:
            team_agy.verify(row,profile)
        tm.require(row['startupStatus']=='ready' and
                   (agy or (row.get('identityVerdict') or {}).get('verdict')=='verified'), '좌석 준비 대기')
        if key in journal:
            tm.require(row.get('resumeToken')==journal[key] and row.get('restoreOutcome')=='resumed',
                       '복원된 대화 확인 필요')
        return
    tm.require(eligible(row,boot), '복원 조건 미충족')
    tm.require(key not in journal, '기존 복원 시도 확인 필요')
    args = ('launch',row['rigId'],row['logicalId'])
    plan = localrig.rig(*args,'--plan')
    effects = plan.get('nonTargetEffects') or {}
    sid = (plan.get('snapshotSelection') or {}).get('snapshotId')
    tm.require(sid and plan.get('ok') and plan.get('planOnly') and
               [(n['nodeId'],n['logicalId']) for n in plan['targetNodes']]==[(key,row['logicalId'])]
               and effects.get('mode')=='unchanged' and effects.get('affected')==[],
               '단일 좌석 복원 계획 확인 필요')
    state = rig._state(name)
    if agy:
        team_agy.check_preset()
        team_agy.binary(profile)
    else:
        runtime_compat.launch_version(state.get('requested_version') if name==tm.MASTER
                                      else state.get('runtime_version'))
    current = rig._inventory(name,state)[1][role]
    tm.require(eligible(current,boot) and all(current[k]==row[k] for k in
               ('nodeId','rigId','resumeToken','sessionStartedAt','sessionStatus'))
               and safe_input(seat), '좌석 변경 또는 입력 대기')
    localrig.local_only()
    # Record before submission. A timeout may mean the daemon accepted the launch.
    journal[key] = row['resumeToken']
    save()
    if row['sessionStatus']!='detached':
        args += ('--snapshot-id',sid)
    result = localrig.rig(*args)
    restored = rig._inventory(name,state)[1][role]
    if agy:
        team_agy.verify(restored,profile)
        tm.require(result.get('ok') and restored.get('restoreOutcome')=='resumed' and
                   restored.get('resumeToken')==journal[key] and restored['nodeId']==key,'AGY 대화 복원 확인 필요')
    else:
        tm.require(result.get('ok') and recovery.restored(row,restored),'복원 결과 확인 필요')
    print(seat, '대화 복원 확인')


def restore_group(rig, name, boot, journal, save):
    with rig._lock(name):
        state = rig._state(name)
        if state.get('stop_intent') or state.get('restore_attempt'):
            return
        group, rows = rig._inventory(name,state)
        if not group or group['lifecycleState']=='stopped':
            return
        lead = rows.get('master') or rows['lead']
        if lead.get('intentionallyStopped'):
            return
        for role in state['launched']:
            resume(rig,name,role,rows[role],boot,journal,save)


@contextmanager
def lead_lock():
    # rig-idle also checks persistent Leads on Linux. Re-read state under its lock.
    path = Path.home()/'.local/state/rig-idle/lock'
    if sys.platform.startswith('linux') and path.is_file():
        with path.open('r') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            yield
    else:
        yield


def restore_tasks(store, rig, boot, journal, save):
    with lead_lock():
        restore_group(rig,tm.MASTER,boot,journal,save)
    if rig.status(tm.MASTER)!='ready':
        tm.require(rig.status(tm.MASTER)=='stopped','Master 준비 대기')
        return
    pending = []
    for task in store.rows():
        if task['state'] not in RESUMABLE:
            continue
        try:
            tm.require(task['name']=='team-'+task['id'],'작업 ID 불일치')
            store.cwd(task)
            restore_group(rig,task['name'],boot,journal,save)
        except Exception as exc:
            pending.append(task['id'])
            print(task['id'],type(exc).__name__,file=sys.stderr)
    tm.require(not pending,'동적 팀 복원 확인 필요')


def run():
    tm.require(sys.platform in ('darwin','linux') and not os.getenv('OPENRIG_SESSION_NAME'),
               '로컬 로그인 서비스 전용')
    root = tm.ROOT
    if not (root/'enabled').is_file():
        return
    boot = recovery.boot_time()
    tm.require(boot and boot<=time.time(),'부팅 시각 미확인')
    path = root/'login-recovery.json'
    with (root/'manager.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        data = json.loads(path.read_text()) if path.is_file() else {}
        if data.get('boot')!=boot:
            data = dict(boot=boot,attempts=0,launches={})
        if data.get('done') or not (root/'enabled').is_file():
            return
        if data['attempts']>=20:
            print('자동 복구 보류 · Dashboard M에서 확인하세요',file=sys.stderr)
            return
        def save():
            write_json(path,data)
        data['attempts']+=1
        save()
        localrig.local_only()
        rig = tm.Rig(root/'rigs')
        tm.require(rig.unattended,'무인 Master 설정 확인 필요')
        # On Ubuntu systemd starts the authenticated daemon before this service.
        if sys.platform=='darwin':
            mac_recovery.start_if_needed()
        status = localrig.rig('status')
        daemon = status['daemon']
        tm.require(daemon.get('healthy') and all(daemon['bearerChecks'].get(k)=='configured'
                   for k in ('operator','terminal')), '인증 데몬 준비 대기')
        kernel = recovery.roster(None) if sys.platform=='darwin' else {}
        for key,row in kernel.items():
            if (key[0]=='kernel' and before_boot(row,boot) and recovery.eligible(row)
                    and row['nodeId'] not in data['launches']):
                data['launches'][row['nodeId']]=row.get('resumeToken')
                save()
                print(key[1],recovery.restore_one(key,row,lambda:None))
        tm.require(localrig.rig('status')['kernel']['state']=='ready','Kernel 준비 대기')
        import pj_link
        if root==pj_link.ROOT:
            pj_link.auto_connect()
        store = tm.Ledger(root)
        try:
            restore_tasks(store,rig,boot,data['launches'],save)
        finally:
            store.db.close()
        data.update(done=True,finished=time.time())
        save()
        print('로그인 복구 확인 완료',boot)


def main():
    try:
        run()
    except Exception as error:
        print(str(error)[:120] if isinstance(error,ValueError) else type(error).__name__,file=sys.stderr)
        sys.exit(1)


def idle_prompt(seat, *, interrupted=False):
    target = '=' + seat
    panes = localrig.run('tmux','list-panes','-s','-t',target,'-F',
                         '#{session_attached} #{pane_in_mode} #{pane_dead}')
    if panes.splitlines() != ['0 0 0']:
        return False
    screen = localrig.run('tmux','capture-pane','-p','-J','-t',target+':')
    lines = [line.strip() for line in screen.splitlines() if line.strip()]
    prompt = max((i for i,line in enumerate(lines) if line.startswith('›')),default=-1)
    return (2 <= prompt < len(lines)-1 and lines[prompt]=='› Ask Codex to do anything'
            and (not interrupted or lines[prompt-2].startswith('■ Conversation interrupted'))
            and set(lines[prompt-1])==set(lines[prompt+1])=={'─'}
            and 'esc to interrupt' not in screen.lower() and 'background terminal' not in screen.lower())


def safe_prompt(store,task,item,row,*,interrupted):
    key,seat = item['qitemId'],item['destinationSession']
    if (row.get('runtime')!='codex' or row['canonicalSessionName']!=seat
            or row.get('sessionStatus')!='running' or row.get('startupStatus')!='ready'
            or row.get('intentionallyStopped') is not False or row.get('terminalActive') is not False
            or row.get('needsAttention') is not False or row.get('arbitratedNeedsInput')
            or (row.get('agentActivity') or {}).get('state') not in ('idle','unknown')
            or row.get('heldReason') or row.get('inProgressWorkCount')!=int(interrupted)
            or row.get('pendingWorkCount')!=int(not interrupted) or row.get('blockedWorkCount')!=0
            or (row.get('identityVerdict') or {}).get('verdict')!='verified'
            or not recovery.live_codex_identity(row,None)):
        return False
    status = localrig.rig('seat','status',seat)
    activity = status.get('activityState') or {}
    guard = status.get('typingGuard') or {}
    if (guard.get('nodeId')!=row['nodeId'] or guard.get('pending') is not False
            or guard.get('heldCount')!=0 or guard.get('effective') is not False
            or (status.get('nativeInput') or {}).get('unresolved')!=[]
            or activity.get('activity')!='idle-at-prompt' or activity.get('backgroundWork')
            or (activity.get('needsInput') or {}).get('count')!=0
            or localrig.rig('seat','held-messages',seat).get('total')!=0
            or store.get(task['id'])['version']!=task['version']
            or not idle_prompt(seat,interrupted=interrupted)):
        return False
    current = tm.receipt(key)
    fields = ('state','pickup','tsCreated','claimedAt','tsUpdated','body','tags','sourceSession','destinationSession',
              'blockedOn','handedOffTo','expiresAt','lastHeartbeat','lastNudgeAttempt')
    if (any(current.get(k)!=item.get(k) for k in fields)
            or not idle_prompt(seat,interrupted=interrupted)):
        return False
    return True


def resume_claim(store, rig, task, name, role, item):
    """Called under manager.lock after team_policy.response verified the original payload."""
    path = store.root/'login-recovery.json'
    if (item['state']!='in-progress' or not task.get('unattended') or not rig.unattended
            or task['state'] not in ('planning','running','evaluation')
            or item.get('blockedOn') or item.get('handedOffTo') or item.get('expiresAt')
            or not path.is_file() or os.getenv('OPENRIG_SESSION_NAME')):
        return
    data = json.loads(path.read_text())
    key, seat = item['qitemId'], item['destinationSession']
    boot = data['boot']
    if (not data.get('done') or key in data.get('nudges',{})
            or not 0 <= time.time()-data['finished'] <= 180
            or not all(timestamp_before(item.get(field),boot) for field in ('claimedAt','tsUpdated'))
            or recovery.boot_time()!=boot):
        return
    state = rig._state(name)
    if state.get('stop_intent') or state.get('restore_attempt') or role not in state['launched']:
        return
    row = rig._inventory(name,state)[1][role]
    token = data['launches'].get(row['nodeId'])
    if (not token or token!=row.get('resumeToken') or row.get('restoreOutcome')!='resumed'
            or not timestamp_before(row.get('sessionStartedAt'),data['finished'])
            or timestamp_before(row.get('sessionStartedAt'),boot)
            or not safe_prompt(store,task,item,row,interrupted=True)):
        return
    # A timeout can mean delivery succeeded. Never replay an uncertain send.
    record = dict(seat=seat,attempted=time.time(),confirmed=False)
    data.setdefault('nudges',{})[key] = record
    write_json(path,data)
    message = (f'로그인 복구 · 기존 큐 {key} 상태와 작업 기록을 확인하세요. '
               '본인 담당 in-progress 상태이고 중단된 경우에만 기존 범위에서 이어서 진행하세요. '
               '완료 작업, 외부 작업을 반복하거나 새 큐를 생성하지 마세요. 승인 대기는 유지하세요.')
    localrig.run(localrig.RIG,'send',seat,message,'--wait-for-idle','1','--verify',timeout=12)
    record['confirmed'] = True
    write_json(path,data)


PICKUP_DELAY = 180
ACK_DELAY = 120


def recover_pending(store,rig,task,role,item):
    """Under manager.lock, after response validation. Never change queue ownership."""
    key = item['qitemId']
    alerts = dict(task.get('pickup_alerts',{}))
    previous = alerts.get(key,{})
    if item.get('state')!='pending':
        if key in alerts:
            del alerts[key]
            return store.save(task,'pickup_end',pickup_alerts=alerts,error=task.get('error',''))
        return task
    if (not rig.unattended or not task.get('unattended') or os.getenv('OPENRIG_SESSION_NAME')
            or task['state']!='running' or task.get('route')!='team'
            or role not in ('build','review','qa') or key not in task.get('sent',[])
            or key!=tm.queue_id(task,role) or (item.get('pickup') or {}).get('state')!='unclaimed'
            or any(item.get(k) for k in ('claimedAt','blockedOn','handedOffTo','expiresAt','lastHeartbeat'))
            or not timestamp_before(item.get('tsUpdated'),time.time()-PICKUP_DELAY)
            or (item.get('lastNudgeAttempt') and not timestamp_before(
                item['lastNudgeAttempt'],time.time()-PICKUP_DELAY))):
        return task
    seat,name = item['destinationSession'],task['name']
    if seat!=rig.address(name,role) or task.get('members',{}).get(role)!=seat:
        return task

    def record(status,**fields):
        entry = dict(role=role,status=status,seat=seat,**fields)
        if entry==previous:
            return task
        alerts[key] = entry
        return store.save(task,'pickup_'+status,pickup_alerts=alerts,error=task.get('error',''))

    if previous.get('attempted'):
        if time.time()-previous['attempted']>=ACK_DELAY:
            return record('failed',attempted=previous['attempted'])
        return task
    lock = store.cwd(task)/'.production-loop'/'attribution.json.lock'
    if os.path.lexists(lock):
        return record('locked')
    try:
        state = rig._state(name)
        if state.get('stop_intent') or state.get('restore_attempt') or role not in state['launched']:
            return task
        row = rig._inventory(name,state)[1][role]
        if row.get('runtime')!='codex':
            return task
        if not safe_prompt(store,task,item,row,interrupted=False):
            return record('waiting')
        if os.path.lexists(lock):
            return record('locked')
    except (OSError,ValueError,KeyError,localrig.Notice,subprocess.SubprocessError):
        return record('waiting')
    # Persist before sending. A timeout does not prove non-delivery.
    updated = record('retry',attempted=time.time())
    message = (f'미인수 큐 복구 · {key} 원문과 상태를 확인하세요. 본인 담당 pending 항목인 경우에만 '
               '기존 큐를 인수하고 원래 범위에서 진행하세요. 이미 인수했거나 완료된 작업은 반복하지 마세요. '
               '새 큐를 만들거나 승인·잠금을 우회하지 마세요.')
    try:
        output = localrig.run(localrig.RIG,'send',seat,message,'--verify',timeout=12)
        if 'unconfirmed' not in output.lower():
            return updated
    except (OSError,localrig.Notice,subprocess.SubprocessError):
        pass
    alerts = {**alerts,key:dict(alerts[key],status='uncertain')}
    return store.save(updated,'pickup_uncertain',pickup_alerts=alerts,error=task.get('error',''))


if __name__=='__main__':
    main()

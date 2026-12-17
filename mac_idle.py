#!/usr/bin/env python3
"""Per-user OpenRig on-demand coordinator. Only restore our own stopped seats."""
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path.home() / '.local/share/openrig/on-demand'
DELAY = 900
TAG = 'on-demand'
SEAT_ADDRESS = re.compile(r'dev-[a-z0-9_-]+@[a-z][a-z0-9_-]*')
PHASES = {'armed', 'awake', 'cancelled', 'error', 'launching', 'stopped', 'stopping'}
TRANSIENT = {'seat or lead busy','team work','sampling gap','new activity','recent client',
             'pending follow-up','held message','draft or active terminal','background process',
             'AGY background process','AGY input or work','last check changed'}

def run(*args, timeout=25):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE,
                          timeout=timeout).stdout

def rig(*args):
    return json.loads(run('rig', *args, '--json', timeout=150))

def check(ok, reason):
    if not ok:
        raise ValueError(reason)

def save(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2))
    tmp.replace(path)

def nodes(team):
    return {x['canonicalSessionName']: x for x in rig('ps','--nodes','--rig',team,'--full')}

def agy(x):
    return x.get('runtime')=='agy-plain' and x.get('logicalId')=='dev.agy'

def conversation(x):
    token=x['resumeToken']
    check(x['resumeType']=='community:agy-plain' and re.fullmatch('[a-zA-Z0-9-]+',token),
          'unknown AGY conversation')
    db=Path.home()/'.gemini/antigravity-cli/conversations'/(token+'.db')
    check(db.is_file() and db.stat().st_size>0,'missing AGY conversation')
    return db

def agy_verified(x,seat):
    procs=tree(seat)
    ids=[pid for pid,cmd,_ in procs if cmd=='agy']
    if len(ids)!=1:
        return False
    args=run('ps','-p',ids[0],'-o','command=').split()
    return (args[0]==str(Path.home()/'.local/bin/agy') and '--conversation' in args
            and args[args.index('--conversation')+1:][:1]==[x['resumeToken']])

def agy_prompt(screen):
    lines=screen.rstrip().splitlines()
    return (len(lines)>=4 and lines[-3]=='> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)'
            and lines[-1].startswith('? for shortcuts') and 'esc to interrupt' not in screen.lower())

def identity(x):
    check(x['restorePolicy']=='resume_if_possible','no resume policy')
    if agy(x):
        conversation(x)
    else:
        check(x['runtime']=='codex' and x['resumeToken'] and x['resumeType']=='codex_id','no Codex continuity')
    check(Path(x['cwd']).is_dir(), 'missing cwd')
    return [x['rigId'], x['nodeId'], x['logicalId'], x['cwd'],
            hashlib.sha256(x['resumeToken'].encode()).hexdigest()]

def plan(team, x, snapshot):
    args = ['launch',team,x['logicalId'],'--snapshot-id',snapshot]
    p = rig(*args,'--plan')
    check(p['ok'] and p['planOnly'] and p['snapshotSelection']['snapshotId']==snapshot
          and [t['nodeId'] for t in p['targetNodes']]==[x['nodeId']]
          and p['nonTargetEffects']['mode']=='unchanged' and not p['nonTargetEffects']['affected'],
          'unsafe restore plan')
    return args

def wake(team, seat, x, state, item, path):
    interrupted=(state['phase']=='awake' and not x['intentionallyStopped']
                 and x['sessionStatus'] in ('exited','lost') and not x['heldReason'])
    check((interrupted or (state['phase']=='stopped' and x['intentionallyStopped']
          and x['sessionStatus']=='exited')) and not x['needsAttention']
          and identity(x)==state['id'], 'changed stopped seat')
    qid = item['qitemId']
    check(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,199}', qid), 'bad id')
    args = plan(team,x,state['snapshot'])
    check(same_assignment(qid,item), 'work changed')
    save(path,dict(state,phase='launching',item=qid))
    result=rig(*args)
    check(result.get('ok'), 'launch failed')
    for _ in range(40):
        y=nodes(team)[seat]
        if y['sessionStatus']=='running' and y['startupStatus']=='ready' and (agy_verified(y,seat) if agy(y) else (y.get('identityVerdict') or {}).get('verdict')=='verified'):
            check(identity(y)==state['id'], 'different conversation')
            save(path,dict(state,phase='awake',item=qid))
            print('restored',seat,qid,flush=True)
            if item['state']=='pending' and pending_assignment(qid,item):
                run('rig','send',seat,'Lead assignment '+qid+'. Read rig queue show '+qid+' --full --json, claim only if pending and assigned to you. Return results to your Lead and close after handoff.')
            return
        time.sleep(2)
    raise ValueError('readiness timeout')

def pending_assignment(qid,item):
    return item['state']=='pending' and same_assignment(qid,item)

def same_assignment(qid,item):
    current=rig('queue','show',qid)
    return (current['state']==item['state'] and current['qitemId']==qid
            and route(current)==route(item))

def assignment(seat):
    items=rig('queue','list','-A','--destination',seat,'--limit','2')
    check(len(items)==1 and items[0]['state'] in ('pending','in-progress'),
          'expected exactly one pending or in-progress assignment')
    item=items[0]
    check(route(item)[2]==seat and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,199}',item['qitemId']),
          'invalid assignment')
    return item

def verify_recovery_runtime():
    check(os.environ.get('OPENRIG_RECOVERY_PINNED')=='1'
          and os.environ.get('OPENRIG_RECOVERY_VERSION')=='0.177.4',
          'verify daemon Codex 0.177.4 in the recovery menu first')

def failed_shell(x,seat):
    check(x['runtime']=='codex' and x['sessionStatus']=='running'
          and (x.get('identityVerdict') or {}).get('verdict')=='mismatch'
          and not x['intentionallyStopped'] and not x['heldReason'], 'seat is active or held')
    status=rig('seat','status',seat)
    check(status['origin']=='launched' and not status['nativeInput']['unresolved']
          and not status['typingGuard']['heldCount'] and not status['typingGuard']['pending']
          and not rig('seat','held-messages',seat)['total'], 'unresolved input or adopted seat')
    check(seat not in run('tmux','list-clients','-F','#{client_session}').splitlines(),
          'seat has attached client')
    procs=tree(seat)
    check([cmd for _,cmd,_ in procs]==['zsh'], 'seat has active processes')
    lines=run('tmux','capture-pane','-p','-J','-t','='+seat+':').rstrip().splitlines()
    check(len(lines)>=2 and 'Cannot confirm --add-dir in the current workspace before resuming' in
          '\n'.join(lines[-12:-1]) and re.fullmatch(r'\s*(?:╰─\s*❯?|❯)|(?:[\w.-]+@[\w.-]+\s+)?[~/\w.-]+\s?%|[%$#]',lines[-1]),
          'expected resume failure followed by empty shell prompt')
    return procs[0][0],lines

def recover(seat):
    check(SEAT_ADDRESS.fullmatch(seat), 'invalid seat')
    item=assignment(seat)
    team,lead,_=route(item)
    path=ROOT/(seat+'.json')
    state=json.loads(path.read_text())
    rows=nodes(team)
    x=rows[seat]
    check(rows[lead]['sessionStatus']=='running' and x['runtime']=='codex'
          and identity(x)==state['id'] and state.get('snapshot'), 'seat identity or Lead changed')
    if x['sessionStatus']=='running':
        check(item['state']=='pending','running assignment protected')
        stamp=failed_shell(x,seat)
        verify_recovery_runtime()
        sid=snapshot(team,x)
        check(assignment(seat)['qitemId']==item['qitemId'] and pending_assignment(item['qitemId'],item), 'work changed')
        current=nodes(team)[seat]
        check(identity(current)==state['id'] and failed_shell(current,seat)==stamp,'seat changed')
        result=rig('seat','stop',seat,'--reason','Operator recovery of failed Codex resume')
        check(result['ok'],'stop uncertain')
        state=dict(state,snapshot=sid,phase='stopped')
        save(path,state)
        x=nodes(team)[seat]
    elif seat in run('tmux','list-sessions','-F','#{session_name}').splitlines():
        raise ValueError('live terminal exists for inactive seat')
    elif x['intentionallyStopped']:
        check(item['state']=='pending' and state['phase']=='stopped' and item['qitemId']!=state['item']
              and item['tsCreated']>state['since'], 'operator-stopped seat')
    else:
        check(state['phase'] in ('awake','cancelled','error','launching','armed','stopped')
              and not x['heldReason'], 'seat is held')
        if x['sessionStatus']=='detached':
            # The terminal was explicitly checked absent above. Never reuse a live pane.
            x=dict(x,sessionStatus='lost')
        state=dict(state,phase='awake')
    wake(team,seat,x,state,item,path)

def route(item):
    seat=item['destinationSession']
    member,team=seat.split('@')
    lead=item['sourceSession']
    check(all(re.fullmatch('[a-z][a-z0-9_-]*',s) for s in (member,team)),
          'invalid address')
    check(team not in ('kernel','coordination') and lead.endswith('-lead@'+team)
          and lead.count('@')==1 and member.startswith('dev-') and 'lead' not in member
          and TAG in (item['tags'] or []), 'not a managed task')
    return team,lead,seat

def idle_candidate(x):
    a=x['activityState']
    return (x['nodeKind']=='agent' and x['sessionStatus']=='running'
            and x['startupStatus']=='ready' and x['lifecycleState']=='running'
            and not x['needsAttention'] and not x.get('pendingWorkCount')
            and not x['hasAssignedWork'] and not x['assignedWorkCount'] and not x['heldReason']
            and not x['intentionallyStopped'] and not a.get('backgroundWork') and not a['needsInput']['count'])

def idle(x):
    if not idle_candidate(x):
        return False
    a=x['activityState']
    if agy(x):
        return agy_verified(x,x['canonicalSessionName'])
    return (x['runtime']=='codex' and x['identityVerdict']['verdict']=='verified'
            and not x['terminalActive']
            and a['activity']=='idle-at-prompt' and a['needsInput']['count']==0
            and not a.get('backgroundWork') and x['agentActivity'].get('rawEvent')=='Stop'
            and x['agentActivity']['state'] in ('idle','unknown'))

def tree(seat):
    panes=run('tmux','list-panes','-s','-t','='+seat,'-F','#{pane_pid}').splitlines()
    check(len(panes)==1,'multiple panes')
    rows=[line.split(None,3) for line in run('ps','-axo','pid=,ppid=,rss=,comm=').splitlines()]
    pids=panes[:]
    for p in pids:
        pids.extend(pid for pid,parent,_,_ in rows if parent==p)
    return [(pid,Path(cmd).name,int(rss)) for pid,_,rss,cmd in rows if pid in pids]

def hook_stamp(node):
    hook=node['agentActivity']
    return [hook['generation'],hook['turnId'],hook['eventSeq'],hook['eventAt']]

def window_pulse(node):
    activity=node.get('activityState') or {}
    return (node['runtime']=='codex' and activity.get('decidedBy')=='window-sampling'
            and activity['activity']=='working'
            and idle_candidate(node) and node['identityVerdict']['verdict']=='verified'
            and node['agentActivity'].get('rawEvent') in (None,'Stop'))

def codex_prompt(seat):
    screen=run('tmux','capture-pane','-pt','='+seat+':')
    inputs=[s.rstrip() for s in screen.splitlines() if s.startswith('›')]
    check(inputs and inputs[-1]=='› Ask Codex to do anything' and 'esc to interrupt' not in screen
          and 'background terminal' not in screen.lower(),'draft or active terminal')
    return screen

def guard(team,lead,seat):
    rows=nodes(team)
    x=rows[seat]
    # Periodic tmux redraws can briefly make a stopped Codex turn look busy.
    # Require a fresh, fully idle observation after such a pulse.
    observed=[x,rows[lead]]
    busy=[node for node in observed if not idle(node)]
    if busy:
        check(not any(r['hasAssignedWork'] for r in rows.values()),'team work')
        check(not agy(x) and all(window_pulse(node) for node in busy),'seat or lead busy')
        for name in (seat,lead):
            if not idle(rows[name]):
                codex_prompt(name)
        time.sleep(6)
        rows=nodes(team)
        x=rows[seat]
        refreshed=[x,rows[lead]]
        check(all(idle(node) for node in refreshed),'seat or lead busy')
    check(not any(r['hasAssignedWork'] for r in rows.values()),'team work')
    status=rig('seat','status',seat)
    check(status['origin']=='launched' and not status['nativeInput']['unresolved']
          and not status['typingGuard']['heldCount'] and not status['typingGuard']['pending'],
          'held input or adopted')
    check(not rig('seat','held-messages',seat)['total'],'held message')
    check(not rig('queue','list','-A','--source',seat),'pending follow-up')
    clients=run('tmux','list-clients','-F','#{client_session} #{client_activity}').splitlines()
    activity=[int(line.split()[1]) for line in clients if line.split()[0]==seat]
    # Client timestamps are in the stamp. Any change resets the full idle interval.
    procs=tree(seat)
    if agy(x):
        check(sorted(cmd for _,cmd,_ in procs)==['agy','zsh'],'AGY background process')
        screen=run('tmux','capture-pane','-pt','='+seat+':')
        check(agy_prompt(screen),'AGY input or work')
        return x,[identity(x),conversation(x).stat().st_mtime_ns,activity,
                  [p for p,_,_ in procs],hashlib.sha256(screen.encode()).hexdigest()]
    allowed={'zsh','sh','bash','codex','node','node_repl','SkyComputerUseClient',
             'server-sequential-thinking','context7-mcp@latest','codex-code-mode-host'}
    check(all(cmd in allowed for _,cmd,_ in procs) and sum(cmd=='codex' for _,cmd,_ in procs)==1,
          'background process')
    screen=codex_prompt(seat)
    return x,[identity(x),hook_stamp(x),hook_stamp(rows[lead]) if rows[lead]['runtime']=='codex' else None,
              activity,[p for p,_,_ in procs],hashlib.sha256(screen.encode()).hexdigest()]

def snapshot(team,x):
    if agy(x):
        conversation(x)
    else:
        args=['seat','history','--rig',x['rigId'],'--node-id',x['nodeId']]
        h=rig(*args)['histories'][-1]
        check(h['tokenState']=='present' and h['resumeType']==x['resumeType'],'history unavailable')
        check(rig(*args,'--snapshot-id',h['snapshotId'],'--history-session-id',h['historySessionId'])['eligibleForAttempt'],
              'resume unavailable')
    # Periodic snapshots expire. Keep a durable, explicit snapshot per handoff.
    created=run('rig','snapshot',team)
    sid=re.search(r'^Snapshot created: ([A-Z0-9]{26})$',created,re.M)[1]
    plan(team,x,sid)
    return sid

def stop_verified(team,lead,seat,x,stamp,qid,path,reason):
    sid=snapshot(team,x)
    check(guard(team,lead,seat)[1]==stamp,'last check changed')
    record=dict(phase='stopping',id=identity(x),snapshot=sid,item=qid,
                since=dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z'))
    save(path,record)
    result=rig('seat','stop',seat,'--reason','Lead handoff '+qid+' complete, '+reason)
    check(result['ok'] and nodes(team)[seat]['intentionallyStopped'],'stop uncertain')
    save(path,dict(record,phase='stopped'))
    print('stopped',seat,qid)

def manage(item):
    team,lead,seat=route(item)
    path=ROOT/(seat+'.json')
    state=json.loads(path.read_text()) if path.exists() else {}
    phase=state.get('phase')
    qid=item['qitemId']
    if phase in ('launching','stopping','error'):
        return
    if phase in ('awake','armed','cancelled') and state.get('snapshot') and item['state']=='pending':
        rows=nodes(team)
        x=rows[seat]
        if x['sessionStatus']!='running':
            if (x['intentionallyStopped'] or not state.get('snapshot') or
                    state.get('id')!=identity(x) or rows[lead]['sessionStatus']!='running'):
                return
            wake(team,seat,x,dict(state,phase='awake'),item,path)
            return
    if phase=='stopped':
        if item['state']=='pending' and qid!=state['item'] and item['tsCreated']>state['since']:
            rows=nodes(team)
            if rows[seat]['sessionStatus']=='running':
                save(path,dict(state,phase='awake',item=qid,stamp=None))
                return
            check(lead in rows and rows[lead]['sessionStatus']=='running','missing lead')
            wake(team,seat,rows[seat],state,item,path)
        return
    retry=phase=='cancelled' and qid==state['item'] and state.get('reason') in TRANSIENT
    if item['state']!='done' or item['closureReason'] not in ('no-follow-on','handed_off_to'):
        if phase=='armed':
            save(path,dict(state,phase='awake',item=qid,stamp=None))
        return
    if phase=='armed' and qid!=state['item']:
        state={}
        phase=None
    if phase!='armed' and not retry:
        updated=dt.datetime.fromisoformat(item['tsUpdated'].replace('Z','+00:00')).timestamp()
        if time.time()-updated>DELAY:
            return
    try:
        x,stamp=guard(team,lead,seat)
        state.pop('reason', None)  # A prior cancellation is not the current idle state.
        if not state.get('stamp'):
            closed=rig('queue','show',qid,'--full')['closingTransition']
            check(closed['actorSession'] in (seat,lead),'unconfirmed handoff')
            age=time.time()-dt.datetime.fromisoformat(closed['ts'].replace('Z','+00:00')).timestamp()
            check(0<=age and (retry or age<DELAY),'old handoff')
            save(path,dict(state,phase='armed',item=qid,stamp=stamp,start=time.time(),seen=time.time()))
            print('armed',seat,qid)
            return
        check(state['stamp']==stamp,'new activity')
        check(0<=time.time()-state['seen']<=150,'sampling gap')
        if time.time()-state['start']<DELAY:
            save(path,dict(state,seen=time.time()))
            return
        stop_verified(team,lead,seat,x,stamp,qid,path,'15 minutes idle')
    except Exception as e:
        current=json.loads(path.read_text()).get('phase') if path.exists() else None
        if current=='armed' or (str(e) in TRANSIENT and current in (None,'awake','cancelled')):
            save(path,dict(state,phase='cancelled',item=qid,stamp=None,reason=str(e)))
        raise

def tick():
    items=rig('queue','list','-A','--all','--tag',TAG,'--limit','200')
    latest={}
    for item in sorted(items,key=lambda x:x['tsCreated']):
        try:
            team,lead,seat=route(item)
        except ValueError:
            continue
        latest[seat]=item
    for seat,item in latest.items():
        try:
            manage(item)
        except Exception as e:
            path=ROOT/(seat+'.json')
            record=json.loads(path.read_text()) if path.exists() else {}
            if record.get('phase') in ('launching','stopping'):
                save(path,dict(record,phase='error',error=str(e)[:220]))
            if str(e) not in TRANSIENT:
                print(dt.datetime.now().isoformat(),seat,type(e).__name__,str(e)[:220],flush=True)

def inspect_state():
    """Summarize persisted state without acquiring a lock or querying the daemon."""
    phases = {}
    invalid = 0
    for path in ROOT.glob('*.json'):
        if not SEAT_ADDRESS.fullmatch(path.stem) or path.is_symlink() or not path.is_file():
            continue
        try:
            phase = json.loads(path.read_text(encoding='utf-8'))['phase']
            if not isinstance(phase, str) or phase not in PHASES:
                invalid += 1
                continue
        except (OSError, ValueError, KeyError, TypeError):
            invalid += 1
            continue
        phases[phase] = phases.get(phase, 0) + 1
    return {
        'state_root': str(ROOT),
        'state_root_exists': ROOT.is_dir(),
        'lock_exists': (ROOT / 'manager.lock').is_file(),
        'phase_counts': phases,
        'invalid_records': invalid,
    }


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if args == ['inspect']:
        print(json.dumps(inspect_state(), sort_keys=True))
        return 0

    if args and (len(args) != 2 or args[0] != 'recover'):
        return f'usage: {Path(sys.argv[0]).name} [inspect | recover dev-seat@team]'
    if sys.platform != 'darwin':
        return 'the on-demand coordinator requires macOS'

    os.umask(0o077)
    try:
        with (ROOT / 'manager.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 'coordinator busy, retry shortly' if args else 0
            hosts = rig('host', 'ls')
            check(isinstance(hosts, list) and not any(h.get('selected') and h.get('id') != 'local'
                                                     for h in hosts), 'remote host selected')
            if args:
                recover(args[1])
            else:
                tick()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        return str(error)
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Local version inventory, isolated qualification and guarded Codex selection."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
from datetime import datetime
import subprocess
import time

import agy_versions
import fleet_codex
import localrig
import team_profiles
import versions

TEAMS = Path.home()/'.local/state/openrig-dashboard/teams'


def directory():
    return versions.ROOT/'compatibility'


def managed():
    owner = TEAMS/'rigs/team-master/owner.json'
    return (directory()/'enabled').exists() or (owner.exists() and
            json.loads(owner.read_text()).get('unattended') is True)


def fingerprint(version):
    binary = versions.ROOT/'releases'/versions.version(version)/'bin/codex'
    stat = binary.stat()
    digest = fleet_codex.binary_hash(binary,stat.st_ino,stat.st_mtime_ns,stat.st_size)
    return dict(runtime='codex', runtime_version=version, binary=digest, target=versions.TARGET,
                rig=localrig.run(localrig.RIG,'--version',timeout=8).strip(),
                policy=team_profiles.POLICY_VERSION, suite=1,
                launcher=hashlib.sha256(versions.launcher_for(version).encode()).hexdigest())


def record(identity, status, **details):
    root = directory()
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    payload = dict(identity=identity,status=status,time=time.time_ns(),**details)
    data = json.dumps(payload,sort_keys=True)+'\n'
    versions.atomic_write(root/(str(payload['time'])+'.json'),data,0o600)
    versions.atomic_write(root/(identity['runtime_version']+'.json'),data,0o600)
    return payload


def quality_blocked(version, since):
    path = TEAMS/'master/team-profiles.sqlite3'
    if not path.is_file():
        return False
    db = sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=3)
    regressions = set()
    try:
        for task,completed,raw in db.execute("SELECT task_id,completed,evidence FROM results WHERE role='team'"):
            if datetime.fromisoformat(completed).timestamp() < since/1e9:
                continue
            result = json.loads(raw)
            profiles = result.get('observed') or {}
            if set(profiles)!=set(team_profiles.ROLES) or any(
                    p['runtime']!='codex' or p.get('runtime_version')!=version for p in profiles.values()):
                continue
            if result.get('serious_defect') or result.get('rollback'):
                return True
            if result.get('regression'):
                regressions.add(task)
        return len(regressions)>=2
    finally:
        db.close()


def lookup(identity):
    path = directory()/(versions.version(identity['runtime_version'])+'.json')
    if not path.is_file():
        return 'UNTESTED'
    row = json.loads(path.read_text())
    if row['identity']!=identity:
        return 'CHANGED'
    if row['status']=='VERIFIED' and quality_blocked(identity['runtime_version'],row['time']):
        return 'QUARANTINED'
    return row['status']


def require_verified(version):
    if lookup(fingerprint(version))!='VERIFIED':
        raise ValueError('Codex '+version+' 무인 호환성 재검증 필요')


def launch_version(expected=None):
    active = fleet_codex.require_pin()
    if expected and expected!=active:
        raise ValueError('팀의 Codex 버전 변경 감지 · '+expected)
    require_verified(active)
    if fleet_codex.BIN.read_text()!=versions.launcher_for(active):
        raise ValueError('전용 실행기 변경 감지')
    return active


def guard_switch(target):
    if not managed():
        return
    require_verified(target)
    localrig.local_only()
    for row in localrig.rig('ps','--nodes','-A','--full'):
        name = row['rigName']
        if fleet_codex.dynamic(name) and row['sessionStatus']=='running':
            raise ValueError('동적 팀 종료 후 버전 변경 · '+name)


def qualify(version, retry=False):
    import runtime_trial
    with versions.lock(directory()/'locks'/versions.version(version)):
        identity = fingerprint(version)
        status = lookup(identity)
        if not retry and status in ('VERIFIED','FAILED','TESTING','QUARANTINED'):
            return status
        record(identity,'TESTING')
        try:
            proof = runtime_trial.trial(version)
            if (fingerprint(version)!=identity or proof.get('quality')!='PASS'
                    or proof.get('queues')!=7 or proof.get('restored')!=4
                    or proof.get('approvals')!=0 or not proof.get('snapshot')
                    or set(proof.get('profiles',{}))!={'master',*team_profiles.ROLES}):
                raise ValueError('실증 근거 불일치')
        except Exception as error:
            stage = str(error) if isinstance(error,runtime_trial.TrialFailure) else None
            record(identity,'FAILED',error=type(error).__name__,stage=stage)
            raise
        record(identity,'VERIFIED',proof=proof)
        return 'VERIFIED'


def observed_team(name, requested):
    rows = localrig.rig('ps','--nodes','--rig',name,'--full')
    observed = {}
    for row in rows:
        role = row['logicalId'].split('.')[-1]
        if requested[role]['runtime']=='agy-managed':
            import team_agy
            profile = requested[role]
            team_agy.verify(row,profile)
            observed[role] = {k:profile[k] for k in ('runtime','runtime_version','model','effort')}
            continue
        version = fleet_codex.actual(row)
        if version in ('미확인','확인 필요','중지'):
            return None
        token = row['resumeToken']
        if not token or not all(c.isalnum() or c=='-' for c in token):
            return None
        home = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
        logs = list((home/'sessions').rglob('*'+token+'.jsonl'))
        if len(logs)!=1:
            return None
        contexts = set()
        with logs[0].open() as stream:
            for line in stream:
                event = json.loads(line)
                if event['type']=='turn_context':
                    data = event['payload']
                    contexts.add((data['model'],data['effort'],data.get('model_version')))
        if len(contexts)!=1:
            return None
        model,effort,model_version = contexts.pop()
        observed[role] = dict(runtime='codex',runtime_version=versions.version(version),
                              model=model,model_version=model_version,effort=effort)
        expected = requested[role]
        if any(expected.get(k) and expected[k]!=value for k,value in observed[role].items()):
            raise ValueError('요청 프로필과 실제 실행 불일치 · '+role)
    return observed if set(observed)==set(requested) else None


def inventory():
    result = {}
    for name in ('codex','agy','claude'):
        path = shutil.which(name)
        try:
            result[name] = agy_versions.probe(path) if path else 'PATH 미발견'
        except (OSError,subprocess.SubprocessError):
            result[name] = '버전 확인 실패'
    return result


def monitor_inventory():
    root = directory()/'inventory'
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    path = root/'current.json'
    data = inventory()
    with versions.lock(root):
        old = json.loads(path.read_text()) if path.exists() else {}
        if data!=old:
            stamp = str(time.time_ns())
            versions.atomic_write(root/(stamp+'.json'),json.dumps(dict(before=old,after=data)),0o600)
            versions.atomic_write(path,json.dumps(data),0o600)
    return data


def cached_candidate():
    if not versions.TARGET or versions.TARGET==versions.LINUX:
        return None
    suffix = '-'+versions.TARGET
    candidates = []
    for path in versions.CACHE.glob('*'+suffix):
        try:
            version = versions.version(path.name[:-len(suffix)])
        except ValueError:
            continue
        if not path.is_symlink() and (path/'codex-package.json').is_file():
            candidates.append(version)
    return max(candidates,key=lambda v:tuple(map(int,v.split('.'))),default=None)


def lines(data=None):
    data = data or inventory()
    state = versions.status(versions.ROOT)
    labels = {'codex':'Codex CLI','agy':'AGY','claude':'Claude Code'}
    rows = [f'{labels[name]}  {value}'+(' · 접수·보조 검토 · 인증 별도' if name!='codex' else '')
            for name,value in data.items()]
    cached = cached_candidate()
    if cached and cached not in state['staged']:
        rows.append('로컬 캐시  Codex '+cached+'  UNTESTED')
    for version in state['staged']:
        status = lookup(fingerprint(version))
        if status=='FAILED':
            failed = json.loads((directory()/(version+'.json')).read_text())
            status += ' · '+(failed.get('stage') or failed.get('error') or '확인 필요')
        rows.append(('사용 중' if version==state['active'] else '보관')+'  Codex '+version+'  '+status)
    rows.append('검증 기록  ~/.local/share/openrig-codex/compatibility/')
    rows.append('격리 실증  python3 runtime_compat.py test --version X.Y.Z')
    return rows


def cycle(requested=None, promote=False, retry=False):
    import management
    localrig.local_only()
    current, installed, previous, pinned = management.info()
    target = requested or (installed if management.newer(current,installed) else current)
    if not target:
        raise ValueError('Codex 후보 없음')
    versions.version(target)
    if target not in versions.status(versions.ROOT)['staged']:
        versions.stage(versions.ROOT,target,launcher=False)
    if promote and (not pinned or not current):
        raise ValueError('전용 데몬 확인 필요')
    if promote and current!=target and lookup(fingerprint(current)) in ('UNTESTED','CHANGED'):
        qualify(current)
    reverted = False
    try:
        status = qualify(target,retry)
    finally:
        if promote and lookup(fingerprint(current)) in ('FAILED','QUARANTINED'):
            if not previous:
                raise ValueError('활성 버전 보류 · 복원 가능한 이전 버전 없음')
            require_verified(previous)
            (directory()/'enabled').touch(mode=0o600)
            versions.switch(versions.ROOT,previous,expected=current)
            launch_version(previous)
            reverted = True
    if reverted:
        return previous,'ROLLED_BACK'
    if promote and status=='VERIFIED' and management.newer(current,target):
        launch_version(current)
        (directory()/'enabled').touch(mode=0o600)
        versions.switch(versions.ROOT,target,expected=current)
        try:
            launch_version(target)
        except Exception:
            with versions.lock(directory()/'locks'/target):
                record(fingerprint(target),'FAILED',error='activation probe failed')
            versions.switch(versions.ROOT,current,expected=target)
            raise
    return target,status


def watch_once(promote):
    import management
    print(*lines(monitor_inventory()),sep='\n',flush=True)
    target,status = cycle(promote=promote)
    print(target,status,flush=True)
    cached = cached_candidate()
    # Cache-only packages can be tested, but must not supersede the installed CLI.
    if cached and management.newer(target,cached):
        print(*cycle(cached),flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['status','test','watch'])
    parser.add_argument('--version',type=versions.version)
    parser.add_argument('--promote',action='store_true')
    args = parser.parse_args()
    if args.version and args.action!='test':
        parser.error('--version requires test')
    if args.action=='status':
        print(*lines(),sep='\n')
        return
    if os.getenv('OPENRIG_SESSION_NAME'):
        raise ValueError('사용자 터미널에서 실행하세요')
    if args.action=='test':
        print(*cycle(args.version,args.promote,True))
        return
    while True:
        try:
            watch_once(args.promote)
        except Exception as error:
            print(type(error).__name__,str(error)[:160],flush=True)
        time.sleep(3600)


if __name__=='__main__':
    main()

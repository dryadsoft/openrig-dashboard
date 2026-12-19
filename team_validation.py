"""Host-only preparation for an owned, idle verification worktree."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import localrig
import team_checks
import team_workspace
from team_rig import require


def audit_links(stage, folders, workspaces):
    """Only relative package links and links to declared candidate workspaces."""
    roots = [stage/p for p in folders]
    raw = subprocess.check_output(['/usr/bin/find',*map(str,roots),'(', '-type','l','-o',
                                   '!', '-type','f','!', '-type','d',')','-print0'],timeout=180)
    count = 0
    for name in raw.split(b'\0')[:-1]:
        path = Path(os.fsdecode(name))
        require(path.is_symlink() and not os.path.isabs(os.readlink(path)),'의존성 특수 파일 또는 절대 링크')
        target = path.resolve()
        if any(target.is_relative_to(root) for root in roots):
            continue
        require(target in {stage/p for p in workspaces},'워크스페이스 외부 의존성 링크')
        count += 1
    return count


def prepare(root, expected):
    """Stage independent copies before exposing any dependency directory."""
    require(root.name=='worktree' and root==team_workspace.verify_owner(
        root.parent.parent,root.parent.name),'격리 작업 경로 확인 필요')
    require(team_workspace.digest(root)==expected,'검증 후보 변경')
    deps = team_checks.dependencies(root)
    require(deps.parent!=root and deps.is_dir() and deps.resolve()==deps,'공유 의존성 원본 확인 필요')
    source = deps.parent
    workspaces = {Path(p).parent for p in team_checks.manifests(root)
                  if p.endswith('/package.json')}
    folders = []
    for base in [Path('.'),*sorted(workspaces)]:
        rel = base/'node_modules'
        origin = source/rel
        require(origin.resolve()==origin and (root/base).resolve()==root/base,'의존성 원본 링크 차단')
        if not origin.exists():
            continue
        require(origin.is_dir() and not os.path.lexists(root/rel)
                and team_workspace._git(root/base,'check-ignore','node_modules/.rig-probe').strip()
                and not team_workspace._git(root/base,'ls-files','--','node_modules'),
                '기존 또는 추적 중인 의존성 폴더 보호')
        folders.append(rel)
    require(Path('node_modules') in folders,'루트 의존성 누락')
    with tempfile.TemporaryDirectory(prefix='qa-stage-',dir=root.parent) as tmp:
        stage = Path(tmp)
        for rel in folders:
            dest = stage/rel
            dest.parent.mkdir(parents=True,exist_ok=True)
            flags = ['-cRP'] if sys.platform=='darwin' else ['-RP','--reflink=auto']
            subprocess.run(['/bin/cp',*flags,str(source/rel),str(dest)],check=True,timeout=600)
        links = audit_links(stage,folders,workspaces)
        require(team_checks.dependencies(root)==deps and team_workspace.digest(root)==expected,
                '준비 중 후보 또는 의존성 변경')
        moved = []
        try:
            for rel in reversed(folders):
                require(not os.path.lexists(root/rel) and (root/rel).parent.resolve()==(root/rel).parent,
                        '의존성 경로 변경')
                (stage/rel).rename(root/rel)
                moved.append(rel)
            require(audit_links(root,folders,workspaces)==links and team_workspace.digest(root)==expected,
                    '검증 환경 또는 코드 변경')
        except BaseException:
            for rel in reversed(moved):
                (root/rel).rename(stage/rel)
            raise
    return dict(digest=expected,folders=len(folders),workspace_links=links)


def ios_target(udid):
    require(re.fullmatch(r'[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}',udid),
            '시뮬레이터 UDID 확인 필요')
    cmd = ['/usr/bin/xcrun','simctl']
    def devices():
        data = json.loads(subprocess.check_output([*cmd,'list','devices','available','-j'],timeout=20))
        return [d for k,items in data['devices'].items() if '.iOS-' in k
                for d in items if d['udid']==udid and d['isAvailable']]
    require(len(devices())==1,'iOS 시뮬레이터 확인 필요')
    subprocess.run([*cmd,'bootstatus',udid,'-b'],check=True,timeout=180,stdout=subprocess.DEVNULL)
    require(devices()[0]['state']=='Booted','iOS 부팅 확인 필요')
    return udid


def android_target(avd, port):
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',avd) and 5554<=port<=5682 and port%2==0,
            'Android 에뮬레이터 이름과 포트 확인 필요')
    sdk = Path(os.environ.get('ANDROID_HOME') or Path.home()/'Library/Android/sdk')
    emulator = str(sdk/'emulator/emulator')
    adb = str(sdk/'platform-tools/adb')
    require(sdk.is_absolute() and avd in subprocess.check_output(
        [emulator,'-list-avds'],text=True,timeout=20).splitlines(),'Android 가상 기기 확인 필요')
    serial = 'emulator-'+str(port)
    def query(*args):
        return subprocess.run([adb,'-s',serial,*args],capture_output=True,text=True,timeout=10).stdout.strip()
    def matches():
        return query('emu','avd','name').splitlines()[:1]==[avd]
    proc = None
    if serial in subprocess.check_output([adb,'devices'],text=True,timeout=20).split():
        require(matches(),'다른 Android 가상 기기가 사용 중인 포트')
    else:
        proc = subprocess.Popen([emulator,'-avd',avd,'-port',str(port),'-read-only','-no-snapshot',
                                 '-no-window','-no-audio'],start_new_session=True,stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    deadline = time.monotonic()+180
    while time.monotonic()<deadline:
        if query('shell','getprop','sys.boot_completed')=='1' and matches():
            return serial
        require(proc is None or proc.poll() is None,'Android 에뮬레이터 종료')
        time.sleep(2)
    raise ValueError('Android 부팅 제한 시간 초과')


def run_check(root, command):
    """Explicit host checks only. No shell strings from a queue or a failed Run."""
    import hashlib
    import shlex
    import signal
    require(re.fullmatch(r'node --test [a-zA-Z0-9_./-]+[.]test[.]js|'
                         r'yarn --cwd (?:apps|packages)/[a-zA-Z0-9_-]+ test --runInBand --watchman=false|'
                         r'yarn typecheck:[a-zA-Z0-9_-]+|'
                         r'yarn quality:app --app [a-zA-Z0-9_-]+ --stage (?:test|lint|typecheck)',command)
            and '..' not in command and ' /' not in command,'지원하지 않는 호스트 검사')
    node = Path(shutil.which('node') or 'node').resolve(strict=True)
    yarn = Path(shutil.which('yarn') or 'yarn').resolve(strict=True)
    args = [str(node),*command.split()[1:]]
    if command.startswith('yarn quality:app '):
        require(json.loads((root/'package.json').read_text())['scripts']['quality:app']
                =='node scripts/quality-app.js','품질 검사 진입점 변경')
        args[1]='scripts/quality-app.js'
    elif command.startswith('yarn '):
        args[1:1] = [str(yarn),'--no-default-rc','--offline']
    with tempfile.TemporaryDirectory(prefix='rig-verify-') as tmp, tempfile.TemporaryFile() as log:
        output = Path(tmp).resolve()
        shim = output/'yarn'
        shim.write_text('#!/bin/sh\nexec '+shlex.quote(str(yarn))+' --no-default-rc --offline "$@"\n')
        shim.chmod(0o700)
        env = dict(HOME=str(output),TMPDIR=str(output),CI='true',YARN_OFFLINE='true',
                   PATH=f'{output}:{node.parent}:/usr/bin:/bin',LANG='en_US.UTF-8')
        proc = subprocess.Popen(team_checks.sandbox(output,args,root),cwd=root,env=env,
                                stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                start_new_session=True)
        try:
            code = proc.wait(timeout=240)
        finally:
            try:
                os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
        log.seek(0)
        data = log.read(8388609)
        require(len(data)<=8388608,'검증 로그 한도 초과')
        counts = re.findall(rb'(?:# pass |Tests:\s+)([1-9][0-9]*)(?: passed|\s)',data)
        result = dict(command=command,exit=code,sha256=hashlib.sha256(data).hexdigest())
        if code:
            result['cause'] = ('environment' if re.search(
                rb'command not found|spawn [^\n]+ ENOENT|EPERM: operation not permitted|EACCES: permission denied',
                data) else 'failed')
        if counts:
            result['tests'] = int(counts[-1])
        if ' test ' in command or '--test ' in command:
            require(code or (counts and not re.search(rb'# skipped [1-9]|[1-9]\d* skipped',data)),
                    '테스트 건수 또는 생략 확인 필요')
        return result


def failed_commands(root,run):
    require(re.fullmatch(r'RUN-[0-9]{8}-[A-Z0-9]{8}',run),'Run ID 확인 필요')
    path = root/'.production-loop/runs'/run/'verification.json'
    require(path.resolve()==path and path.is_file() and path.stat().st_size<=8388608,'검증 기록 경로 오류')
    record = json.loads(path.read_text())
    require(record['run_id']==run and record['checks_status']=='failed','실패한 검사 기록 확인 필요')
    failed = [item['command'] for item in record['results'] if item['status']=='failed']
    require(0<len(failed)<=32 and len(set(failed))==len(failed),'중복 또는 미지원 검사 범위')
    return failed


def validate_recovery(task,root,proof):
    evidence = task['evidence']
    failures = [name for name,row in evidence.items() if row['status']=='FAIL']
    require(task['frozen']==proof['digest'] and proof['run'] in task['feedback']
            and len(failures)==1 and failures[0].startswith('Production Loop ')
            and all(evidence[r].get('cause')=='environment' and evidence[r]['status']=='BLOCKED'
                    for r in ('review','qa')),'환경 차단 외 실패 또는 근거 불일치')
    required = failed_commands(root,proof['run'])
    for row in proof['checks']:
        if row['exit']:
            label = '검증 환경 차단' if row.get('cause')=='environment' else '검사 실패'
            raise localrig.Notice(label+' · '+row['command'][:88])
    require([row['command'] for row in proof['checks']]==required and
            all(row['exit']==0 and re.fullmatch('[0-9a-f]{64}',row['sha256']) for row in proof['checks']),
            '호스트 재검사 미완료')
    require(team_checks.node_preflight(root).get('state')=='local','격리 의존성 미확인')


def formal_block(t):
    # Keep ordinary test failures on the implementation path, including mixed failures.
    retry = t.get('qa_retry') or {}
    evidence = t.get('evidence',{})
    if (not retry or t.get('verification_round') or t.get('route')!='team'
            or not t.get('unattended') or t.get('profiles',{}).get('build',{}).get('runtime')!='codex'
            or not any(k.startswith('Production Loop ') for k in evidence)
            or any(evidence.get(k,{}).get('cause')!='environment' or
                   evidence[k]['status']!='BLOCKED' for k in ('qa','review'))):
        return False
    failures = [k for k,v in evidence.items() if v['status']=='FAIL']
    if not failures:
        return True
    proof = retry.get('host_recheck') or {}
    return (len(failures)==1 and failures[0].startswith('Production Loop ')
            and proof.get('digest')==t['frozen'] and bool(proof.get('run'))
            and proof['run'] in evidence[failures[0]]['proof'])


def recovery_run(t):
    if (t.get('state')!='interrupted' or t.get('phase')!='verdict' or t.get('attempt')!=3
            or t.get('route')!='team' or not t.get('unattended') or t.get('qa_retry')
            or t.get('error')!='3회 반려 · 자동 재시도 중단'):
        return None
    evidence = t.get('evidence',{})
    failures = [k for k,v in evidence.items() if v['status']=='FAIL']
    runs = set(re.findall(r'RUN-[0-9]{8}-[A-Z0-9]{8}',t.get('feedback') or ''))
    if (len(runs)==1 and len(failures)==1 and failures[0].startswith('Production Loop ')
            and all(evidence.get(k,{}).get('cause')=='environment' and evidence[k]['status']=='BLOCKED'
                    for k in ('review','qa'))):
        return runs.pop()


def start_worker(store,t):
    """One host worker per explicit chat request. A service restart never replays it."""
    run = recovery_run(t)
    require(run and t.get('validation')=='requested','검증 환경 준비 요청 확인 필요')
    active = store.save(t,'environment_start',validation='running',error=t['error'])
    try:
        subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),t['id'],
                          '--run',run,'--resume','--worker',str(active['version'])],
                         start_new_session=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except OSError:
        store.save(active,'environment_hold',validation='failed',error=t['error'])


def default_ios():
    devices = json.loads(subprocess.check_output(
        ['/usr/bin/xcrun','simctl','list','devices','available','-j'],timeout=20))['devices']
    choices = [(tuple(map(int,key.split('iOS-')[1].split('-'))),d['udid'])
               for key,items in devices.items() if re.search(r'[.]iOS-27-[0-9]+$',key)
               for d in items if d['name']=='iPhone 18 Pro' and d['isAvailable']]
    require(choices and sum(v==max(choices)[0] for v,_ in choices)==1,'iPhone 18 Pro 대상 확인 필요')
    return max(choices)[1]


def debug_build(root,project,app,platform,target):
    """Explicit local operator only. Never use commands, targets or paths supplied by a seat."""
    require(re.fullmatch('[a-z][a-z0-9]{0,63}',app) and platform in ('android','ios'),
            '테스트 앱 또는 플랫폼 확인 필요')
    if platform=='ios':
        require(re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',target),
                '시뮬레이터 UDID 확인 필요')
    else:
        require(re.fullmatch('emulator-[0-9]+',target),'Android 가상 기기 확인 필요')
    script = Path('scripts/production-loop/openrig-qa.js')
    tool = project/script
    app_dir = root/'apps'/app
    require(root!=project and app_dir.resolve()==app_dir and (app_dir/'.git').exists()
            and tool.resolve()==tool and (root/script).resolve()==root/script
            and tool.read_bytes()==(root/script).read_bytes()
            and tool.read_bytes()==subprocess.check_output(['git','show','HEAD:'+str(script)],cwd=project),
            '격리 앱 또는 프로젝트 검증 도구 변경')
    args = ['node',str(tool),'--root',str(root),'--app',app,'--platform',platform,
            '--env','test','--target',target]
    def run(build=False):
        proc = subprocess.run(args+(['--build'] if build else []),cwd=project,
                              capture_output=True,text=True,timeout=2700)
        require(not proc.returncode,app+' '+platform+' · '+proc.stderr.strip()[:180])
        row = json.loads(proc.stdout)
        require((row['app'],row['platform'],row['target'])==(app,platform,target)
                and row.get('device_verified') is False,'빌드 응답 불일치')
        return row
    first = run()
    if first['action']=='build-required':
        require(run(True)['action'] in ('built','reuse'),'Debug 빌드 실패')
    else:
        require(first['action']=='reuse','알 수 없는 Debug 상태')
    final = run()
    artifact = Path(final['artifact'])
    base = root/'.dev-runtime'/'openrig-qa'/app/platform if platform=='ios' else app_dir/'android/app/build'
    require(final['action']=='reuse' and artifact.resolve(strict=True)==artifact
            and artifact.is_relative_to(base) and final['port']==first['port'],'Debug 산출물 재검증 실패')
    return final


def device_batch(store,t,apps,targets):
    root = store.cwd(t)
    require(targets and len(apps)==len(set(apps)) and 1<=len(apps)<=8,'대상 앱과 가상 기기 확인 필요')
    results = []
    for app in apps:
        for platform,target in targets.items():
            require(store.get(t['id'])['version']==t['version'],'기기 검사 요청 변경')
            row = debug_build(root,Path(t['project']),app,platform,target)
            results.append(row)
            print(json.dumps(row),flush=True)
    require(team_workspace.digest(root)==t['frozen'],'Debug 빌드 도중 코드 변경')
    with tempfile.NamedTemporaryFile('w',dir=root.parent,prefix='debug-',suffix='.json',delete=False) as log:
        json.dump(dict(digest=t['frozen'],builds=results,device_verified=False),log)
    return results


def main():
    import argparse
    import team_manager as tm
    parser = argparse.ArgumentParser()
    parser.add_argument('task')
    parser.add_argument('--run',required=True)
    parser.add_argument('--ios')
    parser.add_argument('--android')
    parser.add_argument('--port',type=int,default=5586)
    parser.add_argument('--resume',action='store_true')
    parser.add_argument('--device-app',action='append',default=[])
    parser.add_argument('--formal',action='store_true')
    parser.add_argument('--worker',type=int,help=argparse.SUPPRESS)
    args = parser.parse_args()
    require(not os.getenv('OPENRIG_SESSION_NAME'),'로컬 호스트에서만 실행 가능')
    store = tm.Ledger()
    t = store.get(args.task)
    require(t['project'] in tm.projects.load()[1] and t.get('route')=='team' and t.get('unattended')
            and t['state']=='interrupted' and t.get('phase')=='verdict'
            and (args.run in t['feedback'] or args.run==((t.get('qa_retry') or {}).get('host_recheck') or {}).get('run')),
            '등록한 프로젝트의 보류된 작업만 준비 가능')
    if args.worker:
        require(t.get('validation')=='running' and t['version']==args.worker,'준비 요청이 변경되었습니다')
    try:
        verify(store,t,args)
    except Exception as exc:
        if args.worker and store.get(t['id'])['version']==args.worker:
            reason = str(exc) if isinstance(exc,localrig.Notice) else type(exc).__name__
            store.save(t,'environment_hold',validation='failed',validation_reason=reason[:120],error=t['error'])
        raise


def verify(store,t,args):
    import team_manager as tm
    root = store.cwd(t)
    with (root.parent/'validation.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if getattr(args,'device_app',None) or getattr(args,'formal',False):
            require(not args.worker and not args.resume and not t.get('validation')
                    and re.fullmatch(r'RUN-[0-9]{8}-[A-Z0-9]{8}',args.run)
                    and team_workspace.digest(root)==t['frozen'],'호스트 검증 대상 확인 필요')
            if args.device_app:
                targets = {}
                if args.ios:
                    targets['ios'] = ios_target(args.ios)
                if args.android:
                    targets['android'] = android_target(args.android,args.port)
                device_batch(store,t,args.device_app,targets)
            if args.formal:
                tm.Manager(store).resume_formal(t)
                print('정식 검증 배정 대기 · 접수 여부는 $pj progress 확인')
            return
        require(recovery_run(t)==args.run,'환경 복구 조건 불일치')
        commands = failed_commands(root,args.run)
        require(store.get(t['id'])['version']==t['version'],'검증 요청 변경')
        if args.worker:
            gates = ' '.join(t['checks']).lower()
            if 'ios' in gates:
                args.ios = default_ios()
            if 'android' in gates:
                args.android = 'Pixel_8a'
        if not (root/'node_modules').exists():
            print(json.dumps(prepare(root,t['frozen'])),flush=True)
        require(team_workspace.digest(root)==t['frozen'],'검증 전 코드 변경')
        proof = dict(run=args.run,digest=t['frozen'],checks=[],booted={})
        if args.ios:
            proof['booted']['ios'] = ios_target(args.ios)
        if args.android:
            proof['booted']['android'] = android_target(args.android,args.port)
        for command in commands:
            require(store.get(t['id'])['version']==t['version'],'검증 요청 변경')
            result = run_check(root,command)
            proof['checks'].append(result)
            print(json.dumps(result),flush=True)
        require(team_workspace.digest(root)==t['frozen'],'검증 이후 코드 변경')
        with tempfile.NamedTemporaryFile('w',dir=root.parent,prefix='host-qa-',suffix='.json',delete=False) as log:
            json.dump(proof,log)
        validate_recovery(t,root,proof)
        if args.resume:
            require(store.get(t['id'])['version']==t['version'],'작업 변경 · 복구 중단')
            tm.Manager(store).resume_verified_environment(t,proof)
            print('기존 후보 독립 리뷰와 QA 재검증 접수')


if __name__=='__main__':
    main()

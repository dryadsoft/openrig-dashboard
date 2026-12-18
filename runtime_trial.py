"""Exercise one official staged release in a disposable local OpenRig instance."""
import contextlib
import errno
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import versions


class TrialFailure(RuntimeError):
    """Only record stage labels. Never persist model responses or native log text."""


def run_exercise(home,version,env):
    try:
        subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),version],
                       env=env,cwd=home,stdin=subprocess.DEVNULL,timeout=1200,check=True)
    except subprocess.SubprocessError as exc:
        stage = home/'stage'
        name = stage.read_text().strip() if stage.is_file() else 'bootstrap'
        if not name.isascii() or not name.isidentifier() or len(name)>32:
            name = 'unknown'
        raise TrialFailure(name) from exc
    return json.loads((home/'result.json').read_text())


def trial_parent():
    if sys.platform.startswith('linux'):
        # The child changes HOME. Use the same account root on both sides.
        import pwd
        return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve() / '.cache'
    return Path('/tmp').resolve()


@contextlib.contextmanager
def temporary_home():
    parent = trial_parent()
    if sys.platform.startswith('linux'):
        parent.mkdir(mode=0o700, exist_ok=True)
        if parent.is_symlink() or parent.stat().st_uid != os.getuid():
            raise ValueError('격리 시험 폴더 소유권 확인 필요')
    home = Path(tempfile.mkdtemp(prefix='rigtest-',dir=parent)).resolve()
    try:
        # Skip zsh-newuser-install, which consumes the first tmux command.
        (home/'.zshrc').touch(mode=0o600)
        yield home
    finally:
        # tmux kill-server returns before the last login shell flushes history.
        for attempt in range(6):
            time.sleep(0.5)
            try:
                shutil.rmtree(home)
                break
            except OSError as error:
                if error.errno!=errno.ENOTEMPTY or attempt==5:
                    raise


def trial(version):
    versions.version(version)
    versions.verify_staged(versions.ROOT, version)
    import team_policy
    team_policy.preflight(str(versions.ROOT/'releases'/version/'bin/codex'))
    source = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
    with temporary_home() as home:
        root = home/'.local/share/openrig-codex'
        (root/'bin').mkdir(parents=True)
        shutil.copytree(versions.ROOT/'releases'/version, root/'releases'/version, symlinks=True)
        if versions.TARGET == versions.LINUX:
            (root/'receipts').mkdir()
            shutil.copy(versions.ROOT/'receipts'/(version+'.json'), root/'receipts')
        versions.atomic_write(root/'bin/codex', versions.launcher_for(version), 0o755)
        versions.switch(root, version)
        config = home/'.codex'
        (config/'rules').mkdir(parents=True)
        commands = [['rig','whoami','--json'], ['rig','ps','--nodes']]
        commands += [['rig','queue',op] for op in ('list','show','claim','update','create')]
        allowed = {'prefix_rule(pattern='+json.dumps(c)+', decision="allow")' for c in commands}
        lines = {line.strip() for p in (source/'rules').glob('*.rules') for line in p.read_text().splitlines()}
        (config/'rules/trial.rules').write_text('\n'.join(sorted(allowed & lines))+'\n')
        auth = config/'auth.json'
        versions.atomic_write(auth, (source/'auth.json').read_text(), 0o600)
        env = {k:os.environ[k] for k in ('USER','LOGNAME','SHELL','LANG','TERM') if k in os.environ}
        env.update(HOME=str(home), CODEX_HOME=str(config), TMUX_TMPDIR=str(home),
                   PATH=str(root/'bin')+os.pathsep+os.environ['PATH'], OPENRIG_NO_KERNEL='1',
                   DISABLE_AUTO_UPDATE='true', TERM='xterm-256color')
        def run(*args, **kw):
            return subprocess.run(args, env=env, cwd=home, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, timeout=60, **kw)
        try:
            with socket.socket() as port:
                port.bind(('127.0.0.1',0))
                number = str(port.getsockname()[1])
            run('rig','daemon','start','--host','127.0.0.1','--port',number,'--db',str(home/'.openrig/qa.db'),'--no-kernel', check=True)
            return run_exercise(home,version,env)
        finally:
            auth.unlink(missing_ok=True)
            try:
                if (home/'.openrig/daemon.json').is_file():
                    run('rig','daemon','stop',check=True)
            finally:
                run('tmux','-S',str(home/f'tmux-{os.getuid()}/default'),'kill-server',
                    stderr=subprocess.DEVNULL)


def audit(rows, profiles, version):
    import fleet_codex
    import team_policy
    tokens = {}
    for row in rows:
        role = row['logicalId'].split('.')[-1]
        team_policy.verify_launch(row, role)
        if fleet_codex.actual(row) != version:
            raise ValueError('실행 버전 불일치 · '+role)
        token = row['resumeToken']
        if not token or role in tokens or token in tokens.values():
            raise ValueError('대화 ID 확인 필요')
        tokens[role] = token
        log, = (Path.home()/'.codex/sessions').rglob('*'+token+'.jsonl')
        contexts = []
        for line in log.read_text().splitlines():
            event = json.loads(line)
            data = event['payload']
            if event['type']=='turn_context':
                contexts.append(data)
            if 'approv' in data.get('type','') or 'require_escalated' in str(data.get('arguments','')):
                raise ValueError('권한 요청 발생')
        expected = profiles[role]
        if not contexts or any(c['approval_policy']!='never'
                or c['sandbox_policy']['type']!=team_policy.permissions(role)['sandbox']
                or c['sandbox_policy'].get('network_access') or c['model']!=expected['model']
                or c.get('effort')!=expected['effort'] for c in contexts):
            raise ValueError('모델·추론·권한 확인 실패 · '+role)
    if set(tokens)!=set(team_policy.ROLES):
        raise ValueError('좌석 누락')
    return tokens


def exercise(version):
    import team_manager as m
    home = Path.home()
    if (home.parent!=trial_parent() or not home.name.startswith('rigtest-')
            or Path.cwd()!=home or not (home/'.openrig/daemon.json').is_file()):
        raise ValueError('격리 환경 필요')
    state = json.loads((home/'.openrig/daemon.json').read_text())
    if Path(state['db']).resolve()!=home/'.openrig/qa.db' or state['host']!='127.0.0.1':
        raise ValueError('격리 데몬 확인 필요')
    m.team_policy.preflight()
    repo = home/'repo'
    repo.mkdir()
    original = 'def twice(n):\n    return n\n'
    (repo/'sample.py').write_text(original)
    def git(*args):
        return subprocess.check_output(['git','-C',str(repo),*args],stderr=subprocess.PIPE)
    git('init')
    git('add','sample.py')
    git('-c','user.name=Trial','-c','user.email=trial@example.invalid','commit','-m','Fixture')
    m.projects.save(str(repo),[str(repo)])
    store = m.Ledger()
    t = store.request(str(repo),'trial','In sample.py change only return n to return n * 2. '
                      'Include required check test. Use python3 -B to assert twice(-3)==-6 and twice(0)==0.')
    for directory in (store.home,store.root/'jobs'/t['id']/'worktree'):
        with (home/'.codex/config.toml').open('a') as out:
            out.write('\n[projects.'+json.dumps(str(directory))+']\ntrust_level = "trusted"\n')
    class TrialRig(m.Rig):
        def check_runtime(self, state):
            import fleet_codex
            if fleet_codex.require_pin()!=version:
                raise ValueError('격리 실행기 불일치')
            return version
    rig = TrialRig(store.root/'rigs',True)
    manager = m.Manager(store,rig)
    manager.bootstrap(False)
    deadline = time.monotonic()+960
    previous = None
    tokens = None
    while time.monotonic()<deadline:
        try:
            manager.tick()
        except ValueError:
            if rig.status(m.MASTER)=='ready':
                raise
        t = store.get(t['id'])
        status = (t['state'],t.get('phase'),t.get('error'))
        if status!=previous:
            (home/'stage').write_text(t['state'] if t['state']!='running' else t['phase'])
            print(*status,flush=True)
            previous = status
        if t['state']=='approved' and not tokens:
            profiles = dict(t['profiles'],master=dict(model='gpt-6.3-astra',effort='high'))
            tokens = audit(m.localrig.rig('ps','--nodes','-A','--full'),profiles,version)
        if t['state']=='archived':
            break
        time.sleep(4)
    if (t['state']!='archived' or not tokens or t['attempt']!=1 or git('status','--porcelain')
            or (store.cwd(t)/'sample.py').read_text()!=original.replace('return n','return n * 2')
            or not all(t['evidence'][k]['status']=='PASS' for k in ('review','qa','test'))):
        raise ValueError('격리 작업 품질 확인 실패')
    for phase in ('plan','job','build','review','qa','summary','verdict'):
        row = m.receipt(m.queue_id(t,phase))
        if row['state']!='done' or row['closingTransition']['actorSession']!=row['destinationSession']:
            raise ValueError('큐 완료 확인 실패')
    (home/'stage').write_text('restore')
    rig.restore(t['name'])
    (home/'stage').write_text('conversation_ids')
    if audit(m.localrig.rig('ps','--nodes','-A','--full'),profiles,version)!=tokens:
        raise ValueError('복원 대화 ID 변경')
    (home/'result.json').write_text(json.dumps(dict(profiles=profiles,snapshot=t['snapshot'],
        queues=7,restored=4,approvals=0,quality='PASS')))


if __name__=='__main__':
    exercise(versions.version(sys.argv[1]))

"""Shared isolated checks in disposable copies. No model-provided command or environment."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

import localrig
from team_batch import UNSAFE
from team_rig import require
from team_workspace import _git

RUNNERS = {'python3','node','sh','bash','npm','swiftc','javac','xcodebuild','gradle','ios-compile','android-compile'}
SCRIPTS = {'npm test':'test','npm run build':'build','build':'build','docs:verify':'docs:verify',
           'scope:audit':'scope:audit','quality:delivery':'quality:delivery','typecheck':'typecheck','lint':'lint'}
SUPPORTED = set(SCRIPTS) | {'git diff --check','json-parse','tests','test','unit','python -m unittest',
                             'unittest','node --test','pytest','jest','python-compile'}


def copy_sources(root, dest):
    names = _git(root,'ls-files','-z','--cached','--others','--exclude-standard').decode().split('\0')
    total = 0
    for name in set(names):
        if not name or UNSAFE.search(name):
            continue
        path = root/name
        require(not Path(name).is_absolute() and '..' not in Path(name).parts and path.resolve()==path,
                '검사 복사본 경로 확인 필요')
        if not path.exists():
            continue
        require(path.is_file() and path.stat().st_nlink==1,'검사 대상에 서브모듈 또는 특수 파일 포함')
        total += path.stat().st_size
        require(total<=256*1024*1024,'검사 복사본 용량 초과')
        target = dest/name
        target.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(path,target)


def command(name,cwd):
    if name in ('tests','test','unit'):
        if (cwd/'package.json').is_file():
            meta = json.loads((cwd/'package.json').read_text())
            name = 'npm test' if 'test' in meta.get('scripts',{}) else 'node --test'
        else:
            name = 'unittest'
    if name in ('unittest','python -m unittest'):
        return [sys.executable,'-I','-B','-m','unittest','discover'],'unittest'
    if name=='pytest':
        return [sys.executable,'-I','-B','-m','pytest','-q','-p','no:cacheprovider'],'pytest'
    if name=='python-compile':
        require(any(cwd.rglob('*.py')),'Python 파일 없음')
        return [sys.executable,'-I','-B','-m','compileall','-q','.'],'compile'
    node = shutil.which('node')
    require(node and os.path.isabs(node),'Node 실행 파일 확인 필요')
    if name=='node --test':
        return [node,'--test'],'node'
    if name=='jest':
        return [node,'node_modules/jest/bin/jest.js','--runInBand'],'jest'
    require(name in SCRIPTS,'지원하지 않는 검사')
    npm = shutil.which('npm')
    require(npm and os.path.isabs(npm) and SCRIPTS[name] in json.loads((cwd/'package.json').read_text())['scripts'],
            'npm 스크립트 확인 필요')
    return [node,str(Path(npm).resolve()),'--offline','--ignore-scripts','run',SCRIPTS[name]],SCRIPTS[name]


def sandbox(cwd,args,dependencies=None,*,sdk=None):
    runtime = Path(args[0]).resolve().parent.parent
    if Path(args[0]).resolve() in (Path('/bin/sh'),Path('/bin/bash')):
        runtime = Path('/usr')
    require(runtime not in (Path('/'),Path.home()),'검사 런타임 경로 확인 필요')
    if sys.platform=='darwin':
        roots = ['/System','/usr/lib','/usr/bin','/usr/share','/bin','/dev/null','/dev/urandom',
                 '/dev/random','/private/etc/paths',str(runtime),str(cwd)]
        if args[0]==sys.executable:
            roots.extend([str(Path(sys.base_prefix).resolve()),'/opt/homebrew/Cellar','/opt/homebrew/opt'])
        if sdk:
            roots.append(str(sdk))
        if dependencies:
            roots.append(str(dependencies))
        profile = ('(version 1)(deny default)(import "dyld-support.sb")(allow file-map-executable)(allow process-fork process-exec sysctl-read file-read-metadata)'
                   '(allow file-read* '+''.join('(subpath '+json.dumps(p)+')' for p in roots)+')'
                   '(allow file-write* (subpath '+json.dumps(str(cwd))+')(literal "/dev/null"))')
        return ['/usr/bin/sandbox-exec','-p',profile,*args]
    require(sys.platform.startswith('linux') and Path('/usr/bin/bwrap').is_file(),'검사 격리 도구 필요')
    result = ['/usr/bin/bwrap','--unshare-all','--die-with-parent','--new-session','--proc','/proc','--dev','/dev']
    for root in ['/usr','/bin','/lib','/lib64',str(runtime),str(dependencies) if dependencies else '',str(sdk) if sdk else '']:
        if root and Path(root).exists():
            result += ['--ro-bind',root,root]
    return result+['--bind',str(cwd),str(cwd),'--chdir',str(cwd),'--',*args]


def manifests(root):
    """Resolve common npm/Yarn workspace layouts without following external paths."""
    names = {'package.json','package-lock.json','npm-shrinkwrap.json','yarn.lock',
             'pnpm-lock.yaml','pnpm-workspace.yaml','bun.lock','bun.lockb'}
    manifest = root/'package.json'
    if not manifest.exists():
        return names
    require(manifest.resolve()==manifest and manifest.is_file(),'프로젝트 의존성 경로 확인 필요')
    config = json.loads(manifest.read_text())
    require(isinstance(config,dict),'package.json 형식 확인 필요')
    groups = config.get('workspaces',[])
    if isinstance(groups,dict):
        groups = groups.get('packages')
    require(isinstance(groups,list),'workspace 정의 확인 필요')
    for group in groups:
        require(isinstance(group,str) and re.fullmatch(r'(?:[A-Za-z0-9_@.-]+/)*(?:[A-Za-z0-9_@.-]+|[*])',group)
                and not {'.','..','node_modules','.git'}.intersection(group.split('/')),
                'workspace 패턴 확인 필요')
        base = root/Path(group).parent
        require(base.resolve()==base,'workspace 경로 확인 필요')
        for folder in root.glob(group):
            require(folder.resolve()==folder,'workspace 외부 링크 확인 필요')
            if (folder/'package.json').exists():
                names.add(str(folder.relative_to(root)/'package.json'))
    return names


def dependencies(root):
    local = root/'node_modules'
    require(not local.is_symlink(),'외부 의존성 폴더 확인 필요')
    if local.exists() or root.name!='worktree' or not (root.parent/'owner.json').is_file():
        return local
    import team_workspace
    source = Path(json.loads((root.parent/'owner.json').read_text())['project'])
    require(team_workspace.verify_owner(root.parent.parent,root.parent.name,source)==root,
            '의존성 원본 확인 필요')
    for name in manifests(root) | manifests(source):
        a,b = root/name,source/name
        if a.exists() or b.exists() or a.is_symlink() or b.is_symlink():
            require(a.resolve()==a and b.resolve()==b and a.is_file() and b.is_file()
                    and a.read_bytes()==b.read_bytes(),'의존성 정의 변경 · 재설치 확인 필요')
    return source/'node_modules'


def node_preflight(root):
    """Return data only. Never install packages or link into a persistent worktree."""
    if not (root/'package.json').is_file():
        return {}
    try:
        deps = dependencies(root)
        require(deps.resolve()==deps and os.pathsep not in str(deps)
                and str(deps).isprintable(),'의존성 경로 확인 필요')
        if not deps.is_dir():
            return dict(state='missing')
        if deps.parent==root:
            return dict(state='local')
        return dict(state='shared',read_only_dependencies=str(deps))
    except (OSError,RuntimeError,ValueError,TypeError,KeyError,localrig.Notice):
        return dict(state='unverified')


def link_dependencies(root,cwd):
    deps = dependencies(root)
    if deps and deps.is_dir():
        require(deps.resolve()==deps,'외부 의존성 폴더 확인 필요')
        (cwd/'node_modules').symlink_to(deps,target_is_directory=True)
        return deps


def execute(cwd,args,deps,name,*,sdk=None,timeout=120):
    env = {'HOME':str(cwd),'TMPDIR':str(cwd),'LANG':'en_US.UTF-8','CI':'true','NO_COLOR':'1',
           'PATH':str(Path(args[0]).parent)+':/usr/bin:/bin','npm_config_offline':'true'}
    if deps:
        require(deps.resolve()==deps and os.pathsep not in str(deps),'의존성 실행 경로 확인 필요')
        env['NODE_PATH'] = str(deps)
        env['PATH'] += os.pathsep+str(deps/'.bin')
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(sandbox(cwd,args,deps,sdk=sdk),cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                                stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ValueError(name+' 시간 초과')
        finally:
            try:
                os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
        require(log.tell()<=8*1024*1024,'검사 로그 한도 초과')
        log.seek(0)
        raw = log.read()
    require(code==0,f'{name} 실패 · exit {code} · {hashlib.sha256(raw).hexdigest()[:16]}')
    return raw


def run(root,name):
    require(name in SUPPORTED,'지원하지 않는 검사 · '+name)
    with tempfile.TemporaryDirectory(prefix='agy-check-') as tmp:
        cwd = Path(tmp).resolve()
        copy_sources(root,cwd)
        args,kind = command(name,cwd)
        deps = link_dependencies(root,cwd) if args[0]!=sys.executable else None
        raw = execute(cwd,args,deps,name)
        digest = hashlib.sha256(raw).hexdigest()[:16]
        summary = ''
        if kind in ('unittest','pytest','node','jest','test'):
            text = raw.decode(errors='replace')
            counts = re.findall(r'(?:Ran |# pass |ℹ pass )([1-9][0-9]*)\b|\b([1-9][0-9]*) passed\b',text)
            require(counts and not re.search(r'\bskipped=[1-9]|\b[1-9]\d* skipped|# skipped [1-9]',text),
                    name+' 통과 건수 또는 생략 검사 확인 필요')
            summary = ' · '+''.join(counts[-1])+' tests'
        return name+' exit 0'+summary+' · sha256 '+digest


def checks(root,names,required):
    require(set(required)<=SUPPORTED,'미지원 검사 · '+', '.join(sorted(set(required)-SUPPORTED)))
    proofs = {}
    for name in sorted(set(required)):
        if name=='git diff --check':
            _git(root,'diff','--check','HEAD','--')
            proofs[name]='git diff --check exit 0'
        elif name=='json-parse':
            files = [n for n in names if n.endswith('.json') and (root/n).is_file()]
            require(files,'검사할 JSON 없음')
            for n in files:
                json.loads((root/n).read_text())
            proofs[name]=f'json-parse {len(files)} files'
        else:
            proofs[name]=run(root,name)
    return proofs


def batch(root,ops):
    import shlex
    install = [o for o in ops if o['kind']=='npm-ci']
    require(not install or (len(install)==1 and ops[0]==install[0]),'npm-ci는 첫 명령으로 한 번만 지정하세요')
    results = []
    with tempfile.TemporaryDirectory(prefix='rig-actions-') as tmp:
        cwd = Path(tmp).resolve()
        copy_sources(root,cwd)
        deps = None
        if install:
            from project_extras import stage_cache
            stage_cache(cwd)
        elif any(o['kind']=='check' or o['args'][0] in ('npm','node') for o in ops):
            deps = link_dependencies(root,cwd)
        for op in ops:
            args = (['npm','ci','--ignore-scripts','--offline','--no-audit','--no-fund','--cache','.rig-cache']
                    if op['kind']=='npm-ci' else op['args'])
            if op['kind']=='check':
                import team_work
                script = op['script']
                data = team_work.read(cwd,script).encode()
                require(hashlib.sha256(data).hexdigest()==op['sha256'],'승인된 검사 스크립트 변경')
                args = ['sh',script]
            require(args[0] in RUNNERS,'명령 실행기 확인 필요')
            label = shlex.join(args)
            sdk = None
            if args[0] in ('ios-compile','android-compile'):
                from project_extras import mobile
                args,sdk = mobile(cwd,*args)
                binary = args[0]
            else:
                binary = sys.executable if args[0]=='python3' else shutil.which(args[0])
            require(binary and os.path.isabs(binary),'실행 도구 없음 · '+args[0])
            cmd = [binary,*args[1:]]
            if args[0]=='npm':
                node = shutil.which('node')
                require(node and os.path.isabs(node),'Node 실행 파일 확인 필요')
                cmd = [node,str(Path(binary).resolve()),*args[1:]]
            raw = execute(cwd,cmd,deps,label,sdk=sdk,timeout=180)
            results.append(label+' · exit 0 · sha256 '+hashlib.sha256(raw).hexdigest())
    return results

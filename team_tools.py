"""Shared task-scoped operations for managed seats."""
import hashlib
import os
from pathlib import Path
import re
import shlex

from team_checks import RUNNERS
import team_work
import team_workspace as ws
from team_rig import require

PREFIX = re.compile(r'^\[(move|delete|skill|run|check|npm-ci|ios-app|android-app)(?: ([^\]\n]+))?\]\s*')
LOCKED = {'AGENTS.md','LEARNED.md'}


def skill(root,name):
    require(re.fullmatch('[A-Za-z0-9_-]{1,80}',name),'스킬 이름 확인 필요')
    candidates = [root/part/'skills'/name/'SKILL.md' for part in ('.agents','.codex','.claude')]
    matches = [p for p in candidates if p.exists()]
    require(len(matches)==1,'프로젝트 스킬 누락 또는 중복 · '+name)
    path = matches[0]
    require(path.resolve()==path and path.is_file() and path.stat().st_nlink==1 and path.stat().st_size<=12000,
            '스킬 파일 경로 또는 크기 확인 필요')
    text = team_work.clean(path.read_bytes())
    return dict(name=name,path=str(path.relative_to(root)),sha256=hashlib.sha256(text.encode()).hexdigest(),text=text)


def parse(root,request):
    root = Path(root)
    rest = request.strip()
    result = []
    touched = set()
    while True:
        match = PREFIX.match(rest)
        if not match:
            break
        kind,raw = match.groups()
        args = shlex.split(raw or '')
        require(len(result)<12 and all(a and a.isprintable() for a in args),'작업 옵션 확인 필요')
        op = dict(kind=kind,args=args)
        if kind in ('move','delete'):
            require(len(args)==(2 if kind=='move' else 1) and len(set(args))==len(args)
                    and not touched.intersection(args) and all(team_work.allowed(n) and
                    Path(n).name.upper() not in LOCKED for n in args),'파일 작업 범위 오류')
            touched.update(args)
            src = args[0]
            require(src in team_work.catalog(root) and team_work.safe_file(root,src),'원본 파일 확인 필요')
            original = ws._git(root,'show','HEAD:'+src)
            require(original==(root/src).read_bytes(),'미커밋 원본 변경 보호')
            op['sha256'] = hashlib.sha256(original).hexdigest()
            if kind=='move':
                require(not os.path.lexists(root/args[1]) and (root/args[1]).resolve()==root/args[1],
                        '이동 대상 충돌')
        elif kind=='skill':
            require(len(args)==1,'스킬 이름 확인 필요')
            op['skill'] = skill(root,args[0])
        elif kind=='check':
            require(len(args)==1 and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',args[0]),'프로젝트 검사 이름 확인 필요')
            script = 'scripts/openrig/'+args[0]+'.sh'
            data = team_work.read(root,script).encode()
            require(data.strip() and data==ws._git(root,'show','HEAD:'+script),'커밋된 검사 스크립트 필요')
            op.update(script=script,sha256=hashlib.sha256(data).hexdigest())
        elif kind=='run':
            require(1<len(args)<=48 and args[0] in RUNNERS,'지원하지 않는 격리 명령')
            if args[0] in ('ios-compile','android-compile'):
                suffix = '.java' if args[0]=='android-compile' else '.c'
                require(len(args)==2 and team_work.allowed(args[1]) and args[1].endswith(suffix),'컴파일 소스 확인 필요')
        elif kind=='npm-ci':
            require(not args,'npm-ci 인수 확인 필요')
        else:
            require(len(args)==2 and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,100}',args[0])
                    and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+)+',args[1]),
                    '기기 ID 및 앱 ID 확인 필요')
            if kind=='ios-app':
                require(re.fullmatch('[A-Fa-f0-9-]{36}',args[0]),'시뮬레이터 UDID 확인 필요')
        result.append(op)
        rest = rest[match.end():].lstrip()
    require(not result or rest,'작업 내용을 입력하세요')
    return result


def describe(ops):
    lines = ['파일 변경은 독립 작업 폴더에만 적용됩니다.']
    for op in ops:
        kind = op['kind']
        lines.append(kind+' '+shlex.join(op['args']))
        if kind=='skill':
            lines.append('스킬 원문을 배정된 모델에 전달합니다. '+op['skill']['path']+' '+op['skill']['sha256'])
        if kind=='check':
            lines.append('격리 복사본에서 sh '+op['script']+' 실행 · SHA256 '+op['sha256'])
        if kind=='run':
            lines.append('격리된 임시 복사본에서 프로젝트 코드를 실행합니다.')
        if kind=='npm-ci':
            lines.append('로컬 캐시의 잠금 파일 의존성만 임시 복사본에 설치합니다.')
        if kind.endswith('-app'):
            lines.append('지정한 기기에서 앱 설치 여부만 조회합니다.')
    return '\n'.join(lines)


def relocate(cwd,ops):
    changes = []
    for op in ops:
        if op['kind'] not in ('move','delete'):
            continue
        names = op['args']
        src = cwd/names[0]
        require(team_work.safe_file(cwd,names[0]) and hashlib.sha256(src.read_bytes()).hexdigest()==op['sha256']
                and not src.stat().st_mode & 0o111,'승인 후 원본 변경 또는 실행 파일 보호')
        dest = cwd/names[1] if len(names)==2 else None
        if dest:
            require(dest.resolve()==dest and not os.path.lexists(dest),'이동 대상 변경')
            for parent in dest.parents:
                if parent==cwd:
                    break
                require(not (parent/'.git').exists(),'하위 저장소 보호')
        changes.append((src,dest,src.read_bytes(),src.stat().st_mode & 0o777))
    done = []
    try:
        for src,dest,data,mode in changes:
            if dest:
                dest.parent.mkdir(parents=True,exist_ok=True)
                require(dest.resolve()==dest,'이동 대상 경로 변경')
                with dest.open('xb') as f:
                    f.write(data)
                dest.chmod(mode)
            done.append((src,dest,data,mode))
            require(src.resolve()==src and src.read_bytes()==data,'작업 중 파일 변경')
            src.unlink()
        if done:
            names = set(team_work.catalog(cwd))
            require(all(not dest or str(dest.relative_to(cwd)) in names for _,dest,_,_ in done),'Git 제외 경로 이동 차단')
    except Exception:
        for src,dest,data,mode in reversed(done):
            if not os.path.lexists(src):
                with src.open('xb') as f:
                    f.write(data)
                src.chmod(mode)
            if dest and dest.resolve()==dest and dest.is_file() and dest.read_bytes()==data:
                dest.unlink()
        raise


def verify_files(cwd,ops):
    for op in ops:
        if op['kind'] in ('move','delete'):
            require(not os.path.lexists(cwd/op['args'][0]),'이동·삭제 원본이 다시 생성됨')
            if op['kind']=='move':
                require(team_work.safe_file(cwd,op['args'][1]),'이동 대상 누락')


def segment(patch,review):
    if len(patch.encode())<=192*1024:
        return patch
    parts = [patch[i:i+60000] for i in range(0,len(patch),60000)]
    result = []
    for index,part in enumerate(parts,1):
        item = review(index,len(parts),part)
        require(item.get('status')=='PASS' and isinstance(item.get('summary'),str)
                and 0<len(item['summary'].strip())<=1200,'분할 검토 보류 · '+str(index))
        result.append(dict(index=index,sha256=hashlib.sha256(part.encode()).hexdigest(),summary=item['summary']))
    return dict(sha256=hashlib.sha256(patch.encode()).hexdigest(),segments=result)


def execute(cwd,ops):
    verify_files(cwd,ops)
    import team_checks
    results = []
    local = [o for o in ops if o['kind'] in ('run','check','npm-ci')]
    if local:
        results.extend(team_checks.batch(cwd,local))
    for op in ops:
        if op['kind'].endswith('-app'):
            from project_extras import device
            results.append(device(op))
    return results


def query(root,name,args):
    require(isinstance(args,dict),'조회 인수 확인 필요')
    if name=='project_files':
        start = args.get('offset',0)
        require(type(start) is int and start>=0,'목록 위치 오류')
        files = team_work.catalog(root)
        return dict(files=files[start:start+200],total=len(files))
    if name=='read_source':
        path = args['path']
        require(path in team_work.catalog(root),'프로젝트 외부 조회 차단')
        text = team_work.read(root,path)
        offset = args.get('offset',0)
        require(type(offset) is int and 0<=offset<=len(text),'조회 위치 오류')
        return dict(text=text[offset:offset+32000],length=len(text))
    if name=='read_skill':
        return skill(root,args['name'])
    raise ValueError('지원하지 않는 도구')

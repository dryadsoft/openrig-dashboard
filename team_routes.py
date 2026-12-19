"""Optional lightweight routes for newly registered unattended tasks."""
import json
import os
from pathlib import Path
import re

import team_workspace as workspace

LABELS = {'contract':'완료 문서 보완','answer':'Master 답변','doc':'Master 문서 수정','solo':'Build 1명 + Master 검증',
          'team':'독립 팀','git':'Master Git 검토'}

PLAN = """Choose the smallest safe route. Default route team, including UI, secrets, permissions,
dependencies, migrations, release, external actions, uncertain scope or mandatory independent reviewers.
Never perform external actions. For a pure read-only question only, return just
{"route":"answer","answer":"Korean answer","proof":"observed facts and source"}.
For other routes retain the entire standard plan, including all mandatory checks.
Only for low-risk, single-file cases add route solo for a small bug fix or doc for one literal
prose correction. Include file (tracked relative path). For doc also include before and after
(unique literal text on one line of an existing .md or .txt file). Do not edit files yourself.
If a requested operation is outside local scope report blocked. Never omit tests for speed."""


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def text(value, limit=4000):
    return isinstance(value,str) and bool(value.strip()) and len(value)<=limit


def modification(request):
    return re.search(r'(?i)(수정|추가|변경|삭제|생성|구현|설치|배포|커밋|푸시|고쳐|만들)\s*(해|줘|진행|부탁|$)|'
                     r'^\s*(?:fix|edit|implement|add|remove|delete|commit|push|deploy)\b',request)


def scope(plan, request):
    route = plan.pop('route','team')
    require(route in ('team','doc','solo'),'지원하지 않는 처리 방식')
    if route=='team':
        return {},''
    file = plan.pop('file','')
    edit = {k:plan.pop(k,'') for k in ('before','after')} if route=='doc' else {}
    if (plan.get('risk')!='low' or plan.get('recommend') or plan.get('resources')
            or re.search(r'(?i)independent|device|security|독립|실기기',str(plan.get('checks')))
            or str(plan.get('category')).lower() in ('ui','visual','ui-qa','security','infra','database')
            or re.search(r'(?i)인증|권한|결제|배포|푸시|커밋|마이그레이션|보안|독립 검|auth|security|deploy|migrat|payment|credential|\b(?:db|sql|push|commit)\b',request)
            or not text(file,240) or not file.isprintable() or Path(file).is_absolute()
            or any(x.startswith('.') or not x for x in file.split('/'))
            or Path(file).suffix.lower() not in (('.md','.txt') if route=='doc' else
                ('.py','.js','.ts','.go','.rs','.kt','.swift','.java','.rb','.c','.cpp'))
            or re.search(r'(?i)auth|security|password|token|secret|migrat|permission|deploy|payment|agents\.md|skill\.md|requirements',file)):
        return {},'위험도·파일 범위 또는 추가 검증 필요'
    if route=='doc' and (not all(text(x,240) and x.isprintable() for x in edit.values())
                         or edit['before']==edit['after']):
        return {},'문서 수정 범위 확인 필요'
    return dict(route=route,file=file,**edit),''


def tracked(cwd, plan):
    path = cwd/plan['file']
    require(path.resolve(strict=True)==path and path.is_file() and path.stat().st_nlink==1,
            '일반 파일만 지원합니다')
    workspace._git(cwd,'--literal-pathspecs','ls-files','--error-unmatch','--',plan['file'])
    return path


def edit_doc(cwd, plan):
    path = tracked(cwd,plan)
    require(path.stat().st_size<=1024*1024,'큰 문서는 독립 팀 검증 필요')
    original = workspace._git(cwd,'show','HEAD:'+plan['file'])
    before,after = plan['before'].encode(),plan['after'].encode()
    require(original.count(before)==1,'단일 문구 확인 필요')
    updated = original.replace(before,after)
    if path.read_bytes()!=updated:
        require(path.read_bytes()==original,'문서 변경 감지')
        with path.open('r+b') as out:
            out.write(updated)
            out.truncate()
    require(path.read_bytes()==updated,'문서 반영 확인 필요')


def bounded(cwd, plan):
    git = workspace._git
    tracked(cwd,plan)
    owner = json.loads((cwd.parent/'owner.json').read_text())
    require(workspace._head(cwd)==owner['baseline'],'작업 기준 커밋 변경')
    names = git(cwd,'diff','--no-renames','--name-only','-z','HEAD','--')
    require(names==os.fsencode(plan['file'])+b'\0'
            and not git(cwd,'ls-files','--others','--exclude-standard','-z')
            and not git(cwd,'diff','--cached','--name-only','HEAD','--')
            and not git(cwd,'diff','--summary','HEAD','--'),'수정 파일 범위 초과')
    git(cwd,'diff','--check','HEAD','--')
    counts = git(cwd,'diff','--numstat','HEAD','--').split(b'\t')[:2]
    require(sum(map(int,counts)) <= (2 if plan['route']=='doc' else 80),'수정 줄 수 초과')


def evidence(t, data):
    require(data.get('digest')==t['frozen'] and data.get('verdict')=='approve'
            and text(data.get('reason')),'Master 재검증 또는 독립 팀 필요')
    checks = data.get('checks')
    require(isinstance(checks,dict) and set(checks)==set(t['checks']),'필수 검증 누락')
    for item in checks.values():
        require(isinstance(item,dict) and item.get('status')=='PASS' and text(item.get('proof')),
                '검증 실패 또는 근거 누락')
    return checks

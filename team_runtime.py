"""Runtime-specific front ends to the one local Master ledger."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import localrig
import projects
import team_advisors
import team_manager as tm
import team_pj


@dataclass(frozen=True)
class Adapter:
    cli: str
    prefix: str
    skills: str
    settings: str
    event: str

    def normalize(self, prompt):
        if self.prefix=='$':
            return prompt
        if re.fullmatch(r'/(?:pj(?:\s+.+)?|commit|push|commit-push)',prompt,re.S):
            return '$'+prompt[1:]
        if prompt.startswith('$'):
            return ''
        return prompt


ADAPTERS = {
    'codex': Adapter('codex','$','.agents/skills','.codex/hooks.json','UserPromptSubmit'),
    'agy': Adapter('agy','/','.agents/skills','.agents/hooks.json','PreInvocation'),
    'claude': Adapter('claude','/','.claude/skills','.claude/settings.local.json','UserPromptSubmit'),
}


def dispatch(store, runtime, session, turn, prompt):
    if runtime=='dashboard':
        text = ADAPTERS['agy'].normalize(prompt.strip())
        return team_pj.handle(store,session,turn,text,client=runtime) if text else None
    adapter = ADAPTERS[runtime]
    text = adapter.normalize(prompt.strip())
    if not text:
        return None
    return team_pj.handle(store,session,turn,text,client=runtime)


def parse(runtime, event, cwd):
    adapter = ADAPTERS[runtime]
    if event.get('cwd')!=str(cwd) or not team_pj.user_event(event):
        return None
    if runtime=='agy':
        session = event.get('conversationId')
        if (event.get('hookEventName')!=adapter.event or event.get('rootConversationId')!=session
                or type(event.get('invocationNum')) is not int or event['invocationNum']!=0
                or type(event.get('initialNumSteps')) is not int):
            return None
        text = event.get('lastUserInput')
        turn = str(event['initialNumSteps'])+'-'+hashlib.sha256(str(text).encode()).hexdigest()
    else:
        if event.get('hook_event_name')!=adapter.event:
            return None
        session = event.get('session_id')
        text = event.get('prompt')
        turn = event.get('turn_id')
        if not turn and runtime=='claude':
            # Claude has no guaranteed turn ID. Replayed submissions cannot duplicate work.
            turn = hashlib.sha256(str(text).encode()).hexdigest()
    if not (isinstance(text,str) and all(isinstance(v,str) and re.fullmatch('[A-Za-z0-9_-]{1,128}',v)
                                         for v in (session,turn))):
        return None
    return session,turn,text


def output(runtime,answer):
    if runtime=='agy':
        return dict(terminationBehavior='terminate',injectSteps=[dict(errorMessage=dict(userMessage=answer))])
    return dict(decision='block',reason=answer)


def workspace(runtime):
    return tm.ROOT/'clients'/runtime


def ensure_local():
    tm.require(not os.getenv('OPENRIG_SESSION_NAME'),'기존 좌석 안에서 중첩 실행할 수 없습니다')
    localrig.local_only()
    tm.require((tm.ROOT/'enabled').is_file() and tm.Rig(tm.ROOT/'rigs').unattended,
               '무인 Master 서비스를 먼저 설정하세요')


def native_hook(runtime):
    cwd = workspace(runtime)
    if (runtime=='codex' or Path.cwd()!=cwd or os.getenv('OPENRIG_PJ_CLIENT')!=runtime
            or os.getenv('OPENRIG_SESSION_NAME')):
        return
    args = parse(runtime,json.load(sys.stdin),cwd)
    if not args:
        return
    prompt = ADAPTERS[runtime].normalize(args[2].strip())
    if not team_pj.candidate(prompt,runtime):
        return
    try:
        ensure_local()
        store = tm.Ledger(tm.ROOT)
        try:
            answer = dispatch(store,runtime,*args)
        finally:
            store.db.close()
    except (ValueError,localrig.Notice) as exc:
        answer = str(exc)
    except Exception as exc:
        answer = '접수 여부 확인 필요 · '+type(exc).__name__
    if answer:
        print(json.dumps(output(runtime,answer),ensure_ascii=False))


def prepare(runtime):
    import pj_link
    adapter = ADAPTERS[runtime]
    tm.require(runtime!='codex','Codex는 기존 Master 세션을 사용하세요')
    cwd = workspace(runtime)
    tm.require(cwd.resolve()==cwd,'클라이언트 경로 확인 필요')
    skill = pj_link.official_skill().decode().replace('$pj','/pj').replace('$commit','/commit').replace('$push','/push')
    skill = skill.replace('UserPromptSubmit',adapter.event).replace('OpenRig Master 전용','OpenRig Master 접수용')
    skill = '\n'.join(line for line in skill.splitlines() if not line.startswith('- Codex Master에서'))
    skill += '\n접수 후 Codex Master 대화 또는 Dashboard에서 요청과 실행 범위를 승인해야 한다. 훅이 없으면 Dashboard의 J 입력을 안내한다.\n'
    command = 'python3 -IB "$HOME/.local/state/openrig-dashboard/teams/clients/'+runtime+'/openrig-client.py" '+runtime
    handler = dict(type='command',command=command,timeout=30)
    settings = ({'openrig-pj':{adapter.event:[handler]}} if runtime=='agy' else
                {'hooks':{adapter.event:[dict(hooks=[handler])]}})
    targets = {'openrig-client.py':(pj_link.PLUGIN/'service_entry.py').read_bytes(),
               adapter.skills+'/pj/SKILL.md':skill.encode(),adapter.settings:projects._encode(settings)}
    receipt = pj_link.checked(cwd,'.openrig-client.json')
    raw = projects._read(receipt)
    previous = projects._object(raw,{})
    changes = []
    record = {}
    for name,data in targets.items():
        path = pj_link.checked(cwd,name)
        old = projects._read(path)
        record[name] = pj_link.digest(data)
        if old!=data:
            tm.require(old is None or pj_link.digest(old)==previous.get(name),'사용자 설정 충돌 · '+name)
            changes.append((path,old,data))
    if record!=previous:
        changes.append((receipt,raw,projects._encode(record)))
    pj_link.apply(changes)
    return cwd


def launch(runtime,model,effort):
    ensure_local()
    tm.require(runtime in ('agy','claude'),'Codex는 기존 Master 세션을 사용하세요')
    binary = team_advisors.executable(runtime)
    tm.require(re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._-]*',model) and effort in ('low','medium','high','xhigh'),
               '모델과 추론 강도 확인 필요')
    if runtime=='agy':
        tm.require(model.endswith('-'+effort),'AGY 모델과 effort 불일치')
        args = ['--no-server','--sandbox','--mode','plan']
    else:
        args = ['--permission-mode','plan']
    cwd = prepare(runtime)
    return subprocess.call([binary,*args,'--model',model,'--effort',effort],cwd=cwd,
                           env=dict(os.environ,OPENRIG_PJ_CLIENT=runtime,AGY_CLI_DISABLE_AUTO_UPDATE='true',
                                    DISABLE_AUTOUPDATER='1'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('runtime',choices=['agy','claude'])
    parser.add_argument('--model',required=True)
    parser.add_argument('--effort',required=True)
    args = parser.parse_args()
    return launch(args.runtime,args.model,args.effort)


if __name__=='__main__':
    try:
        sys.exit(main())
    except (ValueError,RuntimeError,localrig.Notice,OSError) as exc:
        sys.exit(str(exc))

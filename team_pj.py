"""Project commands and scoped requests in the Master Codex prompt, isolated by conversation."""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

import localrig
import project_grid
import projects
import team_chat
import team_panel
import team_delivery
import team_manager as tm
import team_tools

GIT = ('$commit','$push','$commit-push')
TTL = 300
PAGE = 8


def help_text(client, verified):
    prefix = '$' if client=='codex' else '/'
    lines = [
        '$pj help · 프로젝트 선택과 작업 관리',
        '$pj · 목록 열기 → 번호 입력',
        '  next / prev / cancel · 다음 / 이전 / 닫기',
        '$pj <name> · 이름, 그룹/이름 또는 등록 경로',
        '$pj current · 현재 경로 확인',
        '$pj clear · 선택 해제',
        '$pj skills · 사용 가능한 스킬',
        '작업 요청 · 선택 후 “로그인 오류 수정해줘”',
        '$pj request <내용> · 새 작업',
        '$pj followup <id> <내용> · 후속 작업',
        '$pj status · 선택 프로젝트 최근 10건',
        '$commit / $push / $commit-push · Git 요청',
    ]
    if verified:
        lines.extend([
            '진행 상황과 승인',
            '$pj progress · 전체 진행 단계와 최근 활동',
            '$pj history · 최근 알림 10건',
            '$pj pending · 선택 프로젝트 승인 대기',
            '$pj review <id> · 승인 질문 다시 열기',
            '  질문 확인 후 5분 안에 승인 또는 거절 입력',
            '$pj repair <id> · 검증 결함 로컬 수정 및 재검증 승인',
            '$pj retry <id> · 보류된 검증 재개',
            '$pj retry <id> environment · 환경 복구 후 재검증',
        ])
    return '\n'.join(lines).replace('$',prefix)


def catalog_rows(catalog):
    return [entry for _,cells in project_grid.layout(catalog.entries,'',80,catalog.recent)
            for entry in cells]


def listing(rows, current, page, prefix='$'):
    pages = (len(rows)+PAGE-1)//PAGE
    lines = [f'프로젝트 선택 · {page+1}/{pages} · 번호 입력 또는 cancel']
    labels = [(row.get('group',''),row['label']) for row in rows]
    previous = None
    start = page*PAGE
    for index,row in enumerate(rows[start:start+PAGE],start+1):
        group = row.get('group','')
        if previous != group:
            lines.append('['+(group or '기타')+']')
            previous = group
        qualifier = ' · '+row['path'] if labels.count((group,row['label']))>1 else ''
        lines.append(f"{index}. {row['label']}"+qualifier+(' ✓' if row['path']==current else ''))
    if pages>1:
        lines.append(f'prev / next · 이름으로 선택하려면 {prefix}pj <name>')
    lines.append(f'도움말 · {prefix}pj help')
    lines.append('현재 경로 · '+(current or '미선택'))
    return '\n'.join(lines)


def match(rows, query):
    if query.startswith(('/','~/')):
        target = projects.resolve(query)
        return [row for row in rows if row['path']==target]
    key = project_grid.normalized(query)
    return [row for row in rows if key in
            [project_grid.normalized(name) for name in
             (row['label'],Path(row['path']).name,row.get('group','')+'/'+row['label'])]]


def skill_list(project,client='codex'):
    result = []
    for scope,base in [('프로젝트',Path(project)),('사용자',Path.home())]:
        folders = {'codex':('.agents','.codex'),'claude':('.claude',),'agy':('.agents','.agent'),'dashboard':('.agents','.codex')}[client]
        for folder in folders:
            root = base/folder/'skills'
            for item in sorted(root.glob('*/SKILL.md')):
                if item.parent.name.isprintable() and item.is_file():
                    result.append(scope+' · '+('$' if client=='codex' else '/')+item.parent.name)
    return '\n'.join(result) or '발견된 로컬 스킬 없음'


# Only intercept recognizable user actions. Questions, approvals and generated
# messages must continue to the original conversation without creating a task.
INTERNAL = re.compile(
    r'(?im)^\s*(?:[#>*-]+\s*)?(?:(?:from|to|sent|queue handoff|openrig|system|assistant|'
    r'dashboard|lead|build|review|qa|team report|작업 보고|팀원? 보고|검증 결과)\s*[:：]|<[/!a-z_]|'
    r'\[(?:openrig|system|queue|team|보고|알림)\b)|qitem-[a-z0-9-]+|@team-|@external\b|'
    r'\brig queue\b|\bcheck your queue\b|\bno reply route\b|^\s*```')
STATUS = re.compile(r'(?:(?:현재|지금)\s*)?(?:작업\s*)?(?:진행\s*(?:상황|상태)|작업\s*현황|작업\s*상태)'
                    r'(?:을|를|이|가)?\s*(?:알려\s*줘|보여\s*줘|어때|어떻게\s*돼)?|(?:show )?(?:task |project )?status',re.I)
ACTION = re.compile(
    r'(?:수정|변경|개선|구현|추가|제거|삭제|정리|적용|반영|생성|작성|검토|리뷰|검증|테스트|조사|분석|'
    r'해결|복구|연결|설치|업데이트|점검|확인|빌드|배포|리팩터링|실행|설계|개발|최적화|디자인|번역|비교|'
    r'만들어|고쳐|바꿔|옮겨|넣어|찾아|붙여|없애|다듬어|줄여|늘려|켜|꺼)'
    r'(?:\s*(?:작업|진행))?\s*(?:해|해\s*줘(?:요)?|해\s*주세요|하세요|줘(?:요)?|주세요|부탁(?:해|해요|합니다))$')
EN_ACTION = re.compile(r'^(?:please\s+)?(?:fix|implement|add|create|update|change|refactor|remove|delete|move|'
                       r'build|test|run|verify|review|investigate|analyze|improve|write|translate|deploy)\s+\S',re.I)


def natural(text,client):
    if not text or not text.isprintable() or INTERNAL.search(text):
        return None
    if STATUS.fullmatch(text.rstrip('.!?？')):
        return 'status'
    if ('?' in text or '？' in text or re.search(
            r'하지\s*마|하지\s*말|하지\s*않|하지\s*못|금지|보류|취소|설명해|알려\s*줘|'
            r'^(?:왜|어떻게|무엇|뭐가|언제|만약|혹시|예시|예를 들어|참고|인용|승인|거절|보고서|자동 알림)|\b(?:not|never|instead of)\b',text,re.I)):
        return None
    if re.fullmatch(r'(?:please )?(?:git )?commit (?:and|then) (?:git )?push[.!]?',text,re.I):
        return 'request $commit-push'
    if len(text)<=2000 and team_delivery.intent(text):
        return 'request '+text
    marker = '$' if client=='codex' else '/'
    skill = re.fullmatch(re.escape(marker)+r'([A-Za-z0-9_-]{1,80})\s+(.+)',text)
    if skill:
        if skill[1] in ('pj','commit','commit-push','push'):
            return None
        # Conservatively avoid intercepting unrelated native slash commands.
        if skill[2].startswith(('$','/')) or not (ACTION.search(skill[2].rstrip('.!')) or EN_ACTION.match(skill[2])):
            return None
        return 'request [skill '+skill[1]+'] '+skill[2]
    if text.startswith(('$','/','-','#','>')):
        return None
    if ACTION.search(text.rstrip('.!')) or EN_ACTION.match(text) or team_tools.PREFIX.match(text):
        return 'request '+text
    return None


def user_event(event):
    return (not event.get('agent_id') and not event.get('agentId')
            and event.get('role','user')=='user'
            and not any(event.get(k) for k in ('sourceSession','source_session','qitemId','queue_id')))


PLAN_FOLLOWUP = re.compile(
    r'(?:(?:좋아(?:요)?|그래|네|응|알겠어)[.,!]?\s*)?(?:그럼\s*)?'
    r'(?:상세\s*)?계획(?:을)?\s*(?:세워서|세우고|수립해서|수립하고|수립\s*후|대로)\s*'
    r'(?:(?:구현|개발|작업)(?:(?:까지|을)?\s*진행)?|진행)\s*해(?:\s*줘요?|\s*주세요)?[.!]?')


RELATED_BUILD = re.compile(
    r'(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]{0,79})\s*(?P<server>서버)?\s*'
    r'(?:(?:와|과|랑|및)\s*관리자(?:\s*화면)?)?\s*(?:도\s*)?'
    r'(?:(?:개발|구현|작업)\s*(?:도|까지)?\s*(?:같이|함께|병렬로)\s*진행|'
    r'(?:같이|함께|병렬로)\s*(?:개발|구현)(?:\s*진행)?)\s*해(?:\s*줘요?|\s*주세요)?[.!]?')


def related_build(store,rows,current,token,event,text,match):
    name = match['name'].casefold()
    aliases = {name}
    if match['server']:
        base = name.removesuffix('-server')
        aliases = {base+'-server','app-'+base+'-server'}
    targets = {r['path'] for r in rows if aliases.intersection(
        (r['label'].casefold(),Path(r['path']).name.casefold()))}
    if len(targets)!=1 or current in targets:
        return '별도 개발 프로젝트를 특정할 수 없습니다. $pj에서 등록 이름을 확인하세요.'
    target, = targets
    projects.check_folder(target)
    history = [t for t in store.rows() if t['event'].startswith('pj-'+token+'-') and t['state']!='duplicate']
    source = next((t for t in reversed(history) if t['project']==current),None)
    if not source or source.get('route')!='team' or source['state'] not in (
            'waiting','preparing','launching','dispatch','running','evaluation','approved',
            'reporting','closing','archived') or not source.get('criteria'):
        return '이 대화의 선택 프로젝트에서 연결할 개발 계획을 찾지 못했습니다. $pj status로 확인하세요.'
    previous = next((t for t in history if t.get('linked_task')==source['id']
                     and t['project']==target and t['state']!='cancelled'),None)
    if previous:
        return '이미 연결된 작업 · '+previous['id']+' · '+tm.LABEL.get(previous['state'],previous['state'])+'\n'+target
    task = store.request(target,event,text,from_prompt=True,linked=source['id'])
    return ('접수 · '+task['id']+' · 별도 개발팀 · 연결 작업 '+source['id']+
            '\n'+target+'\n현재 선택 유지 · '+current)


def chat_command(text):
    if tm.PAIR_REQUEST.fullmatch(text) or RELATED_BUILD.fullmatch(text):
        return 'request '+text
    if PLAN_FOLLOWUP.fullmatch(text):
        return 'request '+text
    if text.rstrip('.!?？') in ('작업 어디까지','작업 어디까지 했어','작업 어디까','전체 진행 상황 알려줘'):
        return 'progress'
    if text in team_chat.PENDING:
        return 'pending'
    if text in ('결과 알려줘','작업 결과 알려줘'):
        return 'status'
    if text in team_chat.ANSWERS:
        return 'decision'


def candidate(text,client):
    return (text in GIT or re.fullmatch(r'\$pj(?:\s+.+)?|[0-9]{1,6}|cancel|prev|next',text,re.S)
            or (client=='codex' and chat_command(text)) or natural(text,client))


def handle(store, session, turn, prompt, *, client='codex', verified=False):
    verified = verified and client=='codex'
    text = prompt.strip()
    command = re.fullmatch(r'\$pj(?:\s+(.+))?',text,re.S)
    reply = re.fullmatch(r'[0-9]{1,6}|cancel|prev|next',text)
    implicit = None if command or reply or text in GIT else natural(text,client)
    if verified:
        implicit = chat_command(text) or implicit
    if not (command or reply or text in GIT or implicit):
        return None
    tm.require(client in ('codex','agy','claude','dashboard'),'지원하지 않는 입력 경로')
    if client!='codex':
        session = client+':'+session
    token = hashlib.sha256(session.encode()).hexdigest()
    state_file = store.home/('pj-'+token+'.json')
    raw = projects._read(state_file)
    state = projects._object(raw,{})
    pending = state.get('menu')
    if command and command.group(1)=='help':
        answer = help_text(client,verified)
        # As with other intervening commands, require a fresh question before approval.
        if verified and state.get('proposal'):
            key = state.pop('proposal')['key']
            projects._write(state_file,projects._encode(state),raw)
            answer += '\n\n이전 질문 다시 확인 · $pj review '+key
        return answer
    if implicit and implicit!='progress' and not state.get('path') and not pending:
        return None
    if reply and not pending:
        return None
    catalog = projects.Catalog()
    rows = catalog_rows(catalog)
    current = state.get('path')
    paths = [r['path'] for r in rows]
    revision = hashlib.sha256(projects._encode(rows)).hexdigest()

    def save(**fields):
        nonlocal raw
        data = projects._encode(fields)
        projects._write(state_file,data,raw)
        raw = data

    if verified and implicit=='decision':
        if not state.get('proposal') or current not in paths or pending:
            return '이 대화에 열린 승인 질문이 없습니다. “승인 대기 보여줘”를 입력하세요.'
        projects.check_folder(current)
        return team_chat.reply(store,state,turn,text,save,token)
    if verified and state.get('proposal'):
        save(path=current)

    def menu(choices, prefix='', page=0):
        if not choices:
            raise ValueError('등록된 프로젝트가 없습니다 · Dashboard P에서 먼저 등록하세요')
        save(path=current,menu=dict(at=time.time(),rows=choices,revision=revision,page=page))
        return prefix+listing(choices,current,page,'$' if client=='codex' else '/')

    arg = (command.group(1) or '').strip() if command else (implicit or text)
    if verified and arg.startswith('repair '):
        import team_recovery
        key = arg[7:].strip()
        tm.require(re.fullmatch('[a-f0-9]{16}',key),'$pj repair <id> 형식으로 입력하세요.')
        child = team_recovery.request_repair(store,key,token,paths)
        return '검증 후속 수정 · '+child['id']+' · '+child['state']+'\n'+child['project']
    if verified and arg.startswith('retry '):
        key,_,mode = arg[6:].strip().partition(' ')
        tm.require(mode in ('','environment'),'retry <id> 또는 retry <id> environment')
        tm.require(re.fullmatch('[a-f0-9]{16}',key),'$pj retry <id> 형식으로 입력하세요.')
        task = store.get(key)
        if mode=='environment':
            import team_validation
            tm.require(task['project'] in paths and task['event'].startswith('pj-'+token+'-')
                       and task.get('chat_origin') and team_validation.recovery_run(task)
                       and task.get('validation') not in ('requested','running'),
                       '같은 대화에서 환경 복구가 필요한 작업만 요청할 수 있습니다.')
            store.save(task,'environment_request',validation='requested',chat_turn=token+'-'+turn,
                       validation_reason=None,error=task['error'])
            return '격리 환경 준비 접수 · '+key
        tm.require(task['project'] in paths and task['event'].startswith('pj-'+token+'-')
                   and task.get('chat_origin') and task.get('unattended') and task.get('qa_retry')
                   and task['state']=='interrupted' and task.get('qa_hold') and not task.get('qa_resume'),
                   '이 대화에서 재검증을 보류한 작업만 다시 요청할 수 있습니다.')
        store.save(task,'qa_resume',qa_resume=True,chat_turn=token+'-'+turn)
        return '기존 구현 QA 재검증 접수 · '+key
    if verified and arg in ('progress','history'):
        import team_progress
        return team_progress.report(store,paths,tm.LABEL,history=arg=='history')
    if reply:
        if text=='cancel':
            save(path=current)
            return '선택을 취소했습니다'
        shown = pending['rows']
        if not 0 <= time.time()-pending['at'] <= TTL or pending['revision']!=revision or any(row not in rows for row in shown):
            return menu(rows,'목록 변경 또는 만료 · 다시 선택하세요\n')
        if text in ('next','prev'):
            count = (len(shown)+PAGE-1)//PAGE
            return menu(shown,page=(pending['page']+(1 if text=='next' else -1))%count)
        index = int(text)
        start = pending['page']*PAGE
        if not start<index<=min(start+PAGE,len(shown)):
            return menu(shown,'현재 페이지의 번호를 확인하세요\n',pending['page'])
        selected = shown[index-1]
    elif not arg:
        return menu(rows)
    elif arg=='clear':
        save()
        return '이 대화의 프로젝트 선택을 해제했습니다'
    elif verified and (arg=='pending' or arg.startswith('review ')):
        if pending or current not in paths:
            return menu(rows,'프로젝트를 먼저 선택하세요\n')
        projects.check_folder(current)
        return team_chat.pending(store,current,arg,turn,save)
    elif arg=='current' or arg=='skills' or arg=='status' or text in GIT or arg.startswith(('request ','followup ')):
        if not current or current not in paths:
            return menu(rows,'프로젝트를 먼저 선택한 후 요청을 다시 입력하세요\n')
        projects.check_folder(current)
        if pending and (text in GIT or arg.startswith(('request ','followup '))):
            return menu(rows,'프로젝트 선택 중 · 번호 입력 또는 cancel 후 다시 요청하세요')
        if implicit and implicit.startswith('request [skill ') and text.startswith(('$','/')):
            skill = text.split()[0][1:]
            if not any((Path(current)/d/'skills'/skill/'SKILL.md').is_file()
                       for d in ('.agents','.codex','.claude')):
                return None
        if arg=='current':
            return '현재 경로 · '+current
        if arg=='skills':
            return skill_list(current,client)
        if arg=='status':
            all_tasks = store.rows()
            tasks = [t for t in all_tasks if t['project']==current]
            if verified:
                sources = {t['id'] for t in tasks if t['event'].startswith('pj-'+token+'-')}
                tasks = [t for t in all_tasks if t['project']==current or
                         (t.get('linked_task') in sources and t['project'] in paths)]
            if verified and text in ('결과 알려줘','작업 결과 알려줘') and tasks:
                latest = max(tasks,key=lambda t:t['updated'])
                if latest.get('route')=='git' and latest['state']=='archived' and latest.get('delivery'):
                    return team_chat.git_result(latest)
            if client in ('agy','claude'):
                return '\n'.join(t['id']+' · '+tm.LABEL.get(t['state'],t['state'])
                                 for t in tasks[-10:]) or '등록된 작업 없음'
            return '\n'.join(('↳ '+Path(t['project']).name+' · ' if t['project']!=current else '')+
                             t['id']+' · '+tm.LABEL.get(t['state'],t['state'])+' · '+
                             (team_chat.status(t) if verified else '')+
                             (t.get('error') or t.get('report') or t['request'])[:140]
                             for t in tasks[-10:]) or '등록된 작업 없음'
        parent = None
        body = text if text in GIT else arg.split(' ',1)[1].strip()
        if arg.startswith('followup '):
            parent,_,body = body.partition(' ')
            tm.require(re.fullmatch('[a-f0-9]{16}',parent) and body.strip(),'후속 작업 ID와 요청을 입력하세요')
        tm.require(body and len(body)<=2000,'작업 요청은 1~2000자로 입력하세요')
        event = 'pj-'+token+'-'+turn
        if client=='claude':
            event += '-'+hashlib.sha256(current.encode()).hexdigest()
        if verified and not parent and tm.PAIR_REQUEST.fullmatch(body):
            pair = tm.existing_pair(store,current,event,body)
            if pair:
                return '기존 두 작업 유지 · '+' / '.join(pair)+'\n전체 진행 상황 · $pj progress'
            if implicit and natural(text,client) is None:
                return '연결된 두 작업을 확인할 수 없습니다. $pj progress로 확인하세요.'
        related = RELATED_BUILD.fullmatch(text) if verified else None
        if related:
            return related_build(store,rows,current,token,event,text,related)
        implementation = bool(verified and implicit and PLAN_FOLLOWUP.fullmatch(text))
        if implementation:
            history = [row for row in store.rows() if row['event'].startswith('pj-'+token+'-') and row['state']!='duplicate']
            replay = next((row for row in history if row['event']==event),None)
            if replay:
                parent = replay['parent']
            elif (history and history[-1]['project']==current and history[-1]['state']=='archived'
                  and history[-1].get('route')=='answer' and history[-1].get('report')):
                parent = history[-1]['id']
            else:
                return ('이 대화에서 바로 이어갈 분석을 찾지 못했습니다. '
                        '$pj status로 확인하고 $pj followup <id> 구현할 내용을 입력하세요.')
        elif implicit and body.startswith(('이어서 ','이전 작업에 이어 ')):
            # Never borrow another project's or another conversation's context.
            previous = [row for row in store.rows() if row['project']==current
                        and row['event'].startswith('pj-'+token+'-') and row['state'] not in ('cancelled','duplicate')]
            replay = next((row for row in previous if row['event']==event),None)
            if replay:
                parent = replay['parent']
            elif len(previous)==1:
                parent = previous[0]['id']
            else:
                prefix = '$' if client=='codex' else '/'
                return '후속 작업을 지정하세요 · '+prefix+'pj status → '+prefix+'pj followup <id> 작업 내용'
        task = store.request(current,event,body,parent,from_prompt=True,client=client,
                             implementation=implementation)
        if verified and team_panel.needs_reply(task):
            return team_chat.present(store,task,turn,save)
        notice = ' · Dashboard에서 실행 범위 승인 필요' if task['state']=='git_proposed' else ''
        if task['state']=='intake':
            notice=' · Dashboard에서 요청 승인 필요'
        if implementation and task.get('auto_assign') and task['state'] in ('inbox','planning'):
            notice = ' · 계획 검증 후 개발팀 자동 배정 · 진행 확인은 $pj status'
        if parent:
            notice += ' · 후속 대상 '+parent
        return '접수 · '+task['id']+notice+'\n'+current
    else:
        try:
            choices = match(rows,arg)
        except localrig.Notice:
            return menu(rows,'경로를 확인하세요 · 등록된 폴더만 선택할 수 있습니다')
        if not choices:
            return menu(rows,'일치하는 등록 프로젝트 없음 · 다시 선택하세요')
        if len(choices)>1:
            return menu(choices,'이름 중복 · 번호로 선택하세요\n')
        selected = choices[0]
    try:
        projects.check_folder(selected['path'])
    except localrig.Notice:
        return menu(rows,'선택한 폴더가 없거나 변경되었습니다')
    save(path=selected['path'])
    return '선택 · '+selected['label']+'\n'+selected['path']+'\n작업 내용을 바로 입력하세요. 예) 로그인 오류 수정해줘'


def hook(event):
    if (event.get('hook_event_name')!='UserPromptSubmit' or not user_event(event)
            or os.getenv('OPENRIG_SESSION_NAME')!=tm.MASTER_SEAT
            or event.get('cwd')!=str(tm.ROOT/'master') or Path.cwd()!=tm.ROOT/'master'):
        return None
    if not isinstance(event.get('prompt'),str):
        return None
    text = event['prompt'].strip()
    if not candidate(text,'codex'):
        # A later bare answer must not approve a question from before another conversation turn.
        session = event.get('session_id')
        if isinstance(session,str) and session:
            token = hashlib.sha256(session.encode()).hexdigest()
            path = tm.ROOT/'master'/('pj-'+token+'.json')
            raw = projects._read(path)
            state = projects._object(raw,{})
            if state.pop('proposal',None):
                projects._write(path,projects._encode(state),raw)
        return None
    tm.require(all(re.fullmatch('[a-zA-Z0-9_-]{1,128}',event.get(k) or '')
                   for k in ('session_id','turn_id')),'대화와 요청 ID 확인 필요')
    tm.identity(tm.MASTER_SEAT)
    tm.require((tm.ROOT/'enabled').is_file() and tm.Rig(tm.ROOT/'rigs').unattended,'무인 Master가 비활성 상태입니다')
    store = tm.Ledger(tm.ROOT)
    try:
        answer = handle(store,event['session_id'],event['turn_id'],text,verified=True)
        if answer:
            import pj_link
            pj_link.mark_used(store.home)
        return answer
    finally:
        store.db.close()


def run_hook():
    try:
        answer = hook(json.load(sys.stdin))
    except (ValueError,localrig.Notice) as exc:
        answer = str(exc)
    except Exception as exc:
        answer = '접수 여부 확인 필요 · '+type(exc).__name__
    if answer:
        print(json.dumps(dict(decision='block',reason=answer),ensure_ascii=False))


if __name__=='__main__':
    if sys.argv[1:]==['install']:
        import pj_link
        print('\n'.join(pj_link.inspect_link(write=True,repair=True)))
    elif sys.argv[1:]==['hook']:
        run_hook()
    else:
        raise SystemExit('team_pj.py install | hook')

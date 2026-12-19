"""One-use Master conversation prompts. Only the host service can execute a grant."""
import os
from pathlib import Path
import subprocess
import time

import localrig
import projects
import team_batch
import team_delivery as git
import team_panel
from team_rig import require

ANSWERS = {'승인':True,'거절':False,'approve':True,'reject':False}
PENDING = ('승인 대기','승인 대기 보여줘','승인할 작업 보여줘')
TTL = 300


class Dialog:
    """Collect the existing Dashboard question without answering it, or replay it on the host."""
    def __init__(self, yes=None):
        self.yes = yes
        self.text = None

    def ask(self,win,title,body,*,mode):
        require(mode=='conversation' and self.text is None,'대화 범위 확인 필요')
        self.text = body+'\n'+title
        return self.yes


def question(store,task):
    project = task['project']
    projects.check_folder(project)
    action = git.retry_action(task)
    scope = None
    if git.resumable(task) or task['state']=='git_review':
        body = git.read_preview(task)+'\n표시된 Git 작업을 실행할까요?'
    elif action:
        localrig.local_only()
        expand = (task['state']=='git_proposed' and action=='commit-push'
                  and not git.git(project,'diff','--cached','--name-only','-z','HEAD','--'))
        if expand:
            action = 'all-commit-push'
        scope = git.read_scope(project,action)
        title,summary = team_panel.describe_scope(project,task['request'],action,scope)
        body = ('스테이징이 비어 있어 전체 범위를 제안합니다.\n' if expand else '')+summary+'\n'+title
    else:
        require(task['state'] in ('intake','recommendation','tool_review'),'응답 대기 작업이 아닙니다')
        dialog = Dialog()
        team_panel.respond(dialog,None,store,task)
        body = dialog.text
    require(len(body.encode())<=12000,'승인 범위가 너무 큽니다. 작업을 나눠주세요')
    return body,scope,team_batch.digest([task['id'],project,task['state'],body,scope])


def present(store,task,turn,save):
    project = task['project']
    try:
        body,_,digest = question(store,task)
    except (OSError,ValueError,localrig.Notice,subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc,(ValueError,localrig.Notice)) else type(exc).__name__
        save(path=project)
        return '승인 보류 · '+task['id']+'\n'+reason+'\n다시 확인하려면 $pj review '+task['id']
    save(path=project,proposal=dict(key=task['id'],version=task['version'],digest=digest,
                                    turn=turn,at=time.time()))
    return ('작업 '+task['id']+' · 승인 필요\n'+body+
            '\n5분 안에 이 대화에 승인 또는 거절을 입력하세요.')


def pending(store,project,arg,turn,save):
    rows = [t for t in store.rows() if t['project']==project and team_panel.needs_reply(t)]
    if arg!='pending':
        rows = [t for t in rows if t['id']==arg.removeprefix('review ')]
    else:
        rows = [t for t in rows if not t.get('declined')]
    if len(rows)==1:
        return present(store,rows[0],turn,save)
    save(path=project)
    if not rows:
        return '선택한 프로젝트에 해당 승인 대기가 없습니다.'
    return '승인할 작업을 선택하세요.\n'+'\n'.join(
        '$pj review '+t['id']+' · '+t['request'].replace('\n',' ')[:90] for t in rows)


def status(task):
    if task.get('chat_decision'):
        return '승인 접수 · '
    if team_panel.needs_reply(task) and not task.get('declined'):
        return '승인 필요 · $pj review '+task['id']+' · '
    return ''


def reply(store,state,turn,text,save,token):
    item = state['proposal']
    task = store.get(item['key'])
    path = state['path']
    save(path=path)
    require(task['project']==path and task['version']==item['version'] and team_panel.needs_reply(task)
            and item['turn']!=turn and 0<=time.time()-item['at']<=TTL,
            '승인 만료 또는 작업 변경 · $pj review '+task['id'])
    event = token+'-'+turn
    if not ANSWERS[text]:
        if task['state'] in ('git_proposed','tool_review','intake','recommendation'):
            store.save(task,'chat_rejected',chat_turn=event,state='cancelled',declined=True)
        else:
            store.save(task,'chat_rejected',chat_turn=event,declined=True,error=task.get('error',''))
        return '거절 완료 · '+task['id']+' · 실행하지 않습니다.'
    require(question(store,task)[2]==item['digest'],'승인 범위 변경 · $pj review '+task['id'])
    store.save(task,'chat_approved',chat_turn=event,chat_decision=dict(yes=True,digest=item['digest'],at=time.time()),
               error=task.get('error',''),chat_origin=True)
    return '승인 접수 · '+task['id']+' · 검증 후 처리합니다. 결과는 $pj status로 확인하세요.'


def apply(store,task):
    """Run only in Manager.advance. All mutation paths use the existing optimistic ledger lock."""
    decision = task['chat_decision']
    require(not os.getenv('OPENRIG_SESSION_NAME') and decision['yes'] is True and
            0<=time.time()-decision['at']<=TTL,'승인 기한 또는 관리 서비스 확인 필요')
    localrig.local_only()
    _,scope,digest = question(store,task)
    require(digest==decision['digest'],'승인 후 범위 변경 · 다시 승인하세요')
    if scope:
        expanded = scope['delivery']['action']!=git.retry_action(task)
        return git.retry(store,task,approved=scope,expand=expanded)
    return team_panel.respond(Dialog(True),None,store,task)


def notify(task,seat):
    """Literal transient notification only, never keystrokes or an agent message."""
    if not task.get('chat_origin'):
        return
    if task['state']=='archived':
        result = '완료 '+str(task.get('frozen') or '')[:10]
    elif task.get('error') or task['state'] in ('interrupted','contract_hold','git_check'):
        result = '보류 · $pj status'
    elif team_panel.needs_reply(task):
        result = '승인 대기 · $pj review '+task['id']
    else:
        return
    label = 'OpenRig · '+Path(task['project']).name+' · '+task['id']+' · '+result
    try:
        clients = subprocess.check_output(['tmux','list-clients','-t','='+seat,'-F','#{client_name}'],
                                          text=True,timeout=2,stderr=subprocess.DEVNULL)
        for client in clients.splitlines():
            subprocess.run(['tmux','display-message','-l','-d','8000','-c',client,'-t','='+seat,label],
                           stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=2)
    except (OSError,subprocess.SubprocessError):
        pass

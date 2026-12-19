"""Runtime boundaries for managed OpenRig seats. Interactive clients live in team_runtime."""
import json
import re

import localrig
import team_policy
from team_rig import Rig, require


def validate(condition,message):
    # The ledger expects ValueError for invalid plans and stale deliveries.
    if not condition:
        raise ValueError(message)


def plan(task,profiles,required,scope,escalation):
    import team_agy
    managed = [p for p in profiles.values() if p['runtime']==team_agy.NAME]
    if managed:
        validate(task.get('unattended') and task.get('route')!='contract','AGY 무인 팀 프로필 확인 필요')
        for profile in managed:
            team_agy.validate(profile)
        import team_checks
        contract = scope and scope['route']=='contract'
        if not contract and profiles['qa']['runtime']==team_agy.NAME:
            validate(set(required)-{'qa','review'}<=team_checks.SUPPORTED,
                    '필수 검사를 생략할 수 없습니다 · T → P에서 이 작업 QA를 Codex로 지정하세요')
        if scope and not contract:
            scope,escalation = None,'AGY 독립 팀 검증'
    validate(all(p['runtime'] in ('codex',team_agy.NAME) and not p.get('account_ref') and not p.get('permissions')
                for p in profiles.values()), '실행 검증 전인 프로필입니다. 설정을 확인하세요')
    return scope,escalation


def preflight(root,unattended,profiles):
    import team_agy
    agy = {role:p for role,p in profiles.items() if p.get('runtime')==team_agy.NAME}
    if agy:
        require(unattended and root==team_agy.ROOT,'AGY는 관리 서비스에서만 실행합니다')
        team_agy.check_preset()
        for profile in agy.values():
            team_agy.binary(profile)
    pins = {p['runtime_version'] for p in profiles.values() if p.get('runtime_version') and p['runtime']=='codex'}
    require(len(pins)<=1, '팀 런타임 버전 충돌')
    pin = next(iter(pins),None)
    return agy,pin


def member(name,role,profile,cwd,instruction,unattended,files):
    import team_agy
    require((profile.get('runtime') in ('codex',team_agy.NAME)) and
            re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]*', profile.get('model') or '') and
            profile.get('effort') in ('low', 'medium', 'high', 'xhigh'), '실행 프로필 미지원')
    require(not profile.get('account_ref') and not profile.get('permissions'),
            '계정 또는 개별 권한 프로필 적용 미지원')
    directory = 'agents/'+role
    runtime = profile['runtime']
    agent = dict(name=role,version='1.0',description=role,defaults=dict(runtime=runtime),
                 profiles={'default':dict(uses=dict(skills=[],plugins=[],guidance=[]))})
    # Existing owner records require byte-identical JSON, including key order.
    seat = dict(id=role,role=role,runtime=runtime)
    if runtime==team_agy.NAME:
        folder = team_agy.folder(name,role)
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        seat.update(profile='default',cwd=str(folder),agent_ref='local:'+directory)
    else:
        permissions = team_policy.permissions(role) if unattended else dict(
            sandbox='workspace-write' if role in ('master','build') else 'read-only',approval='on-request')
        seat.update(model=profile['model'],effort=profile['effort'],profile='default',cwd=str(cwd),
                    agent_ref='local:'+directory,codex_permissions=permissions)
        files[directory+'/role.md'] = team_policy.guidance(role) if unattended else instruction
        agent['startup'] = dict(files=[dict(path='role.md',orientation='role',delivery_hint='send_text',required=True)])
    files[directory+'/agent.yaml'] = json.dumps(agent)
    return seat


def verify(rig,name,role):
    rows = localrig.rig('ps','--nodes','--rig',name,'--full')
    row, = [r for r in rows if r['canonicalSessionName']==rig.address(name,role)]
    if isinstance(rig,Rig) and role in rig._state(name).get('agy',{}):
        import team_agy
        state = rig._state(name)
        validate(row['nodeId'] in state['nodes'] and row['rigId']==state['rigId'],'AGY 좌석 세대 불일치')
        return team_agy.verify(row,state['agy'][role])
    team_policy.verify_launch(row,role)
    if isinstance(rig,Rig):
        import fleet_codex
        version = rig._state(name).get('runtime_version')
        if version and fleet_codex.actual(row)!=version:
            if role!='master':
                raise ValueError('실행 중인 Codex 버전 불일치 · '+role)
            rig.reconcile_master(fleet_codex.actual(row))


def notify(rig,name,role,seat,key,payload):
    if isinstance(rig,Rig) and role in rig._state(name).get('agy',{}):
        import team_agy
        team_agy.ticket(seat,key,payload)

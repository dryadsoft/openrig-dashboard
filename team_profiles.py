"""Persistent execution profile policy and independent-task performance evidence.

This database is separate from OpenRig's queue and runtime databases. Profile
selection snapshots belong to each task; callers must persist the returned
profiles before launching a team.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3

POLICY_VERSION = 1
ROLES = ('lead', 'build', 'review', 'qa')
STAGE_ADVISORS = {'plan':'master-plan','job':'lead-plan','build':'build-plan',
                  'review':'review-plan','qa':'qa-plan'}
ALL_ROLES = ('master', *ROLES, 'research', 'architect', *STAGE_ADVISORS.values())
SCOPES = ('template', 'project', 'task', 'seat')
EFFORTS = ('low', 'medium', 'high', 'xhigh')
OUTCOMES = ('first_pass', 'final_pass', 'rework', 'omission', 'regression',
            'rollback', 'serious_defect', 'required_checks_pass', 'independent_review')
METRICS = ('usage', 'cost', 'work_seconds', 'queue_seconds')
VERSIONS = ('model_version', 'runtime_version')
WINDOW_DAYS = 90
OBSERVATION_DAYS = 14
MIN_SAMPLES = 20
EXCELLENT_SAMPLES = 50


class ProfileBlocked(ValueError):
    """The requested policy cannot safely produce a profile."""


def _dump(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def _now():
    return datetime.now(timezone.utc)


def _date(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError('timestamp requires timezone')
    return result.astimezone(timezone.utc)


def _profile(runtime, model, effort):
    return dict(runtime=runtime, model=model, effort=effort, account_ref=None,
                permissions=None, alternatives=[], policy_version=POLICY_VERSION)


def defaults():
    return {
        'lead': _profile('codex', 'gpt-6.3-astra', 'medium'),
        'build': _profile('codex', 'gpt-6.2-sol', 'medium'),
        'review': _profile('codex', 'gpt-6.3-astra', 'high'),
        'qa': _profile('codex', 'gpt-6.2-sol', 'high'),
    }


def _defaults(category, risk):
    profiles = defaults()
    profiles.update(master=_profile('codex', 'gpt-6.3-astra', 'high'),
                    research=_profile('codex', 'gpt-6.2-sol', 'medium'),
                    architect=_profile('codex', 'gpt-6.3-astra', 'high'))
    if category.lower() in ('ui', 'visual', 'ui-qa'):
        profiles['qa'] = _profile('codex', 'gpt-6.1-terra', 'medium')
    if risk.lower() == 'high':
        profiles['lead']['effort'] = 'high'
        profiles['build']['effort'] = 'high'
    return profiles


def _validate_profile(value):
    if not isinstance(value, dict):
        raise ValueError('profile must be an object')
    allowed = {'runtime', 'model', 'effort', 'account_ref', 'permissions',
               'alternatives', 'policy_version', *VERSIONS}
    if value.keys() - allowed:
        raise ValueError('unsupported profile fields')
    for field in ('runtime', 'model'):
        if not isinstance(value.get(field), str) or not value[field].strip():
            raise ValueError('missing ' + field)
    if value.get('effort') not in EFFORTS:
        raise ValueError('invalid effort')
    profile = _profile(value['runtime'], value['model'], value['effort'])
    profile.update(value)
    if profile['policy_version'] != POLICY_VERSION:
        raise ValueError('unsupported policy version')
    for field in ('account_ref', 'permissions', *VERSIONS):
        if profile.get(field) is not None and (not isinstance(profile[field], str)
                                              or not profile[field].strip()):
            raise ValueError('invalid ' + field)
    if (not isinstance(profile['alternatives'], list)
            or not all(isinstance(item, str) for item in profile['alternatives'])):
        raise ValueError('invalid alternatives')
    return profile


@contextmanager
def _database(root):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / 'team-profiles.sqlite3'
    # Create private file before SQLite opens it on first use.
    path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(str(path), timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (
                scope TEXT, target TEXT, role TEXT, mode TEXT, value TEXT,
                PRIMARY KEY (scope,target,role)
            );
            CREATE TABLE IF NOT EXISTS timings (
                queue_id TEXT PRIMARY KEY, task_id TEXT, attempt INTEGER, role TEXT,
                phase TEXT, seat TEXT, queue_seconds REAL, work_seconds REAL, verdict TEXT
            );
            CREATE TABLE IF NOT EXISTS results (
                task_id TEXT, role TEXT, project TEXT, category TEXT, risk TEXT,
                checks TEXT, completed TEXT, evidence TEXT,
                PRIMARY KEY (task_id,role)
            );
        """)
        with db:
            yield db
    finally:
        db.close()


def configure(root, scope, target, role, mode, value=None):
    """Persist explicit settings. Auto candidates are allowlisted, versioned
    profiles with current support and usage confirmation expiring at ready_until.
    A required project profile is a separate constraint from its defaults.
    """
    if scope not in SCOPES or role not in ALL_ROLES or not isinstance(target, str):
        raise ValueError('invalid scope, target or role')
    if (scope == 'template') != (target == ''):
        raise ValueError('template has empty target; other scopes need a target')
    if mode in ('required', 'clear-required') and scope != 'project':
        raise ValueError('required settings are project scoped')
    if role == 'master' and mode == 'auto':
        raise ValueError('Master requires manual selection')
    if role in STAGE_ADVISORS.values() and (scope not in ('project','task') or mode not in ('manual','clear')):
        raise ValueError('단계별 검토는 프로젝트 또는 작업별 수동 설정만 지원합니다')
    if mode in ('manual', 'required'):
        value = _validate_profile(value)
        if value['runtime']=='agy-managed':
            import team_agy
            if mode!='manual' or role not in ('master',*ROLES) or (role=='master' and scope!='template'):
                raise ValueError('AGY 관리 좌석은 수동 고정만 지원합니다. Master는 template 범위입니다')
            team_agy.validate(value)
        if role in STAGE_ADVISORS.values():
            import team_advisors
            team_advisors.validate(value)
            if not value.get('runtime_version'):
                raise ValueError('외부 런타임 버전 고정 필요')
    elif mode == 'auto':
        if not isinstance(value, dict) or not isinstance(value.get('candidates'), list):
            raise ValueError('auto requires baseline and allowlisted candidates')
        baseline = _validate_profile(value.get('baseline'))
        candidates = [_validate_profile(item) for item in value['candidates']]
        if not all(all(profile.get(field) for field in VERSIONS)
                   for profile in [baseline, *candidates]):
            raise ValueError('auto requires exact observed model and runtime versions')
        if not candidates or _date(value['ready_until']) <= _now():
            raise ValueError('auto requires unexpired support and capacity confirmation')
        value = dict(baseline=baseline, candidates=candidates,
                     ready_until=value['ready_until'])
    elif mode not in ('clear', 'clear-required'):
        raise ValueError('invalid mode')
    # Project requirements coexist with project default and manual locks.
    stored_role = role + ':required' if mode in ('required', 'clear-required') else role
    with _database(root) as db:
        if mode in ('clear', 'clear-required'):
            db.execute('DELETE FROM settings WHERE scope=? AND target=? AND role=?',
                       (scope, target, stored_role))
        else:
            db.execute('INSERT OR REPLACE INTO settings VALUES (?,?,?,?,?)',
                       (scope, target, stored_role, mode, _dump(value)))


def settings(root):
    with _database(root) as db:
        return [dict(scope=row['scope'], target=row['target'], role=row['role'],
                     mode=row['mode'], value=json.loads(row['value']))
                for row in db.execute('SELECT * FROM settings ORDER BY scope,target,role')]


def _checks(checks):
    if isinstance(checks, str) or not all(isinstance(check, str) for check in checks):
        raise ValueError('checks must be a collection of strings')
    return _dump(sorted(set(checks)))


def _identity(profile):
    if set(profile) == set(ROLES) and all(isinstance(value, dict) for value in profile.values()):
        return tuple((role, _identity(profile[role])) for role in ROLES)
    return tuple(profile.get(field) for field in
                 ('runtime', 'model', 'effort', *VERSIONS, 'policy_version',
                  'account_ref', 'permissions'))


def choose(root, project, category, risk, *, task_id=None, checks=(), seats=None):
    """Select and return a detached four-role snapshot, or block explicitly."""
    profiles = _defaults(category, risk)
    with _database(root) as db:
        rows = {(row['scope'], row['target'], row['role']): row
                for row in db.execute('SELECT * FROM settings')}
        for role in ROLES:
            scopes = [('template', ''), ('project', project)]
            if task_id:
                scopes.append(('task', task_id))
            if seats and role in seats:
                scopes.append(('seat', seats[role]))
            applicable = [rows[(*scope, role)] for scope in scopes if (*scope, role) in rows]
            locked = [row for row in applicable if row['mode'] == 'manual']
            # A more specific explicit manual lock overrides a broader lock.
            row = (locked or applicable)[-1] if applicable else None
            if row:
                value = json.loads(row['value'])
                if row['mode'] == 'auto':
                    if _date(value['ready_until']) <= _now():
                        raise ProfileBlocked(f'{role}: auto readiness confirmation expired')
                    recommendation = _recommend(db, project, category, risk, role,
                                                checks, value['baseline'], value['candidates'])
                    eligible = [item for item in recommendation if item['eligible']]
                    if not eligible:
                        raise ProfileBlocked(f'{role}: no validated auto candidate')
                    profiles[role] = eligible[0]['profile']
                else:
                    profiles[role] = value
            requirement = rows.get(('project', project, role + ':required'))
            if requirement:
                required = json.loads(requirement['value'])
                if row and any(required.get(key) != profiles[role].get(key)
                               for key in ('runtime', 'model', 'effort', 'permissions', 'account_ref')
                               if required.get(key) is not None):
                    raise ProfileBlocked(f'{role}: selected profile conflicts with project requirement')
                if not row:
                    profiles[role] = required
    return {role: profiles[role] for role in ROLES}


def record_result(root, *, task_id, role, project, category, risk, checks,
                  completed, requested, observed=None, **evidence):
    """Record one independent task result per role (or a team result).
    The role outcome must be independently attributable. Unknown values are None.
    Observation extensions cannot overwrite initial or final submission outcomes.
    """
    if not task_id or role not in (*ALL_ROLES, 'team'):
        raise ValueError('invalid task or role')
    for field in OUTCOMES:
        if evidence.get(field) is not None and type(evidence[field]) is not bool:
            raise ValueError('invalid quality outcome: ' + field)
    for field in METRICS:
        value = evidence.get(field)
        if value is not None and (type(value) not in (int, float)
                                  or not math.isfinite(value) or value < 0):
            raise ValueError('invalid metric: ' + field)
    if set(evidence) - set(OUTCOMES + METRICS + ('observed_until', 'feedback', 'exclusion')):
        raise ValueError('unknown evidence field')
    if evidence.get('exclusion') is not None and not isinstance(evidence['exclusion'], str):
        raise ValueError('exclusion reason must be a string')
    finished = _date(completed)
    if finished > _now():
        raise ValueError('future completion timestamp')
    if evidence.get('observed_until') and not finished <= _date(evidence['observed_until']) <= _now():
        raise ValueError('invalid observation timestamp')
    def normalize(profile):
        if role == 'team':
            if not isinstance(profile, dict) or set(profile) != set(ROLES):
                raise ValueError('team result requires all four seat profiles')
            return {key: _validate_profile(value) for key, value in profile.items()}
        return _validate_profile(profile)
    evidence.update(requested=normalize(requested), observed=normalize(observed) if observed else None)
    row = (task_id, role, project, category, risk, _checks(checks), completed)
    with _database(root) as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT * FROM results WHERE task_id=? AND role=?', row[:2]).fetchone()
        if existing:
            old = json.loads(existing['evidence'])
            if tuple(existing)[:-1] != row:
                raise ValueError('task result identity conflict')
            mutable = ('omission','observed_until', 'regression', 'rollback', 'serious_defect', 'feedback')
            if old.get('observed') and evidence.get('observed'):
                before,after = old['observed'],evidence['observed']
                pairs = [(before[r],after[r]) for r in ROLES] if role=='team' else [(before,after)]
                for prior,current in pairs:
                    for field in VERSIONS:
                        if prior.get(field) is None and current.get(field):
                            prior[field] = current[field]
            # Only append missing observations. Never replace a known version or initial outcome.
            if any(old.get(key) != evidence.get(key) for key in set(old) | set(evidence)
                   if key not in mutable and not (old.get(key) is None and
                       key in ('observed','omission','usage','cost'))):
                raise ValueError('task result conflict')
            if old.get('observed_until') and (not evidence.get('observed_until')
                    or _date(evidence['observed_until']) < _date(old['observed_until'])):
                raise ValueError('observation cannot move backwards')
            if any(old.get(key) is True and evidence.get(key) is not True
                   for key in ('omission','regression', 'rollback', 'serious_defect')):
                raise ValueError('recorded defects cannot be removed')
            db.execute('UPDATE results SET evidence=? WHERE task_id=? AND role=?',
                       (_dump(evidence), *row[:2]))
        else:
            db.execute('INSERT INTO results VALUES (?,?,?,?,?,?,?,?)', (*row, _dump(evidence)))


def measure(root, task, phase, role, row, data):
    """Only called after the queue receipt has passed identity checks."""
    def stamp(value):
        try:
            return _date(value.replace('Z','+00:00')) if isinstance(value,str) else None
        except ValueError:
            return None
    def elapsed(a,b):
        return (b-a).total_seconds() if a and b and b>=a else None
    created = stamp(row.get('tsCreated'))
    claimed = stamp(row.get('claimedAt'))
    closed = stamp(row['closingTransition'].get('ts'))
    verdict = data.get('verdict') if phase=='verdict' else None
    with _database(root) as db:
        db.execute('INSERT OR IGNORE INTO timings VALUES (?,?,?,?,?,?,?,?,?)',
                   (row['qitemId'],task['id'],task['attempt'],role,phase,row['destinationSession'],
                    elapsed(created,claimed),elapsed(claimed,closed),
                    verdict if verdict in ('approve','reject') else None))


def timings(root,task_id):
    with _database(root) as db:
        return [dict(row) for row in db.execute(
            'SELECT * FROM timings WHERE task_id=? ORDER BY rowid',(task_id,))]


def followup(root,task_id,proof,omission,regression,rollback,serious_defect,role='team',model_versions=None):
    flags = dict(omission=omission,regression=regression,rollback=rollback,serious_defect=serious_defect)
    if (not isinstance(proof,str) or not proof.strip() or not all(type(v) is bool for v in flags.values())
            or not isinstance(model_versions if model_versions is not None else {},dict)):
        raise ValueError('quality proof and boolean outcomes required')
    with _database(root) as db:
        row = db.execute('SELECT * FROM results WHERE task_id=? AND role=?',(task_id,role)).fetchone()
        if not row:
            raise ValueError('unknown result')
        params = dict(row)
    evidence = json.loads(params.pop('evidence'))
    params['checks'] = json.loads(params['checks'])
    for key,value in (model_versions or {}).items():
        profiles = evidence.get('observed')
        if not profiles or key not in (ROLES if role=='team' else (role,)):
            raise ValueError('missing observed profile')
        (profiles[key] if role=='team' else profiles)['model_version'] = value
    history = evidence.get('feedback')
    if not isinstance(history,list):
        history = [] if history is None else [history]
    now = _now().isoformat()
    history.append(dict(at=now,proof=proof,**flags))
    evidence.update(flags,feedback=history,observed_until=now)
    record_result(root,**params,**evidence)
    return now


def _report(db, project, category, risk, role, checks, profile):
    now = _now()
    completed = []
    excluded = {}
    observing = 0
    total = 0
    def matches(candidate):
        if role == 'team':
            return candidate and all(_identity(candidate[r]) == _identity(profile[r]) for r in ROLES)
        return candidate and _identity(candidate) == _identity(profile)
    for row in db.execute('SELECT * FROM results WHERE project=? AND category=? AND risk=? AND role=? AND checks=?',
                          (project, category, risk, role, _checks(checks))):
        item = json.loads(row['evidence'])
        if not matches(item['requested']) and not matches(item.get('observed')):
            continue
        finished = _date(row['completed'])
        if finished < now - timedelta(days=WINDOW_DAYS):
            continue
        total += 1
        reason = item.get('exclusion')
        observed = item.get('observed')
        versioned = ([observed[r] for r in ROLES] if role == 'team' and observed else [observed])
        if not reason and (not matches(observed)
                           or not all(p and all(p.get(k) for k in VERSIONS) for p in versioned)):
            reason = 'observed profile/version unknown or different'
        if not reason and (not item.get('observed_until') or
                           _date(item['observed_until']) < finished + timedelta(days=OBSERVATION_DAYS)):
            observing += 1
            continue
        if not reason and any(item.get(field) is None for field in OUTCOMES):
            reason = 'quality evidence incomplete'
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
        else:
            completed.append(item)
    return dict(total=total, samples=len(completed), observing=observing, excluded=excluded,
                outcomes={key: sum(item[key] for item in completed) for key in OUTCOMES},
                metrics={key: dict(known=sum(item.get(key) is not None for item in completed),
                                   total=sum(item[key] for item in completed if item.get(key) is not None)
                                   if any(item.get(key) is not None for item in completed) else None)
                         for key in METRICS},
                feedback=[item['feedback'] for item in completed if item.get('feedback') is not None])


def compare_teams(root,task):
    """Group outcomes by measured team, never credit an individual for team evidence."""
    args = (task['project'],task['category'],task['risk'],'team',task['checks'])
    groups = {}
    unknown = 0
    baseline = None
    with _database(root) as db:
        rows = db.execute('SELECT task_id,completed,evidence FROM results WHERE project=? AND category=? '
                          'AND risk=? AND role=? AND checks=?', (*args[:4],_checks(args[4])))
        cutoff = _now()-timedelta(days=WINDOW_DAYS)
        for row in rows:
            if _date(row['completed']) < cutoff:
                continue
            actual = json.loads(row['evidence']).get('observed')
            if not actual or not all(actual[r].get(v) for r in ROLES for v in VERSIONS):
                unknown += 1
                continue
            groups[_dump(_identity(actual))] = actual
            if row['task_id']==task['id']:
                baseline = actual
        entries = []
        for profile in groups.values():
            result = _report(db,*args,profile)
            entry = dict(profile=profile,samples=result['samples'],observing=result['observing'],
                         excluded=result['excluded'],outcomes=result['outcomes'],metrics=result['metrics'])
            if not baseline:
                entry['status'] = '기준 작업의 버전 근거 필요'
            elif _identity(profile)==_identity(baseline):
                entry['status'] = '선택한 작업의 팀'
            else:
                rec = _recommend(db,*args,baseline,[profile])[0]
                entry['status'] = '추천 후보' if rec['eligible'] else '추천 보류'
                entry['reasons'] = rec['reasons']
            entries.append(entry)
    return dict(unversioned=unknown,teams=entries)


def report(root, project, category, risk, role, checks, profile):
    with _database(root) as db:
        return _report(db, project, category, risk, role, checks, profile)


def _interval(successes, count):
    if not count:
        return 0., 1.
    z = 1.96
    proportion = successes / count
    denominator = 1 + z*z/count
    center = (proportion + z*z/(2*count)) / denominator
    radius = z * math.sqrt((proportion*(1-proportion) + z*z/(4*count))/count) / denominator
    return max(0., center-radius), min(1., center+radius)


def _recommend(db, project, category, risk, role, checks, baseline, candidates):
    reference = _report(db, project, category, risk, role, checks, baseline)
    recommendations = []
    good = ('first_pass', 'final_pass', 'required_checks_pass', 'independent_review')
    bad = ('rework', 'omission', 'regression', 'rollback', 'serious_defect')
    for profile in candidates:
        result = _report(db, project, category, risk, role, checks, profile)
        n, bn = result['samples'], reference['samples']
        reasons = []
        if n < EXCELLENT_SAMPLES or bn < MIN_SAMPLES:
            reasons.append('insufficient comparison samples')
        if reference['excluded'] or reference['observing']:
            reasons.append('baseline observation or evidence pending')
        if result['excluded'] or result['observing']:
            reasons.append('candidate observation or evidence pending')
        if any(result['outcomes'][key] for key in ('serious_defect', 'rollback')) or result['outcomes']['regression'] > 1:
            reasons.append('serious or recurring defect')
        if any(result['outcomes'][key] != n for key in ('final_pass', 'required_checks_pass', 'independent_review')):
            reasons.append('final approval, required checks or independent review failed')
        if _identity(profile) != _identity(baseline):
            for key in good + bad:
                candidate_success = result['outcomes'][key] if key in good else n - result['outcomes'][key]
                baseline_success = reference['outcomes'][key] if key in good else bn - reference['outcomes'][key]
                if _interval(candidate_success, n)[0] < _interval(baseline_success, bn)[1]:
                    reasons.append('quality comparison uncertain: ' + key)
        recommendations.append(dict(profile=profile, baseline=baseline, candidate_stats=result,
                                    baseline_stats=reference, eligible=not reasons,
                                    reasons=reasons, rating=('excellent candidate' if n >= EXCELLENT_SAMPLES
                                                            else 'candidate' if n >= MIN_SAMPLES
                                                            else 'insufficient samples')))
    return recommendations


def recommend(root, project, category, risk, role, checks, baseline, candidates):
    with _database(root) as db:
        return _recommend(db, project, category, risk, role, checks, baseline, candidates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('settings')
    set_parser = commands.add_parser('configure')
    set_parser.add_argument('scope', choices=SCOPES)
    set_parser.add_argument('target')
    set_parser.add_argument('role', choices=ALL_ROLES)
    set_parser.add_argument('mode', choices=('manual', 'auto', 'required', 'clear', 'clear-required'))
    set_parser.add_argument('value', type=json.loads, nargs='?')
    for name in ('choose', 'record', 'report', 'recommend', 'timings', 'followup'):
        command = commands.add_parser(name)
        command.add_argument('arguments', type=json.loads, help='JSON object of function arguments')
    args = parser.parse_args()
    try:
        if args.command == 'settings':
            result = settings(args.root)
        elif args.command == 'configure':
            result = configure(args.root, args.scope, args.target, args.role, args.mode, args.value)
        else:
            function = {'choose': choose, 'record': record_result, 'report': report,
                        'recommend': recommend, 'timings': timings, 'followup': followup}[args.command]
            result = function(args.root, **args.arguments)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, TypeError, KeyError, sqlite3.Error) as exc:
        parser.exit(2, str(exc) + '\n')


if __name__ == '__main__':
    main()

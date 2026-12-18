"""Operator-controlled runtime migration for ordinary, idle OpenRig seats."""
import argparse
import hashlib
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import localrig

RUNTIMES = {
    'codex': ('codex', frozenset(('low', 'medium', 'high', 'xhigh'))),
    'claude-code': ('claude', frozenset(('low', 'medium', 'high'))),
    'agy-plain': ('agy', frozenset()),
    'antigravity': ('agy', frozenset()),
}


def _require(condition, message):
    if not condition:
        raise localrig.Notice(message)


def _recent_model(row, model):
    if not isinstance(model, str) or not model.strip():
        return False
    observation = row.get('modelObservation')
    if not isinstance(observation, list) or len(observation) != 3:
        return False
    try:
        observed = datetime.fromisoformat(observation[2].replace('Z', '+00:00'))
        age = datetime.now(timezone.utc) - observed
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False
    return (observation[0] == model and bool(observation[1])
            and timedelta(0) <= age <= timedelta(hours=24)
            and row.get('model') == model
            and (row.get('identityVerdict') or {}).get('verdict') == 'verified'
            and row.get('sessionStatus') == 'running')


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(raw).hexdigest()


def _args(seat, runtime, model, effort, reason):
    return ('seat', 'set-runtime', seat, '--runtime', runtime,
            '--model', model, '--effort', effort, '--reason', reason)


def preview(seat, runtime, model, effort, reason):
    """Return the exact dry-run plan and a digest binding the current seat."""
    _require(runtime in RUNTIMES, 'Unsupported runtime')
    _require(all(isinstance(value, str) and value.strip() and not value.startswith('-')
                 for value in (seat, model, effort, reason)), 'Explicit seat, model, effort and reason required')
    binary, supported = RUNTIMES[runtime]
    _require(bool(shutil.which(binary)), f'Target executable missing: {binary}')
    _require(effort in supported, f'Unverified effort for {runtime}: {effort}')
    rows = list(localrig.fleet().values())
    matches = [row for row in rows if row.get('canonicalSessionName') == seat]
    _require(len(matches) == 1, 'Use an exact canonical local seat name')
    row = matches[0]
    _require(not row['rigName'].startswith('team-') and row['rigName'] != 'kernel'
             and 'master' not in row['logicalId'].lower(), 'Managed Master/dynamic seat switch blocked')
    _require(row.get('runtime') in RUNTIMES and row.get('runtime') != runtime,
             'Unsupported source or same-runtime switch')
    _require(localrig.free(row) and row.get('intentionallyStopped') is False, 'Seat is not safely idle')
    _require(_recent_model(row, row.get('model')), 'Source observed model unverified')
    _require(any(other.get('runtime') == runtime and _recent_model(other, model)
                 for other in rows), 'Target model lacks recent local runtime observation')
    status = localrig.rig('seat', 'status', seat)
    guard = status.get('typingGuard') or {}
    _require(status.get('current_occupant') == seat and status.get('origin') == 'launched'
             and status.get('runtime') == row['runtime']
             and status.get('rig_id') == row['rigId']
             and status.get('logical_id') == row['logicalId']
             and guard.get('nodeId') and guard.get('pending') is False and guard.get('heldCount') == 0
             and (status.get('nativeInput') or {}).get('unresolved') == []
             and localrig.rig('seat', 'held-messages', seat).get('total') == 0,
             'Seat handover or input state must be resolved')
    _require(not any(seat in (q.get('sourceSession'), q.get('destinationSession'),
                              q.get('returnRoute'), q.get('handedOffTo')) for q in localrig.queue()),
             'Seat has queue references')
    plan = localrig.rig(*_args(seat, runtime, model, effort, reason), '--dry-run')
    settings = plan.get('settings') or {}
    identity = plan.get('seat') or {}
    _require(plan.get('ok') is True and plan.get('dryRun') is True and plan.get('changed') is True
             and plan.get('from') == row['runtime'] and plan.get('to') == runtime
             and identity.get('session') == seat and identity.get('rigId') == row['rigId']
             and identity.get('nodeId') == guard['nodeId']
             and (settings.get('model') or {}).get('value') == model
             and (settings.get('effort') or {}).get('value') == effort
             and not plan.get('warnings') and not plan.get('notRun'),
             'Native dry-run did not verify the exact switch')
    # Bind the source identity and activity as well as every native plan field.
    binding = dict(host=row.get('hostSelfId'), rig=row['rigId'], node=guard['nodeId'],
                   occupant=status['current_occupant'], resume_type=row.get('resumeType'),
                   handover_at=status.get('handover_at'),
                   last_activity=row.get('lastActivity'), model_observation=row['modelObservation'],
                   request=list(_args(seat, runtime, model, effort, reason)), plan=plan)
    return dict(approval=_digest(binding), binding=binding)


def apply(seat, runtime, model, effort, reason, approval):
    """Revalidate the approved preview, then invoke native successor handover once."""
    current = preview(seat, runtime, model, effort, reason)
    _require(current['approval'] == approval, 'Seat or switch plan changed; review a new preview')
    localrig.local_only()
    try:
        raw = localrig.run(localrig.RIG, *_args(seat, runtime, model, effort, reason),
                           '--json', timeout=240)
        result = json.loads(raw)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise localrig.Notice('Switch outcome uncertain; inspect rig seat status before retrying') from exc
    _require(result.get('ok') is True,
             'Native switch reported unsuccessful; inspect rig seat status')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('preview', 'apply'))
    parser.add_argument('seat')
    parser.add_argument('--runtime', required=True, choices=RUNTIMES)
    parser.add_argument('--model', required=True)
    parser.add_argument('--effort', required=True)
    parser.add_argument('--reason', required=True)
    parser.add_argument('--approval')
    args = parser.parse_args()
    fields = (args.seat, args.runtime, args.model, args.effort, args.reason)
    try:
        if args.action == 'apply':
            _require(args.approval, 'Apply requires the approval digest from preview')
            result = apply(*fields, args.approval)
        else:
            result = preview(*fields)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (localrig.Notice, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(2, str(exc) + '\n')


if __name__ == '__main__':
    main()

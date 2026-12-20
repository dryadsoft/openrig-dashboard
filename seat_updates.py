"""Local receipts for operator-initiated Codex seat updates."""
import json
import time

import versions


def directory():
    return versions.ROOT/'seat-updates'


def load():
    path = directory()/'state.json'
    if not path.exists():
        return {'events': []}
    return json.loads(path.read_text())


def record(data, seat, target, reason):
    event = dict(at=time.time(), seat=seat, target=target, reason=reason)
    data['events'] = (data['events']+[event])[-200:]
    # Earlier releases stored retry requests here. New receipts are history only.
    data.pop('pending', None)
    versions.atomic_write(directory()/'state.json', json.dumps(data, ensure_ascii=False)+'\n', 0o600)


def lines():
    result = []
    for entry in reversed(load()['events'][-30:]):
        stamp = time.strftime('%m-%d %H:%M:%S', time.localtime(entry['at']))
        result.append(f"{stamp}  {entry['seat']}  {entry['target']} · {entry['reason']}")
    return result or ['좌석별 적용 기록이 없습니다.']

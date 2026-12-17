"""Search, group, and navigate registered projects in a terminal grid."""

import re
import unicodedata


HANGUL_INITIALS = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ'


def column_count(width):
    if width >= 120:
        return 3
    if width >= 80:
        return 2
    return 1


def normalized(value):
    return unicodedata.normalize('NFC', value).casefold()


def group_key(group):
    parts = re.split(r'(\d+)', normalized(group))
    return (not group, [int(part) if index % 2 else part for index, part in enumerate(parts)], group)


def subsequence(text, term):
    offset = 0
    for character in term:
        match = text.find(character, offset)
        if match == -1:
            return False
        offset = match + 1
    return True


def jamo_initial(character):
    code = ord(character)
    if 0x1100 <= code <= 0x1112:
        return HANGUL_INITIALS[code - 0x1100]
    return character


def hangul_initial(character):
    code = ord(character)
    if 0xAC00 <= code <= 0xD7A3:
        return HANGUL_INITIALS[(code - 0xAC00) // 588]
    return jamo_initial(character)


def match_rank(entry, query, initials):
    label = normalized(entry['label'])
    if label == query:
        return 0
    if label.startswith(query):
        return 1
    if query in label:
        return 2
    if subsequence(label, query):
        return 3
    if initials and subsequence(''.join(map(hangul_initial, label)), initials):
        return 4
    if query in normalized(entry['path']):
        return 5
    return None


def layout(entries, query, width, recent=()):
    """Return (group, cells) rows, using an empty group name for ungrouped entries."""
    visits = {}
    for path in recent:
        visits.setdefault(path, len(visits))

    def order_key(entry):
        return (
            group_key(entry.get('group') or ''),
            entry.get('order', float('inf')),
            visits.get(entry['path'], len(visits)),
        )

    ordered = sorted(entries, key=order_key)
    term = normalized(query.strip())
    if term:
        initials = ''.join(map(jamo_initial, term))
        if not all(character in HANGUL_INITIALS for character in initials):
            initials = ''
        matches = []
        for entry in ordered:
            rank = match_rank(entry, term, initials)
            if rank is not None:
                matches.append((rank, entry))
        matches.sort(key=lambda match: match[0])
        ordered = [entry for _, entry in matches]

    groups = {}
    for entry in ordered:
        groups.setdefault(entry.get('group') or '', []).append(entry)

    columns = column_count(width)
    return [
        (group, cells[start:start + columns])
        for group, cells in groups.items()
        for start in range(0, len(cells), columns)
    ]


def move(rows, path, direction):
    """Move by cell or group and return the selected path, or '' for empty rows."""
    if not rows:
        return ''
    for row, (_, cells) in enumerate(rows):
        for column, entry in enumerate(cells):
            if entry['path'] == path:
                break
        else:
            continue
        break
    else:
        return rows[0][1][0]['path']

    if direction in ('next', 'prev'):
        starts = [index for index, (group, _) in enumerate(rows) if not index or rows[index - 1][0] != group]
        if len(starts) > 1:
            current_group = rows[row][0]
            group_index = next(index for index, start in enumerate(starts) if rows[start][0] == current_group)
            step = 1 if direction == 'next' else -1
            return rows[starts[(group_index + step) % len(starts)]][1][0]['path']
    elif direction in ('left', 'right'):
        target = column + (1 if direction == 'right' else -1)
        if 0 <= target < len(cells):
            return cells[target]['path']
    elif direction in ('up', 'down'):
        target = row + (1 if direction == 'down' else -1)
        if 0 <= target < len(rows):
            target_cells = rows[target][1]
            return target_cells[min(column, len(target_cells) - 1)]['path']
    return path

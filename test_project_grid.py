import unicodedata
import unittest

import project_grid


def entry(label, group='', directory='/projects', **fields):
    return {'path': f'{directory}/{label}', 'label': label, 'group': group, **fields}


def labels(rows):
    return [(group, [cell['label'] for cell in cells]) for group, cells in rows]


class ProjectGridTests(unittest.TestCase):
    def test_width_breakpoints_keep_groups_in_separate_rows(self):
        entries = [entry(label, 'app') for label in ('one', 'two', 'three', 'four')]
        entries.append(entry('five'))
        cases = (
            (79, [1, 1, 1, 1, 1]),
            (80, [2, 2, 1]),
            (119, [2, 2, 1]),
            (120, [3, 1, 1]),
        )
        for width, lengths in cases:
            with self.subTest(width=width):
                rows = project_grid.layout(entries, '', width)
                self.assertEqual([len(cells) for _, cells in rows], lengths)
                self.assertEqual(rows[-1], ('', [entries[-1]]))

    def test_group_order_and_explicit_order_precede_recent_visit_order(self):
        entries = [
            entry('ungrouped'),
            entry('tenth', '팀 10'),
            entry('unspecified', '팀 2'),
            entry('second', '팀 2', order=1),
            entry('first', '팀 2', order=0),
            entry('recent', '팀 2'),
        ]
        recent = [entries[index]['path'] for index in (5, 3, 5)]
        rows = project_grid.layout(entries, '', 120, recent)
        self.assertEqual(labels(rows), [
            ('팀 2', ['first', 'second', 'recent']),
            ('팀 2', ['unspecified']),
            ('팀 10', ['tenth']),
            ('', ['ungrouped']),
        ])

    def test_search_ranks_names_over_paths_and_promotes_best_group(self):
        entries = [
            entry('path-only', 'first', directory='/app'),
            entry('MyApp', 'first'),
            entry('Application', 'second'),
            entry('a-pp', 'second'),
            entry('APP', 'second'),
            entry('Hidden', 'third'),
        ]
        self.assertEqual(labels(project_grid.layout(entries, ' app ', 120)), [
            ('second', ['APP', 'Application', 'a-pp']),
            ('first', ['MyApp', 'path-only']),
        ])

    def test_search_supports_composed_names_and_hangul_initials(self):
        decomposed = unicodedata.normalize('NFD', '한글 검색기')
        entries = [entry('다른 앱'), entry(decomposed), entry('한국 지도')]
        for query in (' 한글 검 ', 'ㅎㄱㄱㅅㄱ', 'ᄒᄀᄀᄉᄀ'):
            with self.subTest(query=query):
                self.assertEqual(labels(project_grid.layout(entries, query, 80)), [('', [decomposed])])
        self.assertEqual(labels(project_grid.layout(entries, '한글 지도', 80)), [])

    def test_move_by_cell_and_clamp_column_in_shorter_rows(self):
        entries = [entry(label, 'app') for label in ('one', 'two', 'three', 'four')]
        entries.extend([entry('five'), entry('six')])
        rows = project_grid.layout(entries, '', 120)
        for source, direction, destination in (
            (0, 'right', 1), (1, 'left', 0), (2, 'right', 2), (2, 'down', 3),
            (3, 'up', 0), (3, 'down', 4), (5, 'down', 5), (4, 'left', 4), (0, 'up', 0),
        ):
            with self.subTest(source=source, direction=direction):
                self.assertEqual(project_grid.move(rows, entries[source]['path'], direction), entries[destination]['path'])

    def test_move_between_group_starts_with_wraparound(self):
        entries = [entry('one', 'a'), entry('two', 'a'), entry('three', 'b'), entry('four')]
        rows = project_grid.layout(entries, '', 70)
        for source, direction, destination in (
            (1, 'next', 2), (1, 'prev', 3), (2, 'prev', 0), (3, 'next', 0),
        ):
            with self.subTest(source=source, direction=direction):
                self.assertEqual(project_grid.move(rows, entries[source]['path'], direction), entries[destination]['path'])

    def test_move_falls_back_to_first_result_and_handles_empty_layout(self):
        project = entry('one')
        rows = project_grid.layout([project], '', 80)
        self.assertEqual(project_grid.move(rows, '/missing', 'down'), project['path'])
        self.assertEqual(project_grid.move([], project['path'], 'up'), '')

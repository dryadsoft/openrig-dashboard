import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import team_lessons as lessons
import team_manager as manager
import team_policy


class Lessons(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = manager.Ledger(self.root/'state')
        self.db = self.store.db
        self.addCleanup(self.db.close)

    def note(self,source='a',advice='Compare the input',role='build',version='v1',topic='Input',ok=True):
        with self.db:
            lessons.remember(self.db,source,'/app',role,topic,advice,version,ok,{})

    def notes(self,role='build',version='v1',project='/app'):
        return lessons.select(self.db,project,role,version,'input')

    def test_scope_version_and_duplicate(self):
        self.note()
        self.note('b','  compare   the input  ')
        self.assertEqual(len(lessons.inventory(self.db)),1)
        self.assertEqual(len(self.notes()),1)
        self.assertFalse(self.notes('review'))
        self.assertFalse(self.notes(version='v2'))
        self.assertFalse(self.notes(project='/other'))
        self.assertEqual(self.db.execute('select count(*) from lesson_events').fetchone()[0],2)

    def test_conflict_expires_and_operator_resolves(self):
        self.note()
        ident = self.notes()[0]['id']
        self.note('other','Never compare the input')
        self.assertFalse(self.notes())
        self.assertEqual({r['status'] for r in lessons.inventory(self.db)},{'conflict'})
        lessons.resolve(self.db,ident,'accept')
        self.assertEqual(len(self.notes()),1)
        self.db.execute('update lessons set confirmed=1')
        self.assertFalse(self.notes())

    def test_relevance_and_prompt_budget(self):
        for i in range(10):
            self.note(str(i),('word '*56)+str(i),topic='input' if i==0 else str(i))
        rows = self.notes()
        self.assertTrue(rows[0]['text'].startswith('input'))
        self.assertLessEqual(sum(len(n['text']) for n in rows),lessons.LIMIT)
        self.assertLessEqual(len(rows),5)

    def test_no_secrets_or_untrusted_scope(self):
        for advice in ('a\nb','Bearer secret','api_key=private','a'*321,[],None):
            self.assertFalse(lessons.proposal('build',dict(lesson=dict(topic='x',advice=advice))))
        self.assertFalse(lessons.proposal('build',dict(lesson=dict(topic='x',advice='hint',scope='global'))))
        self.assertFalse(lessons.recommendations(dict(recommend_lessons='build'),dict(build={})))
        self.assertFalse(lessons.approvals(dict(recommended=dict(build={}),checks=['test'],
            evidence=dict(test=dict(status='FAIL'))),dict(approve_lessons=dict(build='test'))))

    def test_starter_does_not_import_old_routing_or_change_source(self):
        base = self.root/'rigs/starter'
        base.mkdir(parents=True)
        path = base/'LEARNED.md'
        raw = '# Test\napp-factory example\n1. Old routing\n- api_key=private\n'
        path.write_text(raw)
        self.assertEqual(lessons.starter(self.store,self.root,'/app'),1)
        self.assertEqual(lessons.starter(self.store,self.root,'/app'),0)
        self.assertEqual(path.read_text(),raw)
        self.assertFalse(self.notes())
        ident = lessons.inventory(self.db)[0]['id']
        lessons.curate(self.db,ident,'master','proof','Compare the revision',True)
        self.assertEqual(len(self.notes('master',project='/different')),1)
        self.assertFalse(self.notes('lead'))

    def test_replay_old_queues_and_master_proposal(self):
        t = dict(id='job',attempt=1,project='/app',request='test')
        body = team_policy.plan_body(t)
        self.assertNotIn('learned',body)
        self.assertNotIn('lesson',body['instruction'])
        self.assertEqual(lessons.proposal('plan',dict(lesson=dict(topic='Revision',advice='Verify it')))['plan']['scope'],'master')
        self.assertNotEqual(lessons.binding('1',dict(build={'model':'a'})),
                            lessons.binding('1',dict(build={'model':'b'})))

    def test_candidate_is_not_an_instruction(self):
        self.note(ok=False)
        self.assertFalse(self.notes())
        self.assertEqual(lessons.inventory(self.db)[0]['status'],'candidate')
        for role in ('master','lead','qa','review'):
            self.assertEqual(team_policy.permissions(role),dict(sandbox='read-only',approval='never'))

    def test_rejection_is_candidate_and_project_retirement_includes_master(self):
        note = dict(author='build',scope='project',topic='input',advice='Test negative values')
        data = dict(id='a'*16,name='team-'+'a'*16,attempt=1,project='/app',unattended=True,
                    proposals=dict(build=note),recommended=dict(build=note),approved_lessons=dict(build='qa'),
                    frozen='d',result=dict(digest='d'),evidence=dict(qa=dict(status='PASS')),
                    lesson_binding='v1',master_binding='m1',state='evaluation')
        with self.db:
            lessons.archive(self.db,data)
        self.assertFalse(self.notes())
        with self.db:
            lessons.archive(self.db,dict(data,attempt=2,state='archived',observed=None))
        self.assertFalse(self.notes())
        with self.db:
            lessons.archive(self.db,dict(data,attempt=3,state='archived'))
        self.assertTrue(self.notes('master','m1'))
        self.assertFalse(self.notes('master','m2'))
        self.assertTrue(self.notes('qa'))
        lessons.resolve(self.db,self.notes()[0]['id'],'retire')
        self.assertFalse(self.notes('master','m1'))
        self.assertFalse(self.notes())

    def test_markdown_export_protects_user_files_and_symlinks(self):
        self.note()
        base=self.store.root/'learned'
        base.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(ValueError):
            lessons.export(self.store)
        base.unlink()
        lessons.export(self.store)
        file,=base.rglob('LEARNED.md')
        file.write_text('mine')
        with self.assertRaises(ValueError):
            lessons.export(self.store)
        self.assertEqual(file.read_text(),'mine')

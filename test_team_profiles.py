import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

import team_profiles as policy


class TestProfiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = '/project'
        self.profile = policy.defaults()['build']
        self.versioned = dict(self.profile, model_version='m1', runtime_version='r1')
        self.finished = (datetime.now(timezone.utc) - timedelta(days=20)).isoformat()
        self.observed = datetime.now(timezone.utc).isoformat()

    def choose(self):
        return policy.choose(self.root, self.project, 'logic', 'high')

    def result(self, task_id, **changes):
        fields = dict(task_id=task_id, role='build', project=self.project, category='logic',
                      risk='high', checks=['unit'], completed=self.finished,
                      requested=self.versioned, observed=self.versioned,
                      observed_until=self.observed, first_pass=True, final_pass=True,
                      rework=False, omission=False, regression=False, rollback=False,
                      serious_defect=False, required_checks_pass=True, independent_review=True)
        fields.update(changes)
        policy.record_result(self.root, **fields)

    def report(self):
        return policy.report(self.root, self.project, 'logic', 'high', 'build',
                             ['unit'], self.versioned)

    def test_observation_and_timing(self):
        self.result('job')
        policy.followup(self.root,'job','qa evidence',True,False,False,False,'build')
        with self.assertRaises(ValueError):
            policy.followup(self.root,'job','clear',False,False,False,False,'build')
        row=dict(tsCreated='2026-01-01T00:00:00Z',claimedAt='2026-01-01T00:00:02Z',
                 closingTransition={'ts':'2026-01-01T00:00:05Z'},qitemId='q',destinationSession='s')
        for _ in range(2):
            policy.measure(self.root,dict(id='job',attempt=1),'verdict','master',row,dict(verdict='reject'))
        item, = policy.timings(self.root,'job')
        self.assertEqual((item['queue_seconds'],item['work_seconds'],item['verdict']),(2,3,'reject'))

    def test_defaults_and_manual_lock(self):
        self.assertEqual(self.choose()['build']['effort'], 'high')
        policy.configure(self.root, 'template', '', 'build', 'manual', self.profile)
        self.assertEqual(self.choose()['build']['effort'], 'medium')
        self.assertEqual(policy.choose(self.root, self.project, 'ui', 'low')['qa']['model'],
                         'gpt-6.1-terra')
        self.assertEqual(self.choose()['build'], self.profile)

    def test_fill_missing_model_version_preserves_runtime_evidence(self):
        self.result('partial',observed=dict(self.versioned,model_version=None))
        self.result('partial')
        self.assertEqual(self.report()['samples'],1)
        for change in (dict(runtime_version='r2'),dict(model_version='m2'),dict(effort='high')):
            with self.assertRaises(ValueError):
                self.result('partial',observed=dict(self.versioned,**change))

    def test_project_requirement_conflicts_with_lock(self):
        policy.configure(self.root, 'template', '', 'build', 'manual', self.profile)
        required = dict(self.profile, effort='high')
        policy.configure(self.root, 'project', self.project, 'build', 'required', required)
        with self.assertRaises(policy.ProfileBlocked):
            self.choose()

    def test_distinct_tasks_and_no_attempt_inflation(self):
        self.result('a', first_pass=False, rework=True)
        self.result('a', first_pass=False, rework=True)
        with self.assertRaises(ValueError):
            self.result('a', first_pass=True)
        report = self.report()
        self.assertEqual(report['samples'], 1)
        self.assertEqual(report['outcomes']['first_pass'], 0)
        self.assertEqual(report['outcomes']['final_pass'], 1)
        self.assertIsNone(report['metrics']['cost']['total'])

    def test_missing_observation_and_immature_results(self):
        self.result('a', observed=None)
        self.result('b', observed_until=self.finished)
        report = self.report()
        self.assertEqual(report['samples'], 0)
        self.assertEqual(report['total'], 2)
        self.assertEqual(report['observing'], 1)
        self.assertEqual(sum(report['excluded'].values()), 1)

    def test_auto_requires_evidence_and_readiness(self):
        value = dict(baseline=self.versioned, candidates=[self.versioned],
                     ready_until=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat())
        policy.configure(self.root, 'project', self.project, 'build', 'auto', value)
        with self.assertRaises(policy.ProfileBlocked):
            policy.choose(self.root, self.project, 'logic', 'high', checks=['unit'])
        for index in range(50):
            self.result(str(index))
        chosen = policy.choose(self.root, self.project, 'logic', 'high', checks=['unit'])
        self.assertEqual(chosen['build'], self.versioned)
        self.result('0', serious_defect=True)
        with self.assertRaises(policy.ProfileBlocked):
            policy.choose(self.root, self.project, 'logic', 'high', checks=['unit'])
        with self.assertRaises(ValueError):
            self.result('0', serious_defect=False)

    def test_team_comparison_does_not_mix_versions_or_roles(self):
        team = {role:self.versioned for role in policy.ROLES}
        other = dict(team,build=dict(self.versioned,runtime='agy-managed',model_version='m2'))
        for key,profile in [('base',team),('other',other),('unknown',None)]:
            self.result(key,role='team',requested=team,observed=profile)
        self.result('solo')
        task = dict(id='base',project=self.project,category='logic',risk='high',checks=['unit'])
        result = policy.compare_teams(self.root,task)
        self.assertEqual(result['unversioned'],1)
        self.assertEqual(sorted(row['samples'] for row in result['teams']),[1,1])
        self.assertIn('추천 보류',[row['status'] for row in result['teams']])

    def test_separate_review_and_build_evidence(self):
        self.result('same', role='review')
        self.assertEqual(self.report()['total'], 0)


if __name__ == '__main__':
    unittest.main()

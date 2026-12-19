import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import localrig
import team_workspace
import team_validation as v
from test_team_workspace import repository, git


class Validation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.source = repository(self.base/'source')
        (self.source/'.gitignore').write_text('node_modules/\n')
        (self.source/'package.json').write_text('{"workspaces":["packages/*"]}')
        (self.source/'packages/demo').mkdir(parents=True)
        (self.source/'packages/demo/package.json').write_text('{"name":"demo"}')
        git(self.source,'add','.')
        git(self.source,'commit','-m','workspace')
        self.root = team_workspace.prepare(self.base/'jobs','demo',self.source)
        self.digest = team_workspace.digest(self.root)
        deps = self.source/'node_modules'
        deps.mkdir()
        (deps/'tool').write_text('original')
        (deps/'demo').symlink_to('../packages/demo')

    def test_copy_rebinds_workspace_and_keeps_frozen_candidate(self):
        result = v.prepare(self.root,self.digest)
        self.assertEqual(result['workspace_links'],1)
        self.assertEqual((self.root/'node_modules/demo').resolve(),self.root/'packages/demo')
        (self.root/'node_modules/tool').write_text('local')
        self.assertEqual((self.source/'node_modules/tool').read_text(),'original')
        self.assertEqual(team_workspace.digest(self.root),self.digest)
        with self.assertRaises(localrig.Notice):
            v.prepare(self.root,self.digest)

    def test_link_escape_and_changed_candidate_block(self):
        (self.source/'node_modules/bad').symlink_to('../../other')
        with self.assertRaises(localrig.Notice):
            v.prepare(self.root,self.digest)
        self.assertFalse((self.root/'node_modules').exists())
        (self.root/'tracked').write_text('drift')
        with self.assertRaises(localrig.Notice):
            v.prepare(self.root,self.digest)

    def test_failures_are_not_promoted(self):
        run = 'RUN-20261219-AAAAAAAA'
        record = self.root/'.production-loop/runs'/run/'verification.json'
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps(dict(run_id=run,checks_status='failed',results=[
            dict(command='yarn typecheck:engine',status='failed')])))
        self.assertEqual(v.failed_commands(self.root,run),['yarn typecheck:engine'])
        task = dict(frozen=self.digest,feedback=run,evidence={
            'review':dict(status='BLOCKED',cause='environment'),
            'qa':dict(status='BLOCKED',cause='environment'),
            'Production Loop gate':dict(status='FAIL')})
        (self.root/'node_modules').mkdir()
        task['frozen'] = self.digest = team_workspace.digest(self.root)
        proof = dict(run=run,digest=self.digest,checks=[
            dict(command='yarn typecheck:engine',exit=1,sha256='0'*64)])
        with self.assertRaises(localrig.Notice):
            v.validate_recovery(task,self.root,proof)
        proof['checks'][0]['exit'] = 0
        v.validate_recovery(task,self.root,proof)
        task.update(error='3회 반려 · 자동 재시도 중단',attempt=3,route='team',unattended=True,
                    state='interrupted',phase='verdict',id='task',version=2,validation='running',checks=['qa'])
        self.assertEqual(v.recovery_run(task),run)
        from types import SimpleNamespace
        from unittest.mock import Mock
        store = Mock()
        store.cwd.return_value = self.root
        store.get.return_value = task
        opts = SimpleNamespace(run=run,worker=2,ios=None,android=None,resume=True)
        with patch('team_validation.run_check',return_value=proof['checks'][0]),patch('team_manager.Manager') as manager:
            v.verify(store,task,opts)
            manager.return_value.resume_verified_environment.assert_called_once()
        task['evidence']['test'] = dict(status='FAIL')
        self.assertIsNone(v.recovery_run(task))
        with self.assertRaises(localrig.Notice):
            v.validate_recovery(task,self.root,proof)

    def test_only_explicit_checks_and_virtual_targets(self):
        with patch('subprocess.Popen') as proc:
            for command in ('yarn install','node --test ../bad.test.js','yarn typecheck:engine; whoami'):
                with self.assertRaises(localrig.Notice):
                    v.run_check(self.root,command)
            with self.assertRaises(localrig.Notice):
                v.ios_target('booted')
            with self.assertRaises(localrig.Notice):
                v.android_target('Pixel',5555)
            proc.assert_not_called()

    def test_device_build_requires_artifact_recheck(self):
        from types import SimpleNamespace
        script = Path('scripts/production-loop/openrig-qa.js')
        for base in (self.root,self.source):
            (base/script).parent.mkdir(parents=True)
            (base/script).write_text('example')
        git(self.source,'add',str(script))
        git(self.source,'commit','-m','helper')
        app = self.root/'apps/example'
        (app/'.git').mkdir(parents=True)
        artifact = app/'android/app/build/output.apk'
        artifact.parent.mkdir(parents=True)
        artifact.write_bytes(b'example')
        def result(action):
            data = dict(app='example',platform='android',target='emulator-5586',
                        action=action,port=8100,artifact=str(artifact),device_verified=False)
            return SimpleNamespace(returncode=0,stderr='',stdout=json.dumps(data))
        args = (self.root,self.source,'example','android','emulator-5586')
        with patch('subprocess.check_output',return_value=b'example'),patch('subprocess.run') as run:
            run.side_effect = [result(k) for k in ('build-required','built','reuse')]
            self.assertFalse(v.debug_build(*args)['device_verified'])
            self.assertEqual(['--build' in c.args[0] for c in run.call_args_list],[False,True,False])
            run.side_effect = [result('reuse'),result('build-required')]
            with self.assertRaises(localrig.Notice):
                v.debug_build(*args)
            with self.assertRaises(localrig.Notice):
                v.debug_build(*args[:-1],'physical')
            (self.root/script).write_text('modified')
            with self.assertRaises(localrig.Notice):
                v.debug_build(*args)

    def test_formal_recovery_is_bounded_and_preserves_failures(self):
        gate = 'Production Loop checks'
        block = dict(status='BLOCKED',cause='environment')
        t = dict(route='team',unattended=True,profiles={'build':{'runtime':'codex'}},
                 frozen='hash',qa_retry=dict(round=1),evidence={
                     'qa':block,'review':block,gate:dict(status='FAIL',proof='RUN-1 failed')})
        self.assertFalse(v.formal_block(t))
        t['qa_retry']['host_recheck'] = dict(digest='hash',run='RUN-1')
        self.assertTrue(v.formal_block(t))
        t['evidence']['test'] = dict(status='FAIL',proof='assertion')
        self.assertFalse(v.formal_block(t))
        del t['evidence']['test']
        t['verification_round'] = 2
        self.assertFalse(v.formal_block(t))

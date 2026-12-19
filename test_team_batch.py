import unittest
from unittest.mock import patch

import team_batch as batch
import team_delivery as delivery
import test_team_delivery as fixtures

REQUEST = '변경된파일 모두 commit push 진행해'


class Batch(unittest.TestCase):
    restart = fixtures.Delivery.restart
    setup_task = fixtures.Delivery.setup_task
    current = fixtures.Delivery.current
    answer = fixtures.Delivery.answer
    git = fixtures.Delivery.git

    def setUp(self):
        fixtures.Delivery.setUp(self)
        self.git('reset','-q','HEAD','--','item')

    def child(self):
        self.git('restore','item')
        remote = self.root/'child.git'
        self.git('clone','--bare',str(self.project),str(remote))
        self.git('-c','protocol.file.allow=always','submodule','add',str(remote),'apps/child')
        self.git('commit','-qm','Add child')
        self.git('push','origin','HEAD')
        for field,value in [('name','test'),('email','test@example.org')]:
            self.git('-C','apps/child','config','user.'+field,value)
        (self.project/'apps/child/item').write_text('child change\n')
        (self.project/'item').write_text('root change\n')
        return remote

    def proposal(self):
        spec = self.current()['delivery']
        groups = [dict(repo=r['path'],files=[name],subject='Update '+name)
                  for r in spec['repos'] for name in [*r['files'],*r['links']]]
        return dict(digest=spec['digest'],groups=groups,
                    checks={k:dict(status='PASS',proof='observed '+k) for k in spec['checks']})

    def review(self):
        self.setup_task(REQUEST)
        self.answer('plan',**self.proposal())
        task = self.current()
        self.assertEqual(task['state'],'git_review')
        return task

    def test_exact_request_and_negations(self):
        for text in (REQUEST,'변경된 파일 전부 커밋하고 푸시해줘','모두 커밋 후 푸시 진행해',
                     'commit push all changes','변경사항 전체 커밋 푸쉬 부탁해'):
            self.assertEqual(delivery.intent(text),'all-commit-push',text)
        for text in ('커밋 푸시 방법','전체 커밋 하지마','push?','모두 커밋 푸시 배포','커밋 후 푸시 금지'):
            self.assertIsNone(delivery.intent(text))
        self.assertEqual(delivery.intent('모두 커밋해줘'),'all-commit')
        self.assertEqual(delivery.intent('commit push'),'commit-push')

    def test_typo_suggestion_waits_for_conversation_then_runs(self):
        import team_panel
        from unittest.mock import Mock
        self.setup_task('변겻된파일 모두 commit push 진행해')
        self.answer('plan',route='git',action='all-commit-push')
        ui,win = Mock(),Mock()
        ui.ask.return_value = None
        team_panel.pending_dialog(ui,win,self.store)
        self.assertEqual(self.current()['state'],'git_proposed')
        self.assertIn('전체 커밋·푸시',ui.ask.call_args.args[1])
        ui.ask.return_value = True
        team_panel.respond(ui,win,self.store,self.current())
        self.manager.tick()
        self.answer('plan',**self.proposal())
        self.assertEqual(self.current()['state'],'archived')
        self.assertEqual(self.git('rev-parse','@{u}'),self.current()['frozen'])

    def test_preapproved_two_repos(self):
        self.child()
        scope = delivery.inspect_scope(str(self.project),'all-commit-push')
        self.setup_task(REQUEST,approved=scope)
        self.answer('plan',**self.proposal())
        self.manager.tick()
        self.assertEqual(self.current()['state'],'archived')
        self.assertEqual(self.git('rev-parse','HEAD:apps/child'),self.git('-C','apps/child','rev-parse','@{u}'))
        self.assertEqual(self.git('rev-parse','@{u}'),self.current()['frozen'])

    def test_failed_review_revokes_consent(self):
        self.setup_task(REQUEST,approved=delivery.inspect_scope(str(self.project),'all-commit-push'))
        review = self.proposal()
        review['checks']['tests']['status'] = 'FAIL'
        with self.assertRaisesRegex(AssertionError,'미통과'):
            self.answer('plan',**review)
        self.manager.tick()
        self.assertEqual(self.current()['state'],'git_check')
        self.assertIsNone(self.current()['git_consent'])
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_preapproved_drift(self):
        self.setup_task(REQUEST,approved=delivery.inspect_scope(str(self.project),'all-commit-push'))
        (self.project/'new').write_text('after approval')
        with self.assertRaisesRegex(AssertionError,'변경'):
            self.answer('plan',**self.proposal())
        self.assertEqual(self.current()['state'],'git_check')
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_two_repos_grouped_push(self):
        self.child()
        task = self.review()
        self.assertEqual(self.git('diff','--cached','--name-only'),'')
        self.assertIn('apps/child',delivery.preview(task))
        done = delivery.execute(self.store,task)
        self.assertEqual(done['state'],'archived',done.get('error'))
        self.assertEqual(self.git('status','--porcelain'),'')
        child = self.git('-C','apps/child','rev-parse','@{u}')
        self.assertEqual(self.git('rev-parse','HEAD:apps/child'),child)
        self.assertEqual(self.git('rev-parse','@{u}'),done['frozen'])
        self.assertEqual(self.git('rev-list','--count',task['delivery']['repos'][-1]['head']+'..HEAD'),'3')
        self.assertTrue(done['progress'][1].startswith('apps/child push'))
        self.assertTrue(done['progress'][2].startswith('. commit'))

    def test_rejected_child_never_updates_parent(self):
        remote = self.child()
        hook = remote/'hooks/pre-receive'
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        before = self.git('rev-parse','HEAD')
        done = delivery.execute(self.store,self.review())
        self.assertEqual(done['state'],'git_check')
        self.assertEqual(self.git('rev-parse','HEAD'),before)
        self.assertEqual(len(done['progress']),1)
        child_head = self.git('-C','apps/child','rev-parse','HEAD')
        hook.unlink()
        self.assertIn('커밋 반복 안 함',delivery.preview(done))
        resumed = delivery.execute(self.store,done)
        self.assertEqual(resumed['state'],'archived',resumed.get('error'))
        self.assertEqual(self.git('rev-parse','HEAD:apps/child'),child_head)
        self.assertEqual(self.git('-C','apps/child','rev-parse','@{u}'),child_head)
        self.assertEqual(self.git('diff','--cached','--name-only'),'')

    def test_changed_after_review(self):
        task = self.review()
        (self.project/'unrelated').write_text('different content')
        with self.assertRaises(ValueError):
            delivery.execute(self.store,task)
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_partial_staging_and_secrets(self):
        self.git('add','item')
        (self.project/'item').write_text('extra changes')
        with self.assertRaisesRegex(ValueError,'부분'):
            delivery.snapshot(str(self.project),'all-commit')
        self.git('add','item')
        (self.project/'.env.local').write_text('test')
        with self.assertRaisesRegex(ValueError,'민감'):
            delivery.snapshot(str(self.project),'all-commit')

    def test_no_dropped_files_or_failed_checks(self):
        (self.project/'AGENTS.md').write_text('scope:audit quality:delivery')
        self.setup_task(REQUEST)
        spec = self.current()['delivery']
        for change in ('missing','duplicate','failed','gate','outside'):
            result = self.proposal()
            if change=='missing':
                result['groups'].pop()
            elif change=='duplicate':
                result['groups'].append(result['groups'][0])
            elif change=='failed':
                result['checks']['tests']['status']='BLOCKED'
            elif change=='gate':
                del result['checks']['quality:delivery']
            else:
                result['groups'][0]['files']=['../other']
            with self.assertRaises(ValueError):
                batch.validate(spec,result)

    def test_retry_existing_blocked_task_keeps_id(self):
        with patch.object(delivery,'intent',return_value=None):
            self.setup_task(REQUEST)
        original = self.current()
        task = self.store.save(original,'wait',error='blocked')
        retry = delivery.retry(self.store,task)
        self.assertEqual(retry['id'],original['id'])
        self.assertEqual(retry['attempt'],2)
        self.manager.tick()
        self.assertIn('qitem-'+task['id']+'-2-plan',self.jobs)
        self.answer('plan',**self.proposal())
        self.assertEqual(self.current()['state'],'git_review')
        self.assertEqual(self.git('rev-parse','HEAD'),self.old)

    def test_model_suggestion_requires_scope_confirmation(self):
        self.setup_task('오늘 바꾼 내용 전부 커밋 후 푸시 부탁할게')
        self.answer('plan',route='git',action='all-commit-push')
        task = self.current()
        self.assertEqual(task['state'],'git_proposed')
        self.assertIsNone(task['delivery'])
        self.assertEqual(delivery.retry(self.store,task)['delivery']['action'],'all-commit-push')

    def test_commit_only_and_delete(self):
        (self.project/'item').unlink()
        self.setup_task('변경된 파일 모두 커밋해줘')
        self.answer('plan',**self.proposal())
        done = delivery.execute(self.store,self.current())
        self.assertEqual(done['state'],'archived',done['error'])
        self.assertEqual(self.git('rev-parse','@{u}'),self.old)
        self.assertEqual(self.git('status','--porcelain'),'')

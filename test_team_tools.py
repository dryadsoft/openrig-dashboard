import hashlib
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

import localrig
import project_mcp
import team_panel
import team_tools as tools
import test_team_routes as fixture


class ToolTests(unittest.TestCase):
    restart = fixture.Routing.restart
    setup_task = fixture.Routing.setup_task
    current = fixture.Routing.current
    answer = fixture.Routing.answer

    def setUp(self):
        fixture.Routing.setUp(self)
        for name in ('one.md','two.md'):
            (self.project/name).write_text(name)
        self.skill = self.project/'.agents/skills/demo/SKILL.md'
        self.skill.parent.mkdir(parents=True)
        self.skill.write_text('Use unit tests')
        for args in (['add','.'],['-c','user.name=demo','-c','user.email=demo@example.org','commit','-qm','fixture']):
            subprocess.run(['git',*args],cwd=self.project,check=True)
        self.request = '[move one.md docs/one.md] [delete two.md] [skill demo] [run python3 check.py] test'
        self.ui = Mock()

    def reply(self,value):
        self.ui.ask.return_value = value
        with patch('localrig.local_only'):
            team_panel.respond(self.ui,None,self.store,self.current())
        self.assertEqual(self.ui.ask.call_args.kwargs['mode'],'conversation')

    def test_requires_explicit_conversation(self):
        self.setup_task(self.request)
        self.assertEqual(self.current()['state'],'tool_review')
        self.assertFalse(self.jobs)
        self.reply(None)
        self.assertEqual(self.current()['state'],'tool_review')
        self.reply(False)
        self.assertEqual(self.current()['state'],'cancelled')
        self.assertTrue((self.project/'one.md').exists())

    def test_changed_skill_invalidates_consent(self):
        self.setup_task(self.request)
        self.skill.write_text('replaced')
        with self.assertRaises(ValueError):
            self.reply(True)
        self.assertFalse(self.jobs)

    def test_isolated_preparation(self):
        from pathlib import Path
        self.setup_task(self.request)
        self.reply(True)
        self.manager.tick()
        self.answer('plan',route='team',category='logic',risk='low',criteria='content',checks=['unit'],resources=[])
        self.manager.tick()
        current = self.current()
        self.assertTrue(current['ops_prepared'])
        cwd = Path(current['cwd'])
        self.assertEqual((cwd/'docs/one.md').read_text(),'one.md')
        self.assertTrue((self.project/'two.md').exists())
        self.assertFalse((cwd/'two.md').exists())
        (cwd/'two.md').write_text('recreated')
        with self.assertRaises(localrig.Notice):
            tools.execute(cwd,current['operations'])

    def test_scope_rejection(self):
        for op in ('move one.md ../bad.md','move one.md two.md','run unknown a','delete AGENTS.md',
                   'skill ../bad','android-app -s bad','ios-app booted a.b','run ios-compile ../bad.c'):
            with self.subTest(op=op),self.assertRaises(localrig.Notice):
                tools.parse(self.project,'['+op+'] example')
        (self.project/'one.md').write_text('edited')
        with self.assertRaises(localrig.Notice):
            tools.parse(self.project,self.request)

    def test_read_only_rpc(self):
        call = lambda tool,**kw: project_mcp.rpc(self.project,dict(id=1,method='tools/call',params=dict(name=tool,arguments=kw)))
        (self.project/'alias.md').symlink_to(self.project/'one.md')
        for path in ('alias.md','../one.md','.env'):
            self.assertIn('error',call('read_source',path=path))
        self.assertIn('error',call('write'))
        self.assertIn('result',call('read_skill',name='demo'))
        self.assertIn('result',call('project_files',offset=0))
        result = call('read_source',path='one.md',offset=1)
        self.assertEqual(json.loads(result['result']['content'][0]['text'])['text'],'ne.md')
        self.assertIsNone(project_mcp.rpc(self.project,dict(method='notifications/initialized')))

    def test_segment_coverage_and_failure(self):
        patch_text = '한글\n'*70000
        seen = []
        def assess(i,n,part):
            seen.append(part)
            return dict(status='PASS',summary='ok')
        result = tools.segment(patch_text,assess)
        self.assertEqual(''.join(seen),patch_text)
        self.assertEqual(result['sha256'],hashlib.sha256(patch_text.encode()).hexdigest())
        with self.assertRaises(localrig.Notice):
            tools.segment(patch_text,lambda *args:dict(status='BLOCKED'))

    def test_project_check_is_pinned_and_disposable(self):
        path = self.project/'scripts/openrig/verify.sh'
        path.parent.mkdir(parents=True)
        path.write_text('echo isolated > item\n')
        for args in (['add','.'],['-c','user.name=test','-c','user.email=test@example.org','commit','-qm','check']):
            subprocess.run(['git',*args],cwd=self.project,check=True)
        ops = tools.parse(self.project,'[check verify] test')
        self.assertIn('sh scripts/openrig/verify.sh',tools.describe(ops))
        import sys
        from pathlib import Path
        if sys.platform=='darwin' or Path('/usr/bin/bwrap').is_file():
            self.assertIn('exit 0',tools.execute(self.project,ops)[0])
            self.assertEqual((self.project/'item').read_text(),'initial')
        path.write_text('exit 1')
        with self.assertRaisesRegex(localrig.Notice,'스크립트 변경'):
            tools.execute(self.project,ops)
        with self.assertRaises(localrig.Notice):
            tools.parse(self.project,'[check verify] test')
        with self.assertRaises(localrig.Notice):
            tools.parse(self.project,'[check ../verify] test')

    def test_device_must_match(self):
        op = tools.parse(self.project,'[android-app emulator-5554 com.example.app] check')[0]
        with patch('project_extras.subprocess.run',return_value=Mock(returncode=0,stdout='')) as run:
            with self.assertRaises(localrig.Notice):
                tools.execute(self.project,[op])[0]
            self.assertEqual(run.call_args.args[0],['adb','-s','emulator-5554','shell','pm','path','com.example.app'])
            run.return_value.stdout = 'package:/data/demo.apk\n'
            self.assertIn('설치 확인만',tools.execute(self.project,[op])[0])

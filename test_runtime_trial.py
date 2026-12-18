import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import runtime_trial as rt
import team_policy
import team_profiles


class TrialTests(unittest.TestCase):
    def test_real_home_refused(self):
        with tempfile.TemporaryDirectory() as home,patch.object(Path,'home',return_value=Path(home)):
            with self.assertRaisesRegex(ValueError,'격리'):
                rt.exercise('1.2.3')

    def test_log_contract(self):
        with tempfile.TemporaryDirectory() as home,patch.object(Path,'home',return_value=Path(home)), \
                patch('fleet_codex.actual',return_value='1.2.3'),patch('team_policy.verify_launch'):
            logs = Path(home)/'.codex/sessions'
            logs.mkdir(parents=True)
            profiles = dict(team_profiles.defaults(),master=team_profiles.defaults()['lead'])
            rows = []
            for role,p in profiles.items():
                data = dict(model=p['model'],effort=p['effort'],approval_policy='never',
                            sandbox_policy=dict(type=team_policy.permissions(role)['sandbox']))
                log = logs/(role+'.jsonl')
                log.write_text(json.dumps(dict(type='turn_context',payload=data))+'\n')
                rows.append(dict(logicalId='dev.'+role,resumeToken=role))
            self.assertEqual(set(rt.audit(rows,profiles,'1.2.3')),set(profiles))
            with self.assertRaisesRegex(ValueError,'버전'):
                rt.audit(rows,profiles,'1.2.4')
            log.write_text(log.read_text()+json.dumps(dict(type='event_msg',payload=dict(type='approval'))))
            with self.assertRaisesRegex(ValueError,'권한'):
                rt.audit(rows,profiles,'1.2.3')

    def test_late_shell_cleanup_retries(self):
        import errno
        import shutil
        remove = shutil.rmtree
        calls = []
        def delayed(home):
            calls.append(home)
            if len(calls)==1:
                raise OSError(errno.ENOTEMPTY,'late history')
            remove(home)
        with patch.object(rt.shutil,'rmtree',side_effect=delayed),patch.object(rt.time,'sleep'):
            with rt.temporary_home() as home:
                self.assertEqual(home.parent,rt.trial_parent())
                self.assertEqual((home/'.zshrc').read_bytes(),b'')
                (home/'.zsh_history').touch()
        self.assertFalse(home.exists())
        self.assertEqual(len(calls),2)

    def test_persist_only_failure_phase(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp,patch.object(rt.subprocess,'run',
                side_effect=subprocess.CalledProcessError(1,['fake'])):
            home = Path(tmp)
            for raw,expected in [('restore','restore'),('private data','unknown')]:
                (home/'stage').write_text(raw)
                with self.assertRaises(rt.TrialFailure) as exc:
                    rt.run_exercise(home,'1.2.3',{})
                self.assertEqual(str(exc.exception),expected)

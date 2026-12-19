import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import team_activity as activity


class Activity(unittest.TestCase):
    def test_bounded_log_ignores_noise_and_out_of_phase_events(self):
        token = '01a28e18-4000-7000-8000-000000000000'
        def event(at, kind):
            stamp = datetime.datetime.fromtimestamp(at,datetime.timezone.utc).isoformat()
            return json.dumps(dict(timestamp=stamp,type='response_item',payload=dict(type=kind)))+'\n'
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            folder = base/datetime.datetime.fromtimestamp(0x01a28e184000/1000).strftime('%Y/%m/%d')
            folder.mkdir(parents=True)
            path = folder/('rollout-demo-'+token+'.jsonl')
            path.write_text(event(1050,'function_call')+'x'*140000+'\n'+event(1060,'custom_tool_call_output')
                            +event(1070,'reasoning')+event(4000,'function_call')+'{"call":')
            self.assertEqual(activity.last_tool(token,1000,1100,base),1060)
            self.assertIsNone(activity.last_tool(token,1061,1100,base))
            self.assertIsNone(activity.last_tool('../*',0,1100,base))
            path.write_text(event(1050,'function_call')+'x'*140000)
            self.assertIsNone(activity.last_tool(token,1000,1100,base))

    def test_test_runner_ancestry_excludes_other_seat_and_helpers(self):
        processes = """10 1 codex
11 10 node_repl
12 11 /usr/bin/python3 -m unittest discover
20 1 codex
21 20 node /tmp/test-helper.js
22 20 /bin/sh -c echo pytest
30 1 codex
31 30 node /tmp/jest/bin/jest.js"""
        with patch('localrig.run',return_value=processes):
            self.assertEqual(activity.testing_parents(),{10,11,12,30,31})

    def test_only_verified_assigned_role(self):
        t = dict(name='team',phase='build',members={'build':'worker'})
        r = dict(rigName='team',canonicalSessionName='worker',sessionStatus='running',
                 identityVerdict=dict(verdict='verified',evidence=dict(observedPid=10)))
        for row in (dict(r,rigName='other'),dict(r,canonicalSessionName='other'),dict(r,identityVerdict={})):
            self.assertEqual(activity.observe(t,{'build':row,'review':r},0,10,lambda:{10}),(None,False))
        self.assertEqual(activity.observe(t,{'build':r},0,10,lambda:{10}),(None,True))

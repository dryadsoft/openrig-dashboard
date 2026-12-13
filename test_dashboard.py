import unittest, os
from unittest.mock import patch
import dashboard as d
import localrig as p

class Tests(unittest.TestCase):
    def setUp(self):
        self.rows={('starter',n):dict(rigId='abc',sessionStatus='running',
            startupStatus='ready',canonicalSessionName=n.replace('.','-')+'@starter')
            for n in ['dev.build','dev.qa','dev.review','dev.agy','orch.lead']}
        with patch.object(p,'fleet',return_value=self.rows),patch.object(p,'load_roles',return_value={}),patch.object(p,'queue',return_value=[]),patch.object(d,'resources',return_value={}):
            d.snapshot()

    def test_local(self):
        with patch.object(p,'rig',return_value=[dict(id='other',selected=True)]):
            with self.assertRaises(p.Notice): p.fleet()

    def test_topology(self):
        self.assertEqual(len(d.keys),5)
        self.assertEqual(d.keys[0],('starter','orch.lead'))
        self.assertEqual(p.target(d.keys[-1],d.leaders),d.keys[0])
        with self.assertRaises(p.Notice): d.worker(d.keys[0])
        with self.assertRaises(p.Notice): p.target(d.keys[-1],set())
        with self.assertRaises(p.Notice): p.target(d.keys[-1],{d.keys[0],d.keys[1]})
        self.assertEqual(p.discover(self.rows,{'starter':['dev.qa']})[1],{('starter','dev.qa')})
        self.assertEqual(d.clip('가나다',5),'가나')

    def test_mac(self):
        output='1 0 10 0.0\n21 1 2048 2.5\n22 21 1024 3.0\n23 22 1024 4.0\n'
        with patch.object(d.sys,'platform','darwin'),patch.object(p,'run',side_effect=['orch-lead@starter 21',output]):
            self.assertEqual(d.resources(),{'orch-lead@starter':(4,9.5)})

    def test_assign(self):
        with patch.dict(os.environ,{'OPENRIG_SESSION_NAME':''}),patch.object(d,'verified',return_value=self.rows[d.keys[0]]),patch.object(d.subprocess,'run') as call:
            d.assign(d.keys[0],'시장 조사 $(echo test)','dashboard-test')
            self.assertIn('orch-lead@starter',call.call_args.args[0])
            self.assertEqual(call.call_args.kwargs['input'],'시장 조사 $(echo test)')
            with self.assertRaises(d.Notice): d.assign(d.keys[1],'bad','test')
            self.assertEqual(call.call_count,1)

    def test_busy(self):
        with patch.object(d,'verified',return_value={'lifecycleState':'running','sessionStatus':'running','startupStatus':'ready','activity':'working'}):
            with self.assertRaises(d.Notice): d.can_stop(d.keys[1])

    def test_empty(self):
        with patch.object(p,'fleet',return_value={}),patch.object(p,'load_roles',return_value={}),patch.object(p,'queue',return_value=[]),patch.object(d,'resources',return_value={}):
            self.assertEqual(d.snapshot(),({},[],{}))
            self.assertFalse(d.keys)

if __name__=='__main__': unittest.main()

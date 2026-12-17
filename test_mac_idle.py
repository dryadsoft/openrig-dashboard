from contextlib import redirect_stdout
from io import StringIO
import unittest
from unittest.mock import patch, Mock
from tempfile import TemporaryDirectory
from pathlib import Path
import json
import mac_idle as m

class Test(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.path=self.root/'dev-qa@demo.json'
        self.item=dict(sourceSession='orch-lead@demo',destinationSession='dev-qa@demo',
                       state='done',closureReason='no-follow-on',tags=['on-demand'],
                       qitemId='qitem-123-abc',tsUpdated='2026-01-01T00:00:00Z',tsCreated='2026-01-01T00:00:00Z')
        self.clock=1767225600
        def fake(*args):
            if args[:2]==('queue','show'):
                return {'closingTransition':dict(actorSession='dev-qa@demo',ts=self.item['tsUpdated'])}
            if args[:2]==('seat','stop'):
                self.stops.append(args[2])
                return {'ok':True}
            raise AssertionError(args)
        self.stops=[]
        self.guard=Mock(return_value=({},[['id'],1]))
        self.snap=Mock(return_value='snapshot')
        p=patch.multiple(m,ROOT=self.root,guard=self.guard,snapshot=self.snap,
                         rig=fake,identity=lambda x:['id'],nodes=lambda team:{'dev-qa@demo':{'intentionallyStopped':True}})
        p.start()
        self.addCleanup(p.stop)
    def advance(self,n):
        with patch.object(m.time,'time',return_value=self.clock+n):
            m.manage(self.item)
    def phase(self):
        return json.loads(self.path.read_text())['phase']
    def test_stop(self):
        for n in range(0,900,30):self.advance(n)
        self.advance(899)
        self.assertFalse(self.stops)
        self.advance(900)
        self.advance(901)
        self.assertEqual(self.stops,['dev-qa@demo'])
        self.assertEqual(self.phase(),'stopped')
    def test_activity(self):
        self.advance(0)
        self.guard.return_value=({},[['id'],2])
        with self.assertRaises(ValueError):self.advance(30)
        self.assertEqual(self.phase(),'cancelled')
    def test_followup(self):
        self.advance(0)
        self.item['state']='pending'
        self.advance(30)
        self.assertEqual(self.phase(),'awake')
    def test_gap(self):
        self.advance(0)
        with self.assertRaises(ValueError):self.advance(901)
        self.assertEqual(self.phase(),'cancelled')
    def test_snapshot_failure(self):
        for n in range(0,900,60):self.advance(n)
        self.snap.side_effect=ValueError('no history')
        with self.assertRaises(ValueError):self.advance(900)
        self.assertFalse(self.stops)
    def test_race(self):
        for n in range(0,900,60):self.advance(n)
        self.guard.side_effect=[self.guard.return_value,ValueError('new work')]
        with self.assertRaises(ValueError):self.advance(900)
        self.assertFalse(self.stops)
    def test_protected(self):
        for target in ['orch-lead@demo','dev-lead@demo','dev-qa@kernel','dev-qa@coordination','dev-build@elsewhere']:
            with self.assertRaises(ValueError):m.route(dict(self.item,destinationSession=target))
    def test_future_team(self):
        self.assertEqual(m.route(dict(self.item,destinationSession='dev-qa@future',sourceSession='orch-lead@future'))[0],'future')
    def test_user_stop(self):
        self.item['state']='pending'
        with patch.object(m,'wake') as wake:
            self.advance(0)
            wake.assert_not_called()
    def test_failure_closed(self):
        self.advance(0)
        self.guard.side_effect=RuntimeError('probe failure')
        with self.assertRaises(RuntimeError):self.advance(30)
        self.assertEqual(self.phase(),'cancelled')
    def test_busy_then_idle(self):
        self.guard.side_effect=ValueError('seat or lead busy')
        with self.assertRaises(ValueError): self.advance(5)
        self.guard.side_effect=None
        for n in range(1800,2700,30): self.advance(n)
        self.assertFalse(self.stops)
        self.advance(2700)
        self.assertEqual(self.stops,['dev-qa@demo'])
    def test_rearm_after_gap(self):
        self.advance(0)
        with self.assertRaises(ValueError): self.advance(1800)
        self.advance(1830)
        self.assertEqual(self.phase(),'armed')
        self.assertNotIn('reason',json.loads(self.path.read_text()))
        self.assertFalse(self.stops)
    def test_manual_stop_after_wake(self):
        self.item['state']='pending'
        m.save(self.path,dict(phase='awake',snapshot='saved',id=['id']))
        rows={'dev-qa@demo':dict(sessionStatus='exited',intentionallyStopped=True)}
        with patch.object(m,'nodes',return_value=rows),patch.object(m,'wake') as wake:
            self.advance(1)
            wake.assert_not_called()
    def test_agy_prompt(self):
        screen='---\n> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)\n---\n? for shortcuts'
        self.assertTrue(m.agy_prompt(screen))
        self.assertFalse(m.agy_prompt(screen.replace('> Auto mode:', '> draft')))
        self.assertFalse(m.agy_prompt('esc to interrupt\n'+screen))
    def test_batch_only_wakes_for_new_lead_assignment(self):
        seat=self.item['destinationSession']
        state=dict(phase='stopped',snapshot='snapshot',id=['id'],item='previous',since='2025-12-31T12:00:00.000Z')
        m.save(self.path,state)
        rows={seat:dict(sessionStatus='exited',intentionallyStopped=True),self.item['sourceSession']:dict(sessionStatus='running')}
        with patch.object(m,'nodes',return_value=rows),patch.object(m,'wake') as wake:
            self.advance(1)
            self.item.update(state='pending')
            m.manage(dict(self.item,qitemId='previous'))
            m.manage(dict(self.item,tsCreated='2025-12-31T10:00:00.000Z'))
            for change in (dict(tags=[]),dict(sourceSession='dev-build@demo')):
                with self.assertRaises(ValueError):
                    m.manage(dict(self.item,**change))
            wake.assert_not_called()
            self.advance(2)
            wake.assert_called_once()
            self.assertEqual(wake.call_args.args[3],state)
        self.assertFalse(m.window_pulse(dict(runtime='codex',activityState=None)))

    def test_agy_queue(self):
        seat='dev-agy@demo'
        self.item.update(state='pending',destinationSession=seat)
        m.save(self.root/(seat+'.json'),dict(phase='stopped',item='previous',since='2025-12-01T00:00:00Z'))
        rows={seat:dict(sessionStatus='exited'),self.item['sourceSession']:dict(sessionStatus='running')}
        with patch.object(m,'nodes',return_value=rows),patch.object(m,'wake') as wake:
            self.advance(1)
            wake.assert_called_once()
            self.assertEqual(wake.call_args.args[1],seat)

    def test_recovery_rejects_ambiguous_work(self):
        with patch.object(m,'rig',return_value=[self.item,self.item]):
            with self.assertRaisesRegex(ValueError,'exactly one'):
                m.assignment(self.item['destinationSession'])

    def test_recovery_custom_id_and_pending_route(self):
        item=dict(self.item,state='pending',qitemId='custom-qa-assignment')
        with patch.object(m,'rig',return_value=[item]):
            self.assertEqual(m.assignment(item['destinationSession']),item)
        with patch.object(m,'rig',return_value=dict(item,destinationSession='dev-build@demo')):
            self.assertFalse(m.pending_assignment(item['qitemId'],item))

    def test_recovery_does_not_stop_healthy_seat(self):
        item=dict(self.item,state='pending')
        seat=item['destinationSession']
        rows={seat:dict(runtime='codex',sessionStatus='running',identityVerdict={'verdict':'verified'}),
              item['sourceSession']:dict(sessionStatus='running')}
        m.save(self.path,dict(id=['id'],snapshot='s'))
        with patch.multiple(m,assignment=Mock(return_value=item),nodes=Mock(return_value=rows)):
            with self.assertRaisesRegex(ValueError,'active or held'):
                m.recover(seat)

    def test_recovery_repairs_interrupted_state(self):
        item=dict(self.item,state='pending')
        seat=item['destinationSession']
        x=dict(runtime='codex',sessionStatus='lost',intentionallyStopped=False,heldReason=None)
        rows={seat:x,item['sourceSession']:dict(sessionStatus='running')}
        m.save(self.path,dict(id=['id'],snapshot='s',phase='stopped'))
        with patch.multiple(m,assignment=Mock(return_value=item),nodes=Mock(return_value=rows),run=Mock(return_value='')),patch.object(m,'wake') as wake:
            m.recover(seat)
            self.assertEqual(wake.call_args.args[3]['phase'],'awake')

    def test_unpinned_recovery_refused(self):
        with patch.dict(m.os.environ,{},clear=True),self.assertRaisesRegex(ValueError,'0.177.4'):
            m.verify_recovery_runtime()

    def test_recover_confirmed_failed_shell(self):
        seat=self.item['destinationSession']
        item=dict(self.item,state='pending')
        x=dict(runtime='codex',sessionStatus='running',identityVerdict={'verdict':'mismatch'},
               intentionallyStopped=False,heldReason=None)
        stopped=dict(x,sessionStatus='exited',intentionallyStopped=True)
        lead={item['sourceSession']:dict(sessionStatus='running')}
        rows=Mock(side_effect=[dict(lead,**{seat:y}) for y in (x,x,stopped)])
        status={'origin':'launched','nativeInput':{'unresolved':[]},'typingGuard':{'heldCount':0,'pending':False}}
        def api(*args):
            if args[:2]==('queue','show'):return item
            if args[:2]==('seat','status'):return status
            if args[:2]==('seat','held-messages'):return {'total':0}
            if args[:2]==('seat','stop'):return {'ok':True}
            self.fail(args)
        screen='Error: Cannot confirm --add-dir in the current workspace before resuming.\n╰─'
        def terminal(*args):
            return screen if args[1]=='capture-pane' else ''
        m.save(self.path,dict(id=['id'],snapshot='s',phase='cancelled'))
        with patch.multiple(m,assignment=Mock(return_value=item),nodes=rows,run=terminal,
                            tree=Mock(return_value=[('pid','zsh',1024)]),rig=api),patch.object(m,'wake') as wake:
            with patch.dict(m.os.environ,OPENRIG_RECOVERY_PINNED='1',OPENRIG_RECOVERY_VERSION='0.177.4'):
                m.recover(seat)
            self.assertEqual(wake.call_args.args[2],stopped)
            self.assertEqual(wake.call_args.args[3]['snapshot'],'snapshot')

    def test_interrupted_assignment_resumes_without_resending(self):
        seat=self.item['destinationSession']
        item=dict(self.item,state='in-progress')
        x=dict(runtime='codex',sessionStatus='lost',intentionallyStopped=False,heldReason=None,needsAttention=False)
        y=dict(x,sessionStatus='running',startupStatus='ready',identityVerdict={'verdict':'verified'})
        rows={seat:dict(x,sessionStatus='detached'),item['sourceSession']:dict(sessionStatus='running')}
        m.save(self.path,dict(id=['id'],snapshot='s',phase='awake'))
        terminal=Mock(return_value='')
        with patch.multiple(m,assignment=Mock(return_value=item),nodes=Mock(side_effect=[rows,{seat:y}]),
                            plan=Mock(return_value=['launch']),run=terminal,rig=Mock(side_effect=[item,{'ok':True}])):
            m.recover(seat)
            self.assertEqual(self.phase(),'awake')
            terminal.assert_called_once_with('tmux','list-sessions','-F','#{session_name}')

class CodexIdleGuard(unittest.TestCase):
    seat='dev-build@demo'
    lead='orch-lead@demo'

    def node(self, working=False):
        return dict(nodeKind='agent',sessionStatus='running',startupStatus='ready',lifecycleState='running',
                    needsAttention=False,hasAssignedWork=False,assignedWorkCount=0,heldReason=None,
                    intentionallyStopped=False,runtime='codex',identityVerdict={'verdict':'verified'},
                    terminalActive=working,activityState=dict(activity='working' if working else 'idle-at-prompt',
                    needsInput={'count':0},decidedBy='window-sampling',seq=88),lastActivityAt='today',
                    agentActivity=dict(rawEvent=None if working else 'Stop',state='running' if working else 'unknown',
                    generation='generation',turnId='turn',eventSeq=42,eventAt='yesterday'))

    def observe(self,first,second=None,screen='› Ask Codex to do anything',clients=''):
        rows=[{self.seat:node,self.lead:self.node()} for node in (first,second) if node is not None]
        status=dict(origin='launched',nativeInput={'unresolved':[]},typingGuard={'heldCount':0,'pending':False})
        with patch.multiple(m,nodes=Mock(side_effect=rows),identity=Mock(return_value=['id']),
                            tree=Mock(return_value=[('1','codex',0)]),run=Mock(side_effect=lambda *args: clients if 'list-clients' in args else screen),
                            rig=Mock(side_effect=[status,{'total':0},[]])),patch.object(m.time,'sleep'):
            return m.guard('demo',self.lead,self.seat)[1]

    def test_redraw_and_quiet_resample(self):
        prior=self.node()
        prior['activityState']['seq']=86
        prior['lastActivityAt']='earlier'
        self.assertEqual(self.observe(prior),self.observe(self.node(True),self.node()))

    def test_agy_rechecks_codex_lead_redraw_only(self):
        worker=dict(self.node(),runtime='agy-plain',canonicalSessionName='dev-agy@demo')
        seat='dev-agy@demo'
        samples=[{seat:worker,self.lead:self.node(True)},{seat:worker,self.lead:self.node()}]
        with patch.multiple(m,nodes=Mock(side_effect=samples),agy_verified=Mock(return_value=True),
                            check_worker_role=Mock(),manual_agy_guard=Mock(return_value='verified'),
                            codex_prompt=Mock()), patch.object(m.time,'sleep'):
            self.assertEqual(m.guard('demo',self.lead,seat),(worker,'verified'))
            m.codex_prompt.assert_called_once_with(self.lead)
            m.nodes.side_effect=[samples[0],samples[0]]
            with self.assertRaisesRegex(ValueError,'busy'):
                m.guard('demo',self.lead,seat)
            m.agy_verified.return_value=False
            m.nodes.side_effect=[samples[1]]
            with self.assertRaisesRegex(ValueError,'busy'):
                m.guard('demo',self.lead,seat)
            m.manual_agy_guard.assert_called_once()

    def test_real_input_turn_and_work(self):
        prior=self.observe(self.node())
        node=self.node()
        node['agentActivity']['turnId']='next'
        self.assertNotEqual(prior,self.observe(self.node(True),node))
        self.assertNotEqual(prior,self.observe(self.node(),clients=self.seat+' 45'))
        with self.assertRaisesRegex(ValueError,'draft'):
            self.observe(self.node(True),self.node(),screen='› unsent text')
        with self.assertRaisesRegex(ValueError,'busy'):
            self.observe(self.node(True),self.node(True))
        with self.assertRaisesRegex(ValueError,'team work'):
            self.observe(dict(self.node(True),hasAssignedWork=True))


class CoordinatorCommand(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / 'on-demand'
        mocks = patch.multiple(m, ROOT=self.root, tick=Mock(), recover=Mock(), run=Mock())
        mocks.start()
        self.addCleanup(mocks.stop)
        umask = patch.object(m.os, 'umask')
        self.umask = umask.start()
        self.addCleanup(umask.stop)

    def inspect(self):
        stdout = StringIO()
        with redirect_stdout(stdout):
            self.assertEqual(m.main(['inspect']), 0)
        self.umask.assert_not_called()
        m.run.assert_not_called()
        m.tick.assert_not_called()
        m.recover.assert_not_called()
        return json.loads(stdout.getvalue())

    def test_inspect_does_not_create_state_directory_or_lock(self):
        self.assertEqual(self.inspect(), {
            'state_root': str(self.root),
            'state_root_exists': False,
            'lock_exists': False,
            'phase_counts': {},
            'invalid_records': 0,
        })
        self.assertFalse(self.root.exists())

    def test_inspect_shows_phases_without_reading_symlinks_or_returning_identities(self):
        self.root.mkdir()
        (self.root / 'manager.lock').touch()
        m.save(self.root / 'dev-qa@example.json', {'phase': 'stopped', 'id': ['identity']})
        (self.root / 'dev-build@example.json').write_text('{')
        (self.root / 'dev-other@example.json').symlink_to(self.root / 'dev-qa@example.json')
        m.save(self.root / 'settings.json', {'phase': 'armed'})
        with (self.root / 'manager.lock').open('a') as lock:
            m.fcntl.flock(lock, m.fcntl.LOCK_EX | m.fcntl.LOCK_NB)
            self.assertEqual(self.inspect(), {
                'state_root': str(self.root),
                'state_root_exists': True,
                'lock_exists': True,
                'phase_counts': {'stopped': 1},
                'invalid_records': 1,
            })

    def test_tick_and_recover_share_existing_lock(self):
        self.root.mkdir()
        m.run.return_value = '[]'
        with patch.object(m.sys, 'platform', 'darwin'):
            self.assertEqual(m.main([]), 0)
            self.assertEqual(m.main(['recover', 'dev-qa@example']), 0)
            with (self.root / 'manager.lock').open('a') as lock:
                m.fcntl.flock(lock, m.fcntl.LOCK_EX | m.fcntl.LOCK_NB)
                self.assertEqual(m.main([]), 0)
                self.assertEqual(m.main(['recover', 'dev-qa@example']), 'coordinator busy, retry shortly')
        m.tick.assert_called_once_with()
        m.recover.assert_called_once_with('dev-qa@example')

    def test_remote_selection_blocks_tick_and_recovery(self):
        self.root.mkdir()
        m.run.return_value = '[{"id":"other","selected":true}]'
        with patch.object(m.sys, 'platform', 'darwin'):
            for args in ([],['recover','dev-qa@example']):
                self.assertEqual(m.main(args),'remote host selected')
        m.tick.assert_not_called()
        m.recover.assert_not_called()

    def test_invalid_command_and_non_mac_do_not_start_coordinator(self):
        with patch.object(m.sys, 'platform', 'linux'):
            self.assertIn('usage:', m.main(['inspect', 'extra']))
            self.assertIn('requires macOS', m.main([]))
            self.assertIn('requires macOS', m.main(['recover', 'dev-qa@example']))
        self.umask.assert_not_called()
        m.tick.assert_not_called()
        m.recover.assert_not_called()
        self.assertFalse(self.root.exists())


class AgyContinuity(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        home = patch.object(Path, 'home', return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        self.db = self.home/'.gemini/antigravity-cli/conversations'/'saved-abc.db'
        self.db.parent.mkdir(parents=True)
        from contextlib import closing
        with closing(m.sqlite3.connect(self.db)) as db:
            db.execute('CREATE TABLE trajectory_meta (cascade_id TEXT)')
            db.execute("INSERT INTO trajectory_meta VALUES ('saved-abc')")
            db.commit()
        self.row = dict(rigName='studio', rigId='rid', nodeId='nid', logicalId='design.review',
                        runtime='agy-plain', canonicalSessionName='design-review@studio', nodeKind='agent',
                        restorePolicy='resume_if_possible', resumeType='community:agy-plain', resumeToken='saved-abc',
                        cwd=str(self.home), sessionStatus='running', startupStatus='ready', lifecycleState='running',
                        hasAssignedWork=False, needsAttention=False, intentionallyStopped=False, heldReason=None,
                        assignedWorkCount=0, pendingWorkCount=0, inProgressWorkCount=0, blockedWorkCount=0,
                        activityState={'activity':'working', 'decidedBy':'window-sampling','needsInput':{'count':0}})
        self.command = str(self.home/'.local/bin/agy') + ' --conversation saved-abc'
        self.panes = '0 0 0'
        self.prompt = '---\n> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)\n---\n? for shortcuts'
        self.tree = [('1', 'zsh', 128), ('2', 'agy', 256)]
        self.status = dict(origin='launched', nativeInput={'unresolved':[]},
                           typingGuard={'heldCount':0,'pending':False})
        self.messages = {'total':0}
        self.jobs = []
        def output(*args):
            if args[:2] == ('tmux', 'list-panes'):
                return self.panes
            if args[:2] == ('tmux', 'capture-pane'):
                return self.prompt
            if args[0] == 'ps':
                return self.command
            self.fail(args)
        def rig(*args):
            if args[:2] == ('seat', 'status'):
                return self.status
            if args[:2] == ('seat', 'held-messages'):
                return self.messages
            self.fail(args)
        for fake in (patch.multiple(m, run=output, rig=rig, tree=Mock(return_value=self.tree)),
                     patch('localrig.rig', side_effect=lambda *args, **kw: self.jobs),
                     patch('localrig.load_roles', return_value={})):
            fake.start()
            self.addCleanup(fake.stop)

    def test_arbitrary_worker_and_synthetic_notice(self):
        name = self.row['canonicalSessionName']
        self.jobs.append(dict(sourceSession='daemon@kernel',destinationSession=name,state='pending',tags=['roster-ready']))
        stamp = m.manual_agy_guard(self.row)
        self.assertEqual(stamp[0], m.identity(self.row))
        self.assertEqual(m.route(dict(destinationSession=name,sourceSession='orch-lead@studio',tags=['on-demand'])),
                         ('studio','orch-lead@studio',name))
        self.jobs.append(dict(sourceSession=name, destinationSession='other@studio', state='pending', tags=[]))
        with self.assertRaisesRegex(ValueError,'pending follow-up'):
            m.manual_agy_guard(self.row)

    def test_attached_input_work_child_and_roles_protected(self):
        for args in (dict(pendingWorkCount=1), dict(inProgressWorkCount=1), dict(blockedWorkCount=1),
                     dict(arbitratedNeedsInput=True), dict(role='lead'),dict(nodeKind='infrastructure')):
            with self.subTest(args=args), self.assertRaises(ValueError):
                m.manual_agy_guard(dict(self.row, **args))
        with patch('localrig.load_roles', return_value={'studio':['design.review']}), self.assertRaises(ValueError):
            m.manual_agy_guard(self.row)
        for attr, value in [('panes','1 0 0'), ('panes','0 1 0'), ('prompt',self.prompt.replace('> Auto','> draft')),
                            ('messages',{'total':1}), ('status',dict(self.status, nativeInput={'unresolved':['input']})),
                            ('status',dict(self.status,typingGuard={'pending':True,'heldCount':0}))]:
            with self.subTest(attr=attr), patch.object(self,attr,value), self.assertRaises(ValueError):
                m.manual_agy_guard(self.row)
        self.tree.append(('3', 'worker', 128))
        with self.assertRaisesRegex(ValueError,'background process'):
            m.manual_agy_guard(self.row)

    def test_background_updater_is_not_a_second_conversation(self):
        self.tree.append(('3', 'agy', 128))
        helper = str(self.home/'.local/bin/agy')+' --bg-updater --app_data_dir=antigravity-cli --gemini_dir=.gemini'
        name = self.row['canonicalSessionName']
        with patch.object(m,'run',side_effect=[self.command,helper,'2']):
            self.assertTrue(m.agy_verified(self.row, name))
        with patch.object(m,'run',side_effect=[self.command,helper,'99']):
            self.assertFalse(m.agy_verified(self.row, name))
        with patch.object(m,'run',side_effect=[self.command,self.command]):
            self.assertFalse(m.agy_verified(self.row, name))
        with self.assertRaisesRegex(ValueError,'background process'):
            m.manual_agy_guard(self.row)

    def test_same_saved_and_live_conversation_required(self):
        m.verify_agy_wake(dict(self.row,sessionStatus='exited'), self.row)
        for command in [self.command.replace('saved-abc','other'),self.command+' --conversation other',
                        self.command.replace('/.local/bin/','/tmp/'),self.command+' --conversation=other']:
            with patch.object(self,'command',command), self.assertRaises(ValueError):
                m.verify_agy_wake(self.row,self.row)
        with self.assertRaises(ValueError):
            m.verify_agy_wake(self.row,dict(self.row,nodeId='other'))
        self.assertFalse(m.agy_verified(self.row,'other@studio'))
        with self.assertRaises(ValueError):
            m.conversation(dict(self.row,resumeToken='../saved-abc'))
        self.db.write_text('unrelated file')
        with self.assertRaisesRegex(ValueError,'missing AGY conversation'):
            m.identity(self.row)
        self.db.unlink()
        self.db.symlink_to(self.home/'other.db')
        with self.assertRaisesRegex(ValueError,'unexpected AGY conversation path'):
            m.identity(self.row)

    def test_custom_lead_route_requires_roster_role(self):
        seat = self.row['canonicalSessionName']
        name = 'producer@studio'
        lead = dict(self.row, canonicalSessionName=name, logicalId='producer', role='lead')
        item = dict(destinationSession=seat, sourceSession=name, tags=['on-demand'])
        rows = {seat:self.row, name:lead}
        with patch.object(m,'nodes',return_value=rows):
            self.assertEqual(m.route(item), ('studio',name,seat))
            lead['role'] = 'worker'
            with self.assertRaisesRegex(ValueError,'unverified Lead'):
                m.route(item)

    def test_automatic_wake_refuses_existing_pane_and_checks_live_token(self):
        seat = self.row['canonicalSessionName']
        name = 'orch-lead@studio'
        lead = dict(self.row, canonicalSessionName=name, logicalId='orch.lead', role='lead')
        before = dict(self.row, sessionStatus='exited', intentionallyStopped=True)
        state = dict(phase='stopped', id=m.identity(before), snapshot='snapshot')
        item = dict(sourceSession=name, destinationSession=seat, tags=['on-demand'],
                    qitemId='job-1',state='in-progress')
        path = self.home/'state.json'
        rows = {seat:before, name:lead}
        with patch.object(m,'nodes',return_value=rows), patch.object(m,'run',return_value=seat), patch.object(m,'plan') as plan:
            with self.assertRaisesRegex(ValueError,'live terminal'):
                m.wake('studio',seat,before,state,item,path)
            plan.assert_not_called()
        with patch.object(m,'nodes',side_effect=[rows,{seat:self.row}]), \
             patch.object(m,'run',side_effect=['',self.command,self.command]), \
             patch.object(m,'rig',side_effect=[item,{'ok':True}]), \
             patch.object(m,'plan',return_value=['launch']):
            m.wake('studio',seat,before,state,item,path)
        self.assertEqual(json.loads(path.read_text())['phase'],'awake')

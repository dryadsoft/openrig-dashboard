import json
import unittest
from unittest.mock import patch,Mock
import fleet_codex as f
import management as mg


def seat(name='dev-build@starter',pid=12):
    return dict(canonicalSessionName=name, nodeId=name,rigName=name.split('@')[1],
                runtime='codex',logicalId='dev.build',sessionStatus='running',
                startupStatus='ready',identityVerdict=dict(verdict='verified',evidence=dict(observedPid=pid)),
                activityState=dict(activity='idle-at-prompt',needsInput=dict(count=0)),
                hasAssignedWork=False,terminalActive=False,pendingWorkCount=0,inProgressWorkCount=0,
                assignedWorkCount=0,blockedWorkCount=0,resumeToken='token',resumeType='codex_id')


class Fleet(unittest.TestCase):
    def setUp(self):
        managed = patch('runtime_compat.managed', return_value=False)
        self.managed = managed.start()
        self.addCleanup(managed.stop)

    @patch.object(mg.localrig, 'local_only')
    def test_managed_update_requires_verified_release(self, local):
        self.managed.return_value = True
        data = ('0.177.4', '0.178.0', None, True)
        with patch.object(mg, 'info', return_value=data), patch.object(f.v, 'stage') as stage, \
                patch('runtime_compat.require_verified', side_effect=ValueError('unverified')), \
                patch.object(f.v, 'switch') as switch:
            with self.assertRaisesRegex(ValueError, 'unverified'):
                mg.execute('update', data, None, Mock(), Mock())
            stage.assert_called_once_with(f.v.ROOT, data[1], launcher=False)
            switch.assert_not_called()

    def test_local_codex_only(self):
        rows=[seat(),seat('advisor-lead@kernel'),dict(seat(),runtime='terminal')]
        self.assertEqual(f.rows(lambda *a:json.dumps(rows)),rows[:2])

    def test_busy_and_uncertain_not_restarted(self):
        for field,value in [('terminalActive',True),('pendingWorkCount',1),('needsAttention',True),
                            ('hasAssignedWork',True),('resumeToken',None),('activityState',None),
                            ('inProgressWorkCount',1),('identityVerdict',None)]:
            self.assertFalse(f.idle(dict(seat(),**{field:value})))

    def test_unpinned_rejected_before_mutation(self):
        with patch.object(f,'pinned',return_value=False),patch.object(f.v,'status',return_value={'active':'1'}):
            with self.assertRaises(RuntimeError): f.migrate(None,None,None)

    @patch.object(f,'require_pin',return_value='2')
    @patch.object(f,'actual',side_effect=lambda x:'1' if x['identityVerdict']['evidence']['observedPid']==12 else '2')
    def test_both_groups_keep_conversation(self,*_):
        for name in ('dev-build@starter','advisor-lead@kernel'):
            out=Mock(return_value='{"ok":true}')
            with patch.object(f,'rows',side_effect=[[seat(name)],[seat(name)],[seat(name,13)]]):
                self.assertEqual(f.migrate(out,Mock(),Mock()),[name+' 2 확인'])
            self.assertIn('--plan',out.call_args_list[0].args)
            self.assertIn('--keep-conversation',out.call_args.args)
            self.assertNotIn('--plan',out.call_args.args)

    @patch.object(f,'require_pin',return_value='2')
    @patch.object(f,'actual',return_value='1')
    def test_recheck_after_plan(self,*_):
        out=Mock(return_value='{"ok":true}')
        with patch.object(f,'rows',side_effect=[[seat()],[dict(seat(),inProgressWorkCount=1)]]):
            self.assertIn('보류',f.migrate(out,Mock(),Mock())[0])
        self.assertEqual(out.call_count,1)

    def test_version_states(self):
        for installed, expected in [('1.10.0',True),('1.9.0',False),('1.8.0',False),(None,False)]:
            data=('1.9.0',installed,None,False)
            self.assertEqual('update' in dict(mg.actions(data)),expected)
            self.assertEqual('업데이트 가능' in mg.header(data)[1],expected)
            self.assertNotIn('rollback',dict(mg.actions(data)))

    @patch.object(mg.localrig,'local_only')
    def test_update_and_deferred(self,local):
        data=('0.177.4','0.178.0',None,True)
        progress=Mock()
        with patch.object(mg,'info',return_value=data),patch.object(f.v,'stage') as stage,patch.object(f.v,'switch') as switch,patch.object(f,'migrate',return_value=['qa 보류']) as migrate:
            result=mg.execute('update',data,None,progress,Mock())
            stage.assert_called_once_with(f.v.ROOT,data[1])
            switch.assert_called_once_with(f.v.ROOT,data[1])
            migrate.assert_called_once()
            self.assertIn('대기',result[1])
            self.assertEqual([x.args[0][:3] for x in progress.call_args_list],['1/3','2/3','3/3'])

    @patch.object(mg.localrig, "local_only")
    def test_mac_apply_stops_before_migration_on_blocked_helper(self, local):
        data = ("0.178.0", "0.178.0", "0.177.4", True)
        with patch.object(mg, "info", return_value=data), \
                patch.object(mg.versions, "TARGET", "aarch64-apple-darwin"), \
                patch.object(mg.versions, "verify_staged", side_effect=ValueError("blocked")), \
                patch.object(f, "migrate") as migrate:
            with self.assertRaisesRegex(ValueError, "blocked"):
                mg.execute("apply", data, None, Mock(), Mock())
            migrate.assert_not_called()

    @patch.object(mg.localrig,'local_only')
    def test_no_change_if_candidate_changed(self,local):
        with patch.object(mg,'info',return_value=('1.0.0','1.0.2',None,True)),patch.object(f.v,'stage') as stage:
            result=mg.execute('update',('1.0.0','1.0.1',None,True),None,None,None)
            self.assertIn('다시 확인',result[0])
            stage.assert_not_called()

    @patch.object(mg.localrig,'local_only',side_effect=mg.localrig.Notice('remote'))
    def test_remote_update_rejected(self,local):
        with patch.object(mg.versions,'stage') as stage:
            with self.assertRaises(mg.localrig.Notice):
                mg.execute('update',None,None,None,None)
            stage.assert_not_called()

    @patch.object(f.v,'ROOT')
    def test_linux_receipt(self,root):
        receipt=Mock(stem='0.177.4')
        receipt.read_text.return_value='{"bin/codex":"abc"}'
        root.__truediv__.return_value.glob.return_value=[receipt]
        with patch.object(f.Path,'stat'),patch.object(f,'binary_hash',return_value='abc'):
            self.assertEqual(f.linux_version(123),'0.177.4')

    def test_management_available_when_daemon_down(self):
        import dashboard as d
        win=Mock()
        win.get_wch.side_effect=['M','x']
        with patch.object(d,'c'),patch.object(d,'put'),patch.object(d,'management_panel') as menu, \
             patch.object(d,'snapshot',side_effect=RuntimeError('offline')), \
             patch.object(d.projects,'load',return_value=(None,[])):
            d.main(win)
        menu.assert_called_once()

    def test_cancel_update_preserves_version(self):
        import dashboard as d
        win=d.DashboardWindow(Mock())
        win.screen.getmaxyx.return_value=(24,48)
        win.screen.get_wch.side_effect=['\n','n','x']
        with patch.object(d,'c'),patch.object(d,'put'),patch.object(mg,'execute') as execute, \
             patch.object(mg.localrig,'blocked_items',return_value=[]), patch.object(mg.localrig,'local_only'), \
             patch.object(mg.recovery,'recover') as recover, \
             patch.object(mg,'info',return_value=('1.0.0','1.0.1',None,False)), \
             patch.object(mg,'seats',return_value=mg.Report([],[])):
            d.management_panel(win)
        recover.assert_not_called()
        execute.assert_not_called()

    def test_agy_version_menu(self):
        data=('1.2.0','1.2.0',None,True)
        report=mg.Report([],[],agy=1)
        self.assertEqual([k for k,_ in mg.menu(data,report,'0','agy_versions')],
                         ['agy_status','agy_update','agy_rollback','back'])
        self.assertEqual(mg.parent_menu('agy_versions'),('updates','agy_versions'))
        self.assertEqual(mg.parent_menu('updates'),('','updates'))

    def test_agy_requires_review_before_apply(self):
        import dashboard as d
        import agy_versions as agy
        plan=Mock(lines=['1.0.0 → 1.0.1'])
        with patch.object(agy,'prepare',return_value=plan) as prepare, patch.object(agy,'apply') as apply:
            confirm=Mock(return_value=False)
            self.assertEqual(d.agy_action(None,'agy_update','AGY',Mock(),confirm),[])
            prepare.assert_called_once_with('update')
            confirm.assert_called_once_with('AGY',plan.lines)
            apply.assert_not_called()
            confirm.return_value=True
            d.agy_action(None,'agy_update','AGY',Mock(),confirm)
            apply.assert_called_once_with(plan)

    def test_agy_rollback_only_prompts_for_version_when_missing(self):
        import dashboard as d
        import agy_versions as agy
        plan=Mock(lines=['1.0.1 → 1.0.0'])
        with patch.object(agy,'prepare',side_effect=[agy.NoPrevious('missing'),plan,ValueError('busy')]) as prepare, \
             patch.object(d,'read_line',return_value='1.0.0') as read, patch.object(agy,'apply') as apply:
            d.agy_action(None,'agy_rollback','AGY',Mock(),Mock(return_value=True))
            prepare.assert_called_with('rollback',version='1.0.0')
            apply.assert_called_once_with(plan)
            with self.assertRaisesRegex(ValueError,'busy'):
                d.agy_action(None,'agy_rollback','AGY',Mock(),Mock())
            read.assert_called_once()
            apply.assert_called_once()

    def test_cli_upgrade_blocked_with_daemon(self):
        pair=('0.7.30','0.7.32')
        with patch.object(mg,'rig_versions',return_value=pair), \
             patch.object(mg.localrig,'run',return_value='/mock') as run, \
             patch.object(mg.localrig,'RIG','/mock/@openrig/cli/rig'), \
             patch.object(f,'DAEMON') as daemon:
            daemon.exists.return_value=True
            with self.assertRaises(mg.localrig.Notice):
                mg.upgrade_rig(pair)
            self.assertEqual(run.call_count,1)

    def test_installed_match_does_not_hide_old_kernel(self):
        data=('0.178.0','0.178.0',None,False)
        rows=[seat('advisor-lead@kernel')]*3+[seat()]*4
        with patch.object(f,'actual',side_effect=['0.177.4']*3+['0.178.0']*4):
            report=mg.summarize(rows,data[0])
        self.assertEqual(report.pending,3)
        self.assertIn('적용 미완료',report.summary[0])
        self.assertIn('Kernel 0/3',report.summary[1])
        self.assertIn('일반 좌석 4/4',report.summary[1])
        self.assertNotIn('업데이트 없음',' '.join(mg.header(data)))
        actions=dict(mg.actions(data,report))
        self.assertTrue({'diagnose','restart'}<=actions.keys())
        self.assertFalse({'apply','update'}&actions.keys())
        self.assertIn('apply',dict(mg.actions((*data[:3],True),report)))

    def test_stopped_workers_excluded_from_running_totals(self):
        rows=[seat('x@kernel')]*3+[seat()]*3+[dict(seat(),sessionStatus='exited')]*7
        with patch.object(f,'actual',return_value='0.177.4') as actual:
            report=mg.summarize(rows,'0.177.4')
        self.assertEqual(actual.call_count,6)
        self.assertIn('Codex 실행 6/13',report.summary[0])
        self.assertIn('일반 좌석 3/3',report.summary[1])
        self.assertIn('오프라인 7',report.summary[1])

    def test_same_labels_for_both_views(self):
        import dashboard as d
        rows = [dict(seat(name+'@team'),logicalId=name,sessionStatus='exited',intentionallyStopped=True)
                for name in ('sleep','manual','unknown','offline')]
        rows[-1]['intentionallyStopped'] = False
        with patch.object(mg.recovery,'sleep_labels',return_value={'sleep@team':'휴면','manual@team':'수동 중지'}):
            d.display_states(dict(enumerate(rows)),[])
            expected = [r['_display'][0] for r in rows]
            report = mg.summarize(rows,'0.178.0')
        self.assertEqual(expected,['휴면','수동 중지','확인 필요','오프라인'])
        for row,label in zip(rows,expected):
            self.assertIn(row['logicalId']+' · '+label,' '.join(report.lines))
            self.assertIn(label+' 1',report.summary[1])

    def test_unknown_does_not_report_complete(self):
        with patch.object(f,'actual',return_value='미확인'):
            report=mg.summarize([seat()],'0.178.0')
        self.assertEqual(report.unknown,1)
        self.assertNotIn('완료',report.summary[0])
        self.assertNotIn('완료',mg.summarize([],'0.178.0').summary[0])

    def test_diagnostics_plan_only(self):
        run=Mock(side_effect=RuntimeError('settings_drift · CODEX_HOME 불일치'))
        with patch.object(f,'rows',return_value=[seat()]),patch.object(f,'actual',return_value='0.177.4'):
            result=mg.diagnose(('0.178.0','0.178.0',None,False),run,Mock())
        self.assertIn('CODEX_HOME',' '.join(result))
        run.assert_called_once()
        self.assertIn('--plan',run.call_args.args)

    def test_seat_pending_deliveries_with_verified_input(self):
        row = dict(seat('advisor-lead@kernel'),pendingWorkCount=10,assignedWorkCount=10,hasAssignedWork=True)
        items = [dict(state='pending',destinationSession=row['canonicalSessionName']) for _ in range(10)]
        status = dict(origin='launched',nativeInput={'unresolved':[]},typingGuard={'heldCount':0,'pending':False})
        with patch.object(f.localrig,'local_only'),patch.object(f.localrig,'queue',return_value=items), \
             patch.object(f.localrig,'rig',return_value=status):
            self.assertTrue(f.idle(row))
            status['nativeInput']['unresolved']=['approval']
            self.assertFalse(f.idle(row))
            status['nativeInput']['unresolved']=[]
            items[0]['state']='in-progress'
            self.assertFalse(f.idle(row))
            items[0]['state']='pending'
            items[0]['blockedOn']='external:review'
            self.assertFalse(f.idle(row))
            items.pop(0)
            self.assertFalse(f.idle(row))

    def test_macos_home_drift_offers_restart_without_restarting_seats(self):
        data=('0.178.0','0.178.0',None,True)
        with patch.object(mg.sys,'platform','darwin'),patch.object(f,'require_pin',return_value=data[0]), \
             patch.object(f,'rows',return_value=[seat()]),patch.object(f,'actual',return_value='0.177.4'):
            self.assertIn('restart',dict(mg.actions(data,mg.Report([],[],pending=1))))
            run=Mock(side_effect=RuntimeError('settings_drift · CODEX_HOME 불일치'))
            self.assertIn('홈 경로 반영',' '.join(mg.diagnose(data,run,Mock())))
            self.assertIn('보류',' '.join(f.migrate(run,Mock(),Mock())))
            self.assertTrue(all('--plan' in call.args for call in run.call_args_list))

class ResumeSafety(unittest.TestCase):
    def test_restricted_seat_stays_running(self):
        plan = {'ok':True,'oldProcess':{'pid':123},'settings':{'effective':{'sandbox':'workspace-write'}}}
        run = Mock(return_value=json.dumps(plan))
        with patch.object(f.localrig,'run',return_value='codex resume id --add-dir /work'), \
                patch.object(f,'rows',return_value=[seat()]),patch.object(f,'actual',return_value='0.177.4'), \
                patch.object(f,'require_pin',return_value='0.178.0'):
            self.assertIn('--add-dir',f.migrate(run,Mock(),Mock())[0])
            run.assert_called_once()
            self.assertIn('--plan',run.call_args.args)

    def test_shell_error_is_redacted(self):
        row = seat()
        row['identityVerdict']['evidence']['observedCommand']='zsh'
        screen = 'private\nError: Cannot confirm --add-dir in the current workspace before resuming.'
        with patch.object(f.localrig,'local_only'),patch.object(f.localrig,'run',return_value=screen):
            message = f.resume_failure(row)
            self.assertIn('--add-dir',message)
            self.assertNotIn('private',message)

    def test_writable_roots_diagnostic(self):
        failure = Mock(returncode=1,stdout=json.dumps(dict(code='settings_drift',
                       message='change config sandbox_workspace_write.writable_roots')))
        with patch.object(f.localrig,'local_only'),patch.object(f.subprocess,'run',return_value=failure):
            reason=f.plan_refusal(f.output,f.restart_command('dev-lead@demo'))
            self.assertIn('쓰기 허용 경로',reason)
            self.assertIn('--plan',f.subprocess.run.call_args.args[0])


class GuidedRecovery(unittest.TestCase):
    def setUp(self):
        self.data = ('1.0.0', '1.0.0', None, True)
        self.clean = mg.Report(['일치'], [])
        self.pending = mg.Report(['미적용'], [], pending=1)
        for obj, key, value in (
                (mg.localrig, 'local_only', None), (mg, 'info', self.data),
                (mg, 'execute', ['적용']), (mg, 'seats', self.clean),
                (mg.recovery, 'recover', ['복구']), (mg.recovery, 'restart_stamp', {}),
                (mg.recovery, 'restart', ['재시작']),
                (mg.recovery, 'continuity_report', ['연결 확인'])):
            stub = patch.object(obj, key, return_value=value)
            setattr(self, key, stub.start())
            self.addCleanup(stub.stop)
        self.approve = Mock(return_value=True)

    def run_flow(self):
        return mg.guided(self.data, Mock(), Mock(), Mock(return_value=False), self.approve)

    def test_main_screen_and_followup(self):
        self.assertEqual(list(dict(mg.menu(self.data, self.clean, '0건'))),
                         ['guide', 'updates', 'people', 'more'])
        for reason, action in [('blocked','blocked'), ('sessions','sessions'),
                               ('restart','resume'), ('retry','guide')]:
            options = mg.menu(self.data, self.pending, '1건', follow=reason)
            self.assertEqual(options[1][0], 'updates')
            self.assertIn(action, dict(options))

    def test_update_status(self):
        self.assertIn('설치 기준 최신', mg.update_status(self.data,self.clean))
        self.assertIn('미적용 1개', mg.update_status(self.data,self.pending))
        self.assertIn('미확인', mg.update_status(('1.0.0',None,None,True),self.clean))
        self.assertIn('재시작', mg.update_status(self.data[:3]+(False,),self.clean))
        self.assertIn('미확인 1개', mg.update_status(self.data,mg.Report([],[],unknown=1)))
        upgrade = ('0.178.0','0.179.0',None,True)
        self.assertEqual('0.178.0 → 0.179.0', mg.update_status(upgrade,self.clean))
        self.assertEqual('update', mg.menu(upgrade,self.clean,'0건','codex_versions')[0][0])

    def test_sections_keep_actions_accessible(self):
        def keys(section):
            return dict(mg.menu(self.data,self.clean,'0건',section))
        self.assertEqual(list(keys('updates')), ['codex','rig','compat','back'])
        self.assertIn('master_pj', keys('codex'))
        self.assertEqual(list(keys('master_pj')), ['pj_status','pj_repair','back'])
        self.assertEqual(mg.section_title('master_pj'),'업데이트 관리 / Codex / Master $pj')
        self.assertIn('refresh', keys('codex_versions'))
        self.assertTrue({'sessions','blocked'} <= keys('people').keys())
        self.assertTrue({'continuity','recover'} <= keys('more').keys())

    def test_update_navigation_and_action_coverage(self):
        for data in [('1.0.0','2.0.0','0.9.0',True), ('1.0.0','1.0.0',None,False), self.data]:
            for report in (self.clean,self.pending,mg.Report([],[],unknown=1,agy=2)):
                def keys(section):
                    return dict(mg.menu(data, report, '0건', section))
                self.assertLessEqual(len(keys('updates')),5)
                self.assertFalse({'restart','apply','rollback','update'} & keys('updates').keys())
                found = set(keys('updates'))
                for section in keys('codex'):
                    if section!='back':
                        self.assertEqual(mg.parent_menu(section),('codex',section))
                        found.update(keys(section))
                self.assertTrue(dict(mg.actions(data,report)).keys() <= found)
        self.assertEqual(mg.parent_menu('codex'),('updates','codex'))
        self.assertEqual(mg.section_title('codex_seats'),'업데이트 관리 / Codex / 좌석 적용')

    def test_clean_run_only_recovers_and_checks(self):
        self.assertEqual(self.run_flow()[1], '')
        self.recover.assert_called_once()
        self.continuity_report.assert_called_once()
        self.execute.assert_not_called()
        self.restart.assert_not_called()

    def test_upgrade_once_without_second_apply(self):
        self.data = ('1.0.0', '1.1.0', None, True)
        self.info.side_effect = [self.data, self.data, ('1.1.0','1.1.0','1.0.0',True)]
        self.run_flow()
        self.assertEqual(self.execute.call_count, 1)
        self.assertEqual(self.execute.call_args.args[0], 'update')
        self.assertEqual(self.approve.call_count, 1)

    def test_changed_target_stops_before_recovery(self):
        self.info.return_value = ('1.2.0', '1.2.0', None, True)
        with self.assertRaises(mg.localrig.Notice):
            self.run_flow()
        self.recover.assert_not_called()
        self.execute.assert_not_called()

    def test_offline_daemon_recovers_pin_without_restart(self):
        self.data = self.data[:3]+(False,)
        self.info.side_effect = [self.data, self.info.return_value, self.info.return_value]
        self.run_flow()
        self.restart.assert_not_called()

    def test_decline_interruption(self):
        self.data = self.info.return_value = self.data[:3]+(False,)
        self.approve.side_effect = [True, False]
        self.assertEqual(self.run_flow()[1], 'restart')
        self.restart.assert_not_called()
        self.execute.assert_not_called()

    def test_restart_and_apply_pending_only(self):
        self.data = self.data[:3]+(False,)
        self.info.side_effect = [self.data]*4+[self.info.return_value]
        self.seats.side_effect = [self.pending, self.clean]
        self.run_flow()
        self.assertEqual(self.approve.call_count, 2)
        self.restart.assert_called_once()
        self.assertEqual(self.execute.call_args.args[0], 'apply')

    def test_blocked_queue_cannot_restart(self):
        self.data = self.info.return_value = self.data[:3]+(False,)
        self.restart_stamp.side_effect = mg.localrig.Notice('작업 보류')
        with self.assertRaises(mg.localrig.Notice):
            self.run_flow()
        self.restart.assert_not_called()
        self.execute.assert_not_called()

    def test_missing_binding_suggests_review_only(self):
        def check(progress, issues):
            issues.append('대화 연결 미확인')
            return ['확인 필요']
        self.continuity_report.side_effect = check
        with patch.object(mg.recovery, 'end_session') as end:
            self.assertEqual(self.run_flow()[1], 'sessions')
            end.assert_not_called()

    def test_busy_seat_no_loop(self):
        self.seats.return_value = self.pending
        with patch.object(mg,'diagnose',return_value=['작업 중']) as diagnose:
            self.assertEqual(self.run_flow()[1], 'retry')
            diagnose.assert_called_once()
        self.execute.assert_called_once()
        self.restart.assert_not_called()

    def test_drift_and_held_work_route_to_different_actions(self):
        with patch.object(mg.sys,'platform','darwin'):
            self.assertEqual(mg.next_step(self.data,['CODEX_HOME 불일치']), 'restart')
            self.assertEqual(mg.next_step(self.data,['CODEX_HOME 불일치'],False), 'retry')
        with patch.object(mg.localrig,'blocked_items',return_value=[{}]):
            self.assertEqual(mg.next_step(self.data,['진행·보류 작업 확인 필요']), 'blocked')

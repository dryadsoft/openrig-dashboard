"""Codex-specific proof of a resumable conversation."""
import os
import subprocess

import localrig
from runtime_base import Runtime

RUNTIMES = {'codex': Runtime('codex', 'Codex', 'codex_id',
                              frozenset({'inspect', 'wake', 'sleep', 'batch', 'continuity', 'update'}))}


def live_codex_identity(row, cancel):
    """Verify the pane, process ancestry and native conversation, even on a fresh verdict."""
    evidence = (row.get('identityVerdict') or {}).get('evidence') or {}
    token = row.get('resumeToken')
    pane = evidence.get('registeredPane')
    root = evidence.get('observedPanePid')
    pid = evidence.get('observedPid')
    if (row.get('runtime') != 'codex' or row.get('resumeType') != 'codex_id'
            or not token or not pane or not root or not pid):
        return False
    try:
        target = '=' + row['canonicalSessionName']
        panes = localrig.run('tmux','list-panes','-s','-t',target,'-F',
                             '#{pane_id} #{pane_pid}',on_wait=cancel)
        if panes.splitlines() != [f'{pane} {root}']:
            return False
        argv = localrig.run('ps','-ww','-p',str(pid),'-o','command=',on_wait=cancel).split()
        if not argv or os.path.basename(argv[0]) != 'codex':
            return False
        # ps flattens quoted configuration. A word in the embedded role text
        # is not a subcommand. Use the native plan for ambiguous launches.
        position = argv.index('resume') if 'resume' in argv else None
        if position and not any('developer_instructions=' in arg for arg in argv[:position]):
            if argv[position+1:][:1] != [token]:
                return False
        else:
            # A fresh start can have a verified native log binding without a resume argument.
            plan = localrig.rig('seat','restart',row['canonicalSessionName'],
                                '--keep-conversation','--plan',on_wait=cancel)
            if (plan.get('ok') is not True or plan.get('planOnly') is not True
                    or plan.get('pane') != pane or plan.get('conversationId') != token
                    or (plan.get('oldProcess') or {}).get('pid') != pid):
                return False
        parents = dict(line.split() for line in localrig.run(
            'ps','-axo','pid=,ppid=',on_wait=cancel).splitlines() if line.strip())
        current = str(pid)
        for _ in range(16):
            if current == str(root):
                return True
            current = parents[current]
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        return False
    return False

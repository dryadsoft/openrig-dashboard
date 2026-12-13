import unittest,os,pty,select,signal,termios,time
from unittest.mock import patch
import dashboard as d

class Tests(unittest.TestCase):
    def test_policy(self):
        self.assertEqual(len(d.keys),11)
        seats,jobs,usage=d.snapshot()
        for team,node in d.leads.items():
            with self.assertRaises(d.Notice):
                d.can_stop((team,node))
        self.assertTrue(usage)
        self.assertEqual(d.clip('가나다',5),'가나')

    def test_assign(self):
        with patch.object(d,'verified',return_value={'sessionStatus':'running','startupStatus':'ready'}),patch.object(d.subprocess,'run') as call:
            d.assign(d.keys[0],'시장 조사 $(echo test)','dashboard-test')
            self.assertIn('research-lead@research',call.call_args.args[0])
            self.assertEqual(call.call_args.kwargs['input'],'시장 조사 $(echo test)')
            with self.assertRaises(d.Notice): d.assign(d.keys[1],'bad','test')
            self.assertEqual(call.call_count,1)

    def test_busy(self):
        with patch.object(d,'verified',return_value={'lifecycleState':'running','sessionStatus':'running','startupStatus':'ready','activity':'working'}):
            with self.assertRaises(d.Notice): d.can_stop(d.keys[1])

    def test_pty(self):
        child,fd=pty.fork()
        if not child:
            os.environ['TERM']='xterm-256color'
            termios.tcsetwinsize(0,(26,95))
            os.execv('/usr/bin/python3',['python3',str(d.Path(d.__file__))])
        def waitfor(s,timeout=8):
            buf=b''
            end=time.monotonic()+timeout
            while time.monotonic()<end:
                if select.select([fd],[],[],0.25)[0]:
                    buf+=os.read(fd,65536)
                    if s.encode() in buf: return
            self.fail('screen timeout '+s)
        try:
            waitfor('Research Lead')
            os.write(fd,b'j')
            waitfor('market')
            os.write(fd,b'q')
            waitfor('작업 입력')
            os.write(fd,'입력 확인'.encode())
            waitfor('입')
            os.write(fd,b'\x1b')
            waitfor('research-market')
            os.write(fd,b'\t')
            waitfor('보류')
            os.write(fd,b'\t')
            waitfor('research-market')
            os.write(fd,b'k')
            waitfor('lead')
            os.write(fd,b'\r')
            time.sleep(2)
            clients=d.policy['run']('tmux','list-clients','-F','#{session_name}')
            self.assertIn('research-lead@research',clients)
            os.write(fd,b'\x1d')
            waitfor('돌아왔습니다')
            os.write(fd,b'x')
        finally:
            os.close(fd)
            os.waitpid(child,0)
if __name__=='__main__': unittest.main()

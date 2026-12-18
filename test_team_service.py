import plistlib
from pathlib import Path
import unittest

from team_service import render


class ServiceTests(unittest.TestCase):
    def test_mac_timer_never_bootstraps(self):
        config=plistlib.loads(render('darwin',Path('/repo 1'),'/python','/bin').encode())
        self.assertEqual(config['ProgramArguments'],['/python','-B','/repo 1/team_manager.py','serve','--once','--teams','3','--seats','13'])
        self.assertEqual(config['EnvironmentVariables'],{'PATH':'/bin'})

    def test_linux_user_service(self):
        unit=render('linux',Path('/repo 1'),'/python','/bin')
        self.assertIn('"/repo 1/team_manager.py" "serve"',unit)
        self.assertNotIn('bootstrap',unit)
        self.assertNotIn('--once',unit)

    def test_runtime_watcher_is_separate_and_opt_in(self):
        args = (Path('/repo 1'),'/python','/bin')
        mac = plistlib.loads(render('darwin',*args,runtime=True).encode())
        self.assertEqual(mac['ProgramArguments'][-1],'watch')
        self.assertTrue(mac['KeepAlive'])
        self.assertIn('compatibility',mac['Label'])
        linux = render('linux',*args,runtime=True,promote=True)
        self.assertIn('"/repo 1/runtime_compat.py" "watch" "--promote"',linux)
        with self.assertRaises(ValueError):
            render('linux',*args,promote=True)

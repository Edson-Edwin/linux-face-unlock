"""Mode transitions on a simulated systemd manager; never access the real system bus."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import execution_mode as profiles


class ExecutionModes(unittest.TestCase):
    def setUp(self):
        self.states = {u: dict(LoadState='loaded', ActiveState='inactive', UnitFileState='disabled')
                       for u in profiles.UNITS}
        self.fail_once = None
        self.mock = patch.object(profiles, 'ctl', side_effect=self.systemctl).start()
        self.addCleanup(patch.stopall)

    def systemctl(self, command, *args):
        if command == 'daemon-reload':
            return ''
        unit = args[-1]
        state = self.states[unit]
        if command == 'show':
            return '\n'.join(f'{k}={v}' for k, v in state.items())
        if (command, unit) == self.fail_once:
            self.fail_once = None
            raise subprocess.CalledProcessError(1, [command, unit])
        if command in ('enable', 'disable'):
            state['UnitFileState'] = 'enabled' if command == 'enable' else 'disabled'
        if command == 'start' or '--now' in args:
            state['ActiveState'] = 'active'
            if unit.endswith('.service'):
                self.states[unit.replace('.service', '.socket')]['ActiveState'] = 'active'
        elif command == 'stop':
            state['ActiveState'] = 'inactive'
        return ''

    def test_round_trip(self):
        for profile in ('persistent', 'ondemand', 'oneshot'):
            profiles.select(profile)
            self.assertEqual({u for u, s in self.states.items() if s['UnitFileState'] == 'enabled'},
                             {profiles.PROFILES[profile]} if profile != 'oneshot' else set())
            if profile == 'oneshot':
                self.assertTrue(all(s['ActiveState'] == 'inactive' for s in self.states.values()))
        self.assertEqual(len(self.states), 4)

    def test_failed_switch_restores_previous_profile(self):
        profiles.select('ondemand')
        before = {u: s.copy() for u, s in self.states.items()}
        self.fail_once = ('stop', profiles.PROFILES['ondemand'])
        with self.assertRaises(subprocess.CalledProcessError):
            profiles.select('persistent')
        self.assertEqual(self.states, before)

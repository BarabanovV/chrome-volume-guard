import importlib.util
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


spec = importlib.util.spec_from_file_location('guard', Path(__file__).with_name('chrome-volume-guard.py'))
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def stream(app='Slack', gain=.015625, serial=31, **props):
    return {'id': 7, 'type': 'PipeWire:Interface:Node', 'info': {
        'props': {'media.class': 'Stream/Output/Audio', 'application.name': app,
                  'object.serial': serial, **props},
        'params': {'Props': [{'volume': gain, 'channelVolumes': [.35, 1.7], 'mute': True}]}}}


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.journal = Mock()
        self.worker = guard.Guard(journal=self.journal)
        self.addCleanup(self.worker.selector.close)
        self.worker.graph = {7: stream()}

    def test_waits_indefinitely_when_idle(self):
        with patch.object(guard, 'find_helpers', return_value=[]), \
                patch.object(guard.subprocess, 'Popen'), \
                patch.object(self.worker.selector, 'register'), \
                patch.object(self.worker.selector, 'select', side_effect=InterruptedError) as select:
            with self.assertRaises(InterruptedError):
                self.worker.run()
            select.assert_called_once_with(None)

    def test_waits_for_both_capture_and_last_helper(self):
        capture = stream('Chromium input', **{'media.class': 'Stream/Input/Audio',
                                              'application.process.binary': 'ChatGPT'})
        capture['id'] = 8
        self.worker.update([capture, stream()])
        self.assertTrue(self.worker.dictating)
        self.assertIsNone(self.worker.deadline)
        self.worker.helpers = {1: 10, 2: 11}
        self.worker.update([{'id': 8, 'info': None}])
        self.worker.helpers.pop(1)
        self.worker.observe()
        self.assertIsNone(self.worker.deadline)
        self.worker.helpers.clear()
        self.worker.observe()
        self.assertIsNotNone(self.worker.deadline)
        self.worker.update([capture])
        self.assertIsNone(self.worker.deadline)
        self.worker.update([{'id': 8}])
        self.assertIsNotNone(self.worker.deadline)

    def test_only_suspect_playback_schedules_a_check_outside_dictation(self):
        self.worker.update([stream(gain=1)])
        self.worker.update([stream('Voice app', **{'media.class': 'Stream/Input/Audio'})])
        self.worker.update([{'id': 7}])
        self.assertIsNone(self.worker.deadline)
        self.worker.update([stream('Slack', gain=.25, serial=41)])
        due = self.worker.deadline
        self.assertIsNotNone(due)
        self.worker.update([{'id': 7, 'info': {'params': {'Props': [{'volume': .0625}]}}}])
        self.assertEqual(self.worker.deadline, due)

    def test_helper_found_at_final_check_triggers_recovery_on_exit(self):
        with patch.object(guard, 'find_helpers', return_value=[11]), \
                patch.object(self.worker, 'watch_helper', side_effect=lambda pid: self.worker.helpers.update({pid: 12})), \
                patch.object(guard, 'fresh_graph') as fresh:
            self.worker.reconcile()
            fresh.assert_not_called()
        self.assertTrue(self.worker.dictating)
        self.worker.helpers.clear()
        self.worker.observe()
        self.assertIsNotNone(self.worker.deadline)

    def test_application_playback_and_role_streams(self):
        for app in ('Slack', 'Telegram Desktop', 'Google Chrome', 'Chromium', 'Music player'):
            for gain in (.25, .0625, .015625, .003906, .000976, .000004, .000001):
                with self.subTest(app=app, gain=gain):
                    self.assertTrue(guard.needs_repair(stream(app, gain), {}))
        self.assertTrue(guard.needs_repair(stream(None, **{'media.role': 'Notification'}), {}))

    def test_other_levels_including_silence(self):
        for gain in (0, .2499, .15, .0375, .4, 1, 1.2, -1, None, float('nan')):
            self.assertFalse(guard.needs_repair(stream(gain=gain), {}))
        self.assertTrue(guard.needs_repair(stream('Google Chrome', 0), {}))

    def test_excluded_nodes_and_diagnostic_probe(self):
        for props in ({'media.class': 'Audio/Sink'}, {'media.class': 'Stream/Input/Audio'},
                      {'node.virtual': True}, {'node.passive': 'true'}, {'state.restore-props': False},
                      {'application.process.binary': 'ChatGPT'}, {'media.role': guard.PROBE}):
            self.assertFalse(guard.needs_repair(stream(**props), {}))
        for name in ('Codex', 'ChatGPT', guard.PROBE):
            self.assertFalse(guard.needs_repair(stream(name), {}))
        owner = {'info': {'props': {'application.process.binary': 'ChatGPT'}}}
        self.assertFalse(guard.needs_repair(stream('Chromium', **{'client.id': 9}), {9: owner}))

    @patch.object(guard, 'find_helpers', return_value=[])
    @patch.object(guard, 'fresh_graph')
    @patch.object(guard.subprocess, 'run')
    def test_only_scalar_and_verified_result(self, run, fresh, helpers):
        fresh.side_effect = [self.worker.graph, {7: stream(gain=1)}]
        self.worker.reconcile()
        command = run.call_args.args[0]
        self.assertEqual(command[:-1], ['pw-cli', 'set-param', '7', 'Props'])
        self.assertEqual(json.loads(command[-1]), {'volume': 1.0})
        self.assertEqual(self.journal.record.call_args.args, ('repair',))
        self.assertEqual(self.journal.record.call_args.kwargs['category'], 'slack')

    @patch.object(guard, 'find_helpers', return_value=[])
    @patch.object(guard, 'fresh_graph')
    @patch.object(guard.subprocess, 'run')
    def test_recheck_serial_gain_and_recording(self, run, fresh, helpers):
        capture = stream('Chromium input', **{'media.class': 'Stream/Input/Audio',
                                              'application.process.binary': 'Codex'})
        for current in ({}, {7: stream(serial=32)}, {7: stream(gain=.25)}, {7: stream(gain=1)},
                        {7: stream('ChatGPT')}, {7: stream(), 8: capture}):
            fresh.return_value = current
            self.worker.reconcile()
        self.worker.helpers = {11: 12}
        fresh.return_value = self.worker.graph
        self.worker.reconcile()
        run.assert_not_called()

    @patch.object(guard, 'find_helpers', return_value=[])
    @patch.object(guard, 'fresh_graph')
    @patch.object(guard.subprocess, 'run')
    def test_disappearing_stream_is_not_a_verified_repair(self, run, fresh, helpers):
        fresh.side_effect = [self.worker.graph, {}, self.worker.graph]
        self.worker.reconcile()
        self.assertEqual(self.journal.record.call_args.args, ('repair_unverified',))
        run.side_effect = subprocess.CalledProcessError(1, 'pw-cli')
        self.worker.reconcile()
        self.assertEqual(self.journal.record.call_args.args, ('repair_unverified',))

    def test_browser_stats_stay_browser_only(self):
        self.worker.observe()
        self.journal.activity.assert_called_once_with(False, set())
        self.worker.update([stream('Google Chrome')])
        self.journal.activity.assert_called_with(False, {31})


if __name__ == '__main__':
    unittest.main()

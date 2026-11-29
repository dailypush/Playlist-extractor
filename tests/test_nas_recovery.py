from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from playlist_extractor import nas_recovery as nas


class NasRecoveryTests(unittest.TestCase):
    def test_automount_alone_is_not_a_ready_share(self):
        with tempfile.TemporaryDirectory() as directory:
            table = Path(directory) / 'mounts'
            table.write_text('systemd /mnt/playlist-videos autofs rw 0 0\n')
            self.assertFalse(nas.mounted(nas.MOUNT, table))
            table.write_text('//nas/share /mnt/playlist-videos cifs ro 0 0\n')
            self.assertTrue(nas.mounted(nas.MOUNT, table))
            table.write_text('//nas/share /mnt/my\\040videos smb3 ro 0 0\n')
            self.assertTrue(nas.mounted(Path('/mnt/my videos'), table))

    def test_manual_stop_or_finished_service_is_left_alone(self):
        with patch.object(nas, 'command', return_value='inactive') as cmd, patch.object(nas, 'mounted') as mounted:
            self.assertEqual(nas.recover('nas'), 'scanner_inactive')
        self.assertEqual(cmd.call_count, 1)
        mounted.assert_not_called()

    def test_healthy_mount_is_never_restarted(self):
        with patch.object(nas, 'command', return_value='active') as cmd, patch.object(nas, 'mounted', return_value=True):
            self.assertEqual(nas.recover('nas'), 'mounted')
        self.assertEqual(cmd.call_count, 1)

    def test_nas_offline_does_not_attempt_mount(self):
        with patch.object(nas, 'command', side_effect=['active', 'failed', 'failed']) as cmd, patch.object(nas, 'mounted', return_value=False), patch.object(nas, 'nas_probe', return_value=False):
            self.assertEqual(nas.recover('nas'), 'nas_unavailable')
        self.assertTrue(all(c.args[0] == 'show' for c in cmd.call_args_list))

    def test_start_limit_failure_recovers_after_nas_returns(self):
        with patch.object(nas, 'command', side_effect=['active', 'failed', 'failed', '', '', '', '']) as cmd, patch.object(nas, 'mounted', side_effect=[False, True]), patch.object(nas, 'nas_probe', return_value=True):
            self.assertEqual(nas.recover('nas'), 'restored')
        self.assertEqual([c.args for c in cmd.call_args_list[3:]], [
            ('reset-failed', nas.MOUNT_UNIT), ('reset-failed', nas.AUTOMOUNT_UNIT),
            ('start', nas.AUTOMOUNT_UNIT), ('start', nas.MOUNT_UNIT)])
        self.assertEqual(cmd.call_args.kwargs['timeout'], 40)

    def test_in_progress_mount_is_left_alone(self):
        with patch.object(nas, 'command', side_effect=['active', 'activating', 'active']) as cmd, patch.object(nas, 'mounted', return_value=False), patch.object(nas, 'nas_probe') as probe:
            self.assertEqual(nas.recover('nas'), 'mount_busy')
        probe.assert_not_called()
        self.assertEqual(cmd.call_count, 3)

    def test_failed_mount_is_reported_without_reboot_or_scanner_restart(self):
        with patch.object(nas, 'command', side_effect=['active', 'inactive', 'active', '', subprocess.TimeoutExpired('systemctl', 40)]) as cmd, patch.object(nas, 'mounted', return_value=False), patch.object(nas, 'nas_probe', return_value=True):
            self.assertEqual(nas.main(['--nas-host', 'nas']), 1)
        self.assertFalse(any('reboot' in c.args or 'restart' in c.args for c in cmd.call_args_list))

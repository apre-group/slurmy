"""SSH helpers: OpenSSH advisories are not errors, and dropped connections are retried."""
import _bootstrap  # noqa: F401 -- support direct unittest discovery
import subprocess
import unittest
from unittest.mock import patch

import slurm_api
import ssh_transport


def completed(code, stderr=''):
    return subprocess.CompletedProcess([], code, '', stderr)


class SSHTransportTests(unittest.TestCase):
    def test_post_quantum_warning_banner_is_not_part_of_the_error(self):
        stderr = ('** WARNING: connection is not using a post-quantum key exchange algorithm.\n'
                  '** This session may be vulnerable to "store now, decrypt later" attacks.\n'
                  '** The server may need to be upgraded. See https://openssh.com/pq.html\n'
                  'Connection closed by 128.130.194.213 port 22\n')
        self.assertEqual(ssh_transport.without_banners(stderr), 'Connection closed by 128.130.194.213 port 22')
        self.assertEqual(ssh_transport.without_banners('** WARNING only\n'), '')

    def test_quiet_option_is_only_the_supported_warning_switch(self):
        self.assertIn(ssh_transport.quiet_options(), ([], ['-o', 'WarnWeakCrypto=no-pq-kex']))
        self.assertEqual(ssh_transport.connection_options()[:len(ssh_transport.quiet_options())], ssh_transport.quiet_options())

    def test_ssh_failures_are_retried_but_remote_failures_are_not(self):
        with patch.object(ssh_transport.subprocess, 'run', side_effect=[completed(255, 'Connection closed'), completed(0)]) as run, \
             patch('time.sleep') as sleep:
            self.assertEqual(ssh_transport.run_ssh(['ssh', 'host', 'true']).returncode, 0)
        self.assertEqual(run.call_count, 2); sleep.assert_called_once_with(1)
        with patch.object(ssh_transport.subprocess, 'run', return_value=completed(1, 'sinfo: error')) as run, patch('time.sleep'):
            self.assertEqual(ssh_transport.run_ssh(['ssh', 'host', 'sinfo']).returncode, 1)
        self.assertEqual(run.call_count, 1)
        with patch.object(ssh_transport.subprocess, 'run', return_value=completed(255, 'Connection closed')) as run, patch('time.sleep'):
            self.assertEqual(ssh_transport.run_ssh(['ssh', 'host', 'true']).returncode, 255)
        self.assertEqual(run.call_count, 3)

    def test_account_limit_does_not_cache_a_dropped_connection(self):
        slurm_api._account_limits.clear()
        with patch.object(slurm_api.subprocess, 'run', return_value=completed(255, 'Connection closed')), patch('time.sleep'):
            self.assertIsNone(slurm_api.account_limit('ssh-retry-host', 'cpuopt', 'CPU-amd'))
        self.assertNotIn(('ssh-retry-host', 'cpuopt', 'CPU-amd'), slurm_api._account_limits)


if __name__ == '__main__':
    unittest.main()

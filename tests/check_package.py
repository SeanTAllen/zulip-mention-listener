"""Run the portable process contracts against an extracted macOS or Windows package."""

import hashlib
import os
import ssl
import subprocess
import unittest

from scripted_zulip import EXECUTABLE, ScriptedZulip, transport_env, write_profile
from test_contract import ExecutableContract


@unittest.skipUnless(os.name == "nt" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
                     "requires a disposable Windows runner")
class WindowsTrustStore(ScriptedZulip):
    def test_native_root(self):
        write_profile(self.path, self.site)

        def listen(**settings):
            return subprocess.run([EXECUTABLE, "--profile", self.path], env=transport_env(**settings),
                                  capture_output=True, text=True, timeout=8)

        self.assertIn("certificate verification", listen().stderr)
        self.assertEqual(self.server.seen, [])
        der = ssl.PEM_cert_to_DER_cert(self.cert.read_text())
        thumbprint = hashlib.sha1(der).hexdigest()
        subprocess.run(["certutil", "-addstore", "Root", self.cert], check=True, timeout=20)
        self.addCleanup(subprocess.run, ["certutil", "-delstore", "Root", thumbprint], check=True, timeout=20)
        result = listen()
        self.assertEqual(result.returncode, 1)
        self.assertIn("HTTP 418", result.stderr)
        self.assertEqual(len(self.server.seen), 1)
        other = self.unrelated_ca()
        empty_dir = self.folder / "empty-ca-directory"
        empty_dir.mkdir()
        for profile_ca, settings in [(other, {}), (None, {"SSL_CERT_FILE": str(other)}),
                                     (None, {"SSL_CERT_DIR": str(empty_dir)})]:
            with self.subTest(profile_ca=profile_ca, settings=settings):
                self.server.seen.clear()
                write_profile(self.path, self.site, ca=profile_ca)
                self.assertIn("certificate verification", listen(**settings).stderr)
                self.assertEqual(self.server.seen, [])

        self.assertIn("HTTP 418", listen(SSL_CERT_FILE="", SSL_CERT_DIR="").stderr)
        self.assertEqual(len(self.server.seen), 1)


if __name__ == "__main__":
    if os.name == "nt":
        # The fixture has already resolved openssl. The listener must find its
        # bundled DLLs with only the Windows system directory on PATH.
        os.environ["PATH"] = os.path.join(os.environ["SystemRoot"], "System32")
    cases = (
        "test_cli_help_and_missing_option_value",
        "test_channel_filter_and_notice_format",
        "test_large_event_body_preserves_html_attributes",
        "test_https_proxy_selection",
        "test_profile_ca_overrides_environment",
        "test_untrusted_certificate",
        "test_certificate_must_match_host",
        "test_default_ca_file_from_environment",
        "test_shutdown_before_enrollment",
        "test_claude_switch_discards_the_previous_queue",
        "test_session_profiles_and_shutdown_during_poll",
        "test_codex_listener_waits_for_each_credit",
    )
    suite = unittest.TestSuite(ExecutableContract(name) for name in cases)
    if os.name == "nt":
        suite.addTest(WindowsTrustStore("test_native_root"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)

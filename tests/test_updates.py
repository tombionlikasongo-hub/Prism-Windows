"""Update checks use only test doubles. Never mutate the local registry."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from prism import updates


class UpdateTests(unittest.TestCase):
    def test_fixed_https_metadata_and_browser_destination(self):
        with (
            patch("prism.updates.http.client.HTTPSConnection") as connect,
            patch("prism.updates.webbrowser.open") as browser,
        ):
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps(
                {"tag_name": "v0.2.10", "html_url": "https://invalid.invalid"}
            ).encode()
            self.assertEqual(updates.latest(), "0.2.10")
            connect.assert_called_once_with("api.github.com", timeout=8)
            self.assertEqual(
                connect.return_value.request.call_args.args,
                ("GET", "/repos/tombionlikasongo-hub/Prism-Windows/releases/latest"),
            )
            browser.assert_not_called()
            updates.open_release()
            browser.assert_called_once_with(
                "https://github.com/tombionlikasongo-hub/Prism-Windows/releases/latest", new=2
            )
            response.status = 302
            with self.assertRaises(ValueError):
                updates.latest()
            response.status = 200
            for payload in [
                b'{"tag_name":"v9.0.1-beta"}',
                b'{"tag_name":"v9.0.1","draft":true}',
                b"X" * (updates.LIMIT + 1),
            ]:
                response.read.return_value = payload
                with self.assertRaises(ValueError):
                    updates.latest()
            self.assertGreater(updates.version("0.2.10"), updates.version("v0.2.3"))

    def test_daily_is_opt_in_and_rate_limited(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(updates, "check") as check:
            host = Mock()
            host.data = Path(folder)
            host.options.daily = False
            updates.check_daily(host)
            check.assert_not_called()
            self.assertFalse(list(host.data.iterdir()))
            host.options.daily = True
            updates.check_daily(host)
            updates.check_daily(host)
            check.assert_called_once()
            check.call_args.args[1]("0.9.0", True)
            host.post.assert_called_once()

    def test_registry_operations_are_explicit_and_current_user_only(self):
        registry = MagicMock()
        with (
            patch.dict(sys.modules, {"winreg": registry}),
            patch.object(updates, "_current", return_value=None) as current,
        ):
            registry.SetValueEx.assert_not_called()
            with patch.object(updates, "startup_command", return_value='"C:/Test App/Prism.exe"'):
                updates.set_login(True)
                registry.SetValueEx.assert_called_once()
                self.assertIs(registry.CreateKeyEx.call_args.args[0], registry.HKEY_CURRENT_USER)
                updates.set_login(False)
                registry.DeleteValue.assert_called_once()
                current.return_value = "other"
                with self.assertRaises(ValueError):
                    updates.set_login(True)

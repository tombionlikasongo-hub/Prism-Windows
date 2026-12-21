"""No environment credentials, real web requests, screenshots or Windows profile."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from prism import cloud, providers, vault


def reply(payload, status=200):
    response = Mock(status=status)
    response.read.return_value = json.dumps(payload).encode()
    return response


ANSWER = {"choices": [{"message": {"content": '{"kind":"answer","label":"完成"}'}}]}


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.seal = self.enterContext(patch.object(vault, "protect", side_effect=lambda data: data[::-1]))
        self.unseal = self.enterContext(patch.object(vault, "unprotect", side_effect=lambda data: data[::-1]))
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.local = self.enterContext(patch("http.client.HTTPConnection"))
        self.frame = Image.new("RGB", (20, 20))

    def test_fixed_hosts_and_independent_keys(self):
        hosts = {
            "openai": "api.openai.com",
            "anthropic": "api.anthropic.com",
            "gemini": "generativelanguage.googleapis.com",
            "openrouter": "openrouter.ai",
            "deepseek": "api.deepseek.com",
        }
        for code in hosts:
            providers.save(self.folder, code, "synthetic-credential-" + code)
        for code, host in hosts.items():
            with self.subTest(code=code):
                self.https.reset_mock()
                self.https.return_value.getresponse.return_value = reply(ANSWER)
                key = providers.session(self.folder, code, "sample-model")
                self.assertNotIn("synthetic", repr(key))
                proposal = cloud.propose(key(), "看看屏幕", self.frame, [])
                self.assertEqual(proposal.label, "完成")
                self.https.assert_called_once_with(host, timeout=22)
                args, kwargs = self.https.return_value.request.call_args
                self.assertEqual(args, ("POST", providers.SERVICES[code].path))
                self.assertEqual(
                    kwargs["headers"]["Authorization"], "Bearer " + "synthetic-credential-" + code
                )
                self.assertNotIn(b"synthetic", kwargs["body"])
                self.assertEqual(json.loads(kwargs["body"])["model"], "sample-model")
                self.https.return_value.close.assert_called_once()
        self.assertEqual(vault.Vault(self.folder).read(), "synthetic-credential-deepseek")
        self.local.assert_not_called()

    def test_wrong_credential_files_never_trigger_transport(self):
        providers.save(self.folder, "openrouter", "synthetic-other-credential")
        (self.folder / "openrouter.dat").rename(self.folder / "openai.dat")
        key = providers.session(self.folder, "openai", "sample")
        with self.assertRaises(ValueError):
            cloud.propose(key(), "看看屏幕", self.frame, [])
        with self.assertRaises(ValueError):
            providers.save(self.folder, "openai", "sk-or-" + "invalid-" * 3)
        with self.assertRaises(ValueError):
            cloud.balance(key())
        self.https.assert_not_called()
        self.local.assert_not_called()

    def test_no_automatic_request_no_cross_provider_fallback(self):
        vault.Vault(self.folder).save("synthetic-deepseek-credential")
        self.assertTrue(providers.ready(self.folder, "deepseek"))
        self.assertFalse(providers.ready(self.folder, "openai"))
        selected = providers.session(self.folder, "openai", "sample")
        with self.assertRaises(ValueError):
            selected()
        self.unseal.assert_not_called()
        self.https.assert_not_called()
        self.local.assert_not_called()

    def test_legacy_balance_rejects_other_services(self):
        with self.assertRaises(ValueError):
            cloud.balance("sk-or-" + "test-" * 4)
        self.https.assert_not_called()

    def test_unsupported_subscription_cannot_fall_back_to_an_api_key(self):
        # API access and an existing ChatGPT login have separate billing.
        # A configuration imported from another platform must not mix them.
        with patch("subprocess.Popen") as start:
            for provider in ("ChatGPT plan", "codex"):
                with self.subTest(provider=provider), self.assertRaises(ValueError):
                    providers.session(self.folder, provider, "default")
            start.assert_not_called()
        self.unseal.assert_not_called()
        self.https.assert_not_called()
        self.local.assert_not_called()

    def test_model_rules(self):
        for vendor, model in [
            ("bogus", "anything"),
            ("openai", ""),
            ("gemini", "https://another.example"),
            ("openrouter", "vendor/../private"),
            ("ollama", "test:cloud"),
            ("ollama", "cloud-model"),
            ("ollama", "vendor/model"),
            ("deepseek", "sk-fake-secret"),
        ]:
            with self.assertRaises(ValueError):
                providers.validate(vendor, model)
        providers.validate("openrouter", "vendor/model-v2:free")
        self.assertEqual(providers.session(self.folder).model, "deepseek-flash")

    def test_no_redirect_or_error_echo(self):
        code = "openai"
        value = "synthetic-credential-private"
        providers.save(self.folder, code, value)
        session = providers.session(self.folder, code, "sample")
        for status in (200, 301, 302, 307, 308, 401, 502):
            self.https.reset_mock()
            self.https.return_value.getresponse.return_value = reply({"error": value}, status)
            with self.assertRaises(ValueError) as err:
                cloud.propose(session(), "看看屏幕", self.frame, [])
            self.assertNotIn(value, str(err.exception))
            self.https.return_value.request.assert_called_once()
            self.https.return_value.close.assert_called_once()
        providers.delete(self.folder, code)
        self.assertFalse(providers.ready(self.folder, code))

    def test_loopback_requires_installed_vision_model_and_no_secret(self):
        local = providers.session(self.folder, "ollama")
        model = {
            "model_info": {"general.architecture": "sample"},
            "details": {"format": "gguf"},
            "capabilities": ["vision", "completion"],
        }
        self.local.return_value.getresponse.side_effect = [reply(model), reply(ANSWER)]
        self.assertEqual(cloud.propose(local(), "看看屏幕", self.frame, []).label, "完成")
        self.local.assert_called_once_with("127.0.0.1", 11434, timeout=55)
        first, second = self.local.return_value.request.call_args_list
        self.assertEqual(first.args, ("POST", "/api/show"))
        self.assertEqual(json.loads(first.kwargs["body"]), {"model": local.model})
        self.assertEqual(second.args, ("POST", "/v1/chat/completions"))
        for call in (first, second):
            self.assertNotIn("Authorization", call.kwargs["headers"])
        self.https.assert_not_called()
        self.unseal.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_remote_ollama_alias_gets_no_frame(self):
        local = providers.session(self.folder, "ollama", "alias")
        for metadata in [
            {"remote_model": "foo"},
            {"remote_host": "example.test"},
            {},
            {"capabilities": []},
        ]:
            self.local.reset_mock()
            self.local.return_value.getresponse.return_value = reply(
                {"model_info": {"a": 1}, "details": {"format": "gguf"}, "capabilities": ["vision"]} | metadata
                if metadata
                else {}
            )
            with self.assertRaises(ValueError):
                cloud.propose(local(), "看看屏幕", self.frame, [])
            self.local.return_value.request.assert_called_once()
            body = self.local.return_value.request.call_args.kwargs["body"]
            self.assertEqual(json.loads(body), {"model": "alias"})
        self.https.assert_not_called()


class SettingsTests(unittest.TestCase):
    def test_switching_services_clears_unsaved_key_and_model(self):
        import tkinter as tk
        from tkinter import ttk
        from types import SimpleNamespace

        from prism import panel, provider_ui

        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(root.destroy)
        root.withdraw()
        page = tk.Frame(root, bg=panel.PANE)
        advanced = object.__new__(panel.Advanced)
        advanced.host = SimpleNamespace(data=Path(self.enterContext(tempfile.TemporaryDirectory())))
        advanced.vars = {"provider": tk.StringVar(root, "deepseek"), "model": tk.StringVar(root, "sample")}
        advanced.units = 1.0
        advanced.font = ("Arial", 11)
        provider_ui.build(advanced, page)

        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)

        combo = next(w for w in widgets(page) if isinstance(w, ttk.Combobox))
        entry = next(w for w in widgets(page) if isinstance(w, tk.Entry) and w.cget("show"))
        for code in ("openai", "openrouter", "ollama"):
            entry.insert(0, "synthetic-only")
            combo.set(providers.name(code))
            combo.event_generate("<<ComboboxSelected>>")
            root.update_idletasks()
            self.assertEqual(advanced.vars["provider"].get(), code)
            self.assertEqual(advanced.vars["model"].get(), "")
            self.assertEqual(entry.get(), "")
        self.assertEqual(list(advanced.host.data.iterdir()), [])

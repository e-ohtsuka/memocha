"""実データやレジストリに触れず、開発版と通常使用の境界を確認する。"""

import io
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import memocha
import memocha_bridge as bridge


class TemporaryProfiles(unittest.TestCase):
    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        self.temp = Path(contexts.enter_context(tempfile.TemporaryDirectory()))
        self.local = self.temp / "local"
        self.roaming = self.temp / "roaming"
        self.local.mkdir()
        self.roaming.mkdir()
        contexts.enter_context(patch.dict(os.environ, LOCALAPPDATA=str(self.local), APPDATA=str(self.roaming)))
        contexts.enter_context(patch.object(Path, "home", return_value=self.local))
        if sys.platform == "win32":
            self.dev = self.local / "MemoCha-dev"
            self.production = self.roaming / "MemoCha"
        else:
            self.dev = self.local / ".memocha-dev"
            self.production = self.local / ".memocha"


class DesktopLaunchTests(TemporaryProfiles):
    def test_source_launcher_roots_are_separate_and_do_not_create_directories(self):
        launches = []
        with patch.object(sys, "frozen", False, create=True), patch.object(memocha, "DEVELOPMENT", True), \
                patch.object(memocha, "main", side_effect=lambda: launches.append(memocha.app_data_dir())):
            for flags in ([], ["--production"], []):
                with patch.object(sys, "argv", ["start_memocha.py", *flags]):
                    runpy.run_module("start_memocha", run_name="__main__")
        self.assertEqual(launches, [self.dev, self.production, self.dev])
        self.assertFalse(self.dev.exists())
        self.assertFalse(self.production.exists())

    def test_frozen_default_keeps_the_existing_profile(self):
        with patch.object(sys, "frozen", True, create=True), patch.object(memocha, "DEVELOPMENT", True), \
                patch.object(memocha, "main", side_effect=memocha.app_data_dir) as start, \
                patch.object(memocha, "app_data_directory", wraps=bridge.app_data_directory) as profile:
            memocha.launch([])
        start.assert_called_once_with()
        profile.assert_called_once_with(development=False)

    def test_source_mode_requires_the_exact_production_flag(self):
        with patch.object(sys, "frozen", False, create=True), patch.object(memocha, "DEVELOPMENT", True), \
                patch.object(memocha, "main") as start, redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as exit_status:
            memocha.launch(["--prod"])
        self.assertEqual(exit_status.exception.code, 2)
        start.assert_not_called()

    def test_failed_development_validation_stops_before_the_gui(self):
        with patch.object(memocha, "DEVELOPMENT", True), \
                patch.object(memocha, "development_data_dir", side_effect=RuntimeError("invalid dev path")), \
                patch.object(memocha, "MemoChaApp") as app, patch.object(sys, "addaudithook") as audit, \
                self.assertRaises(RuntimeError):
            memocha.main()
        app.assert_not_called()
        audit.assert_not_called()
        self.assertFalse(self.production.exists())

    def test_development_does_not_open_autostart_or_cloud_settings(self):
        with patch.object(memocha, "DEVELOPMENT", True), \
                patch.object(memocha, "_windows_registry") as registry, \
                patch.object(memocha, "load_cloud_config") as cloud_config, \
                patch.object(memocha, "load_sync_settings") as sync_config:
            self.assertFalse(memocha.autostart_enabled())
            for enabled in (False, True):
                with self.assertRaises(PermissionError):
                    memocha.set_autostart(enabled)
            memocha.MemoChaApp._start_cloud_receiver(None)
            memocha.MemoChaApp._start_sync_client(None)
        registry.assert_not_called()
        cloud_config.assert_not_called()
        sync_config.assert_not_called()

    def test_development_cannot_bind_the_production_port(self):
        with patch.object(memocha, "DEVELOPMENT", True), \
                patch.object(memocha.tk.Tk, "__init__") as initialize, self.assertRaises(ValueError):
            memocha.MemoChaApp(bridge_port=bridge.PRODUCTION_BRIDGE_PORT)
        initialize.assert_not_called()

    def test_source_autostart_retains_explicit_normal_mode(self):
        interpreter = self.temp / "pythonw.exe"
        interpreter.touch()
        launcher = Path(memocha.__file__).resolve().with_name("start_memocha.py")
        with patch.object(sys, "frozen", False, create=True), \
                patch.object(sys, "executable", str(self.temp / "python.exe")):
            command = memocha._autostart_command()
        self.assertEqual(command, subprocess.list2cmdline([str(interpreter.resolve()), str(launcher), "--production"]))


class LocalBridgeLaunchTests(TemporaryProfiles):
    def test_standalone_default_uses_dev_profile_and_dev_port(self):
        with patch.object(bridge, "make_server") as create_server, \
                patch.object(bridge, "load_or_create_token", return_value="dummy-test-token") as token, \
                patch.object(sys, "addaudithook") as audit, redirect_stdout(io.StringIO()):
            bridge.main([])
        inbox, supplied_token = create_server.call_args.args
        self.assertEqual(inbox.directory, self.dev)
        self.assertEqual(supplied_token, "dummy-test-token")
        self.assertEqual(create_server.call_args.kwargs, {"port": bridge.DEVELOPMENT_BRIDGE_PORT})
        self.assertEqual(bridge.MemoChaInbox().directory, self.dev)
        token.assert_called_once_with(self.dev)
        audit.assert_called_once_with(bridge.block_development_network)
        self.assertFalse(self.production.exists())

    def test_standalone_rejects_production_port_and_mode_before_opening_paths(self):
        for arguments in (["--port", "8765"], ["--production"]):
            with self.subTest(arguments=arguments), redirect_stderr(io.StringIO()), \
                    patch.object(bridge, "development_data_dir") as path, self.assertRaises(SystemExit) as exit_status:
                bridge.main(arguments)
            self.assertEqual(exit_status.exception.code, 2)
            path.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "LOCALAPPDATA is a Windows setting")
    def test_standalone_invalid_dev_path_exits_without_falling_back(self):
        with patch.dict(os.environ, LOCALAPPDATA="invalid-relative"), \
                patch.object(bridge, "load_or_create_token") as token, \
                patch.object(bridge, "make_server") as server, redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as exit_status:
            bridge.main([])
        self.assertEqual(exit_status.exception.code, 1)
        token.assert_not_called()
        server.assert_not_called()
        self.assertFalse(self.production.exists())

    @unittest.skipUnless(sys.platform == "win32", "LOCALAPPDATA is a Windows setting")
    def test_dev_profile_cannot_be_nested_inside_production_profile(self):
        with patch.dict(os.environ, LOCALAPPDATA=str(self.production)), \
                patch.object(bridge, "_development_path_stat") as inspect_path, self.assertRaises(RuntimeError):
            bridge.development_data_dir()
        inspect_path.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows path handling")
    def test_ambiguous_profile_paths_fail_before_access(self):
        for overrides in ({"APPDATA": "relative"}, {"LOCALAPPDATA": f"{self.local}."},
                          {"LOCALAPPDATA": f"{self.local}:stream"}):
            with (
                self.subTest(variable=next(iter(overrides))),
                patch.dict(os.environ, overrides),
                patch.object(bridge, "_development_path_stat") as inspect_path,
            ):
                with self.assertRaises(RuntimeError):
                    bridge.development_data_dir()
                inspect_path.assert_not_called()

    def test_dev_profile_rejects_hardlinks_to_other_data(self):
        self.dev.mkdir()
        synthetic = self.temp / "synthetic-data.json"
        synthetic.touch()
        os.link(synthetic, self.dev / "memos.json")
        with self.assertRaises(RuntimeError):
            bridge.development_data_dir()
        self.assertFalse(self.production.exists())

    def test_development_network_guard_blocks_outgoing_socket_events_only(self):
        for event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                      "socket.gethostbyaddr", "socket.getnameinfo", "socket.sendto", "socket.sendmsg"):
            with self.subTest(event=event), self.assertRaises(PermissionError):
                bridge.block_development_network(event, ())
        bridge.block_development_network("socket.bind", ())

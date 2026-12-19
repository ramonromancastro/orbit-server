import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock


def load_manager():
    code = (Path(__file__).resolve().parents[1] / "orbitctl").read_text()
    namespace = {}
    exec(compile(code.rsplit("\ntry:\n    main()", 1)[0], "orbitctl", "exec"), namespace)
    return namespace


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.manager = load_manager()

    def test_arguments_and_auto(self):
        parser = self.manager["parser"]()
        for action in ("start", "stop", "restart"):
            self.assertEqual(parser.parse_args([action]).action, action)
        self.assertEqual(parser.parse_args(["versions"]).action, "versions")
        self.assertEqual(parser.parse_args(["adopt", "--dry-run"]).action, "adopt")
        self.assertFalse(hasattr(parser.parse_args(["update"]), "port"))
        self.assertEqual(parser.parse_args(["update", "--port", "8080"]).port, "8080")
        workers = self.manager["resolve_auto"]({"ORBIT_WORKERS": "auto"})["ORBIT_WORKERS"]
        self.assertGreater(int(workers), 1)

    def test_color_options_and_output(self):
        parser = self.manager["parser"]()
        for args in (["--no-color", "status"], ["status", "--no-color"],
                     ["users", "list", "--no-color"]):
            self.assertTrue(parser.parse_args(args).no_color)
        self.assertFalse(parser.parse_args(["status"]).no_color)
        output = io.StringIO()
        with patch.dict(self.manager, {"COLOR": True}), contextlib.redirect_stdout(output):
            self.manager["message"]("Success", "Done")
        self.assertIn("\033[32mSuccess\033[0m", output.getvalue())
        output = io.StringIO()
        with patch.dict(self.manager, {"COLOR": False}), contextlib.redirect_stdout(output):
            self.manager["table"](["name", "status"], [["orbit", "active"]])
        self.assertIn("| orbit | active |", output.getvalue())
        self.assertNotIn("\033", output.getvalue())

    def test_check_update_semver_and_prereleases(self):
        parse = self.manager["parse_semver"]
        self.assertLess(parse("1.0.0-beta.9"), parse("v1.0.0-beta.10"))
        self.assertLess(parse("1.0.0-rc.1"), parse("1.0.0"))
        self.assertEqual(parse("v1.0.0+build"), parse("1.0.0"))
        self.assertIsNone(parse("1.0.0-beta.01"))
        self.assertIsNone(parse("local"))
        tags = json.dumps([{"name": v} for v in ("v1.2.0", "v2.0.0-beta.1", "other")])
        state = {"installed": True, "version": "1.1.0"}
        output = io.StringIO()
        with patch.dict(self.manager, {"api": Mock(return_value=tags)}), contextlib.redirect_stdout(output):
            self.manager["check_update"](state)
        self.assertIn("v1.2.0", output.getvalue())
        self.assertNotIn("v2.0.0-beta.1", output.getvalue())
        output = io.StringIO()
        with patch.dict(self.manager, {"api": Mock(return_value=tags)}), contextlib.redirect_stdout(output):
            self.manager["check_update"](state, include_prerelease=True)
        self.assertIn("v2.0.0-beta.1", output.getvalue())

    def test_service_controls_and_logs(self):
        state = {"installed": True, "service_name": "orbit-server", "config_file": "missing-config"}
        command = Mock()
        with patch.dict(self.manager, {"run": command, "wait_service": Mock()}):
            self.manager["service_action"]("restart", state)
            command.assert_called_once_with("systemctl", "restart", "orbit-server")
            with tempfile.TemporaryDirectory() as directory:
                state["log_path"] = directory
                log = Path(directory) / "orbit-error.log"
                log.touch()
                args = self.manager["parser"]().parse_args(["logs", "--stream", "error", "-f", "-n", "25"])
                self.manager["show_logs"](args, state)
                command.assert_called_with("tail", "-n", "25", "-F", str(log))
                args = self.manager["parser"]().parse_args(["logs", "--journal"])
                self.manager["show_logs"](args, state)
                command.assert_called_with("journalctl", "--unit", "orbit-server", "--no-pager", "-n", "100")

    def test_status_reports_enablement_activity_and_pid(self):
        state = {"installed": True, "service_name": "orbit-server", "version": "v1",
                 "install_path": "/opt/orbit-server", "config_file": "/etc/default/orbit-server"}
        result = Mock(returncode=0, stdout="LoadState=loaded\nUnitFileState=enabled\n"
                      "ActiveState=active\nSubState=running\nMainPID=1234\n")
        output = io.StringIO()
        with patch.dict(self.manager, {"run": Mock(return_value=result)}), contextlib.redirect_stdout(output):
            self.manager["status"](state)
        self.assertIn("Enabled: yes (enabled)", output.getvalue())
        self.assertIn("Started: yes (active/running)", output.getvalue())
        self.assertIn("PID: 1234", output.getvalue())

        result.stdout = "LoadState=loaded\nUnitFileState=disabled\nActiveState=inactive\nSubState=dead\nMainPID=0\n"
        output = io.StringIO()
        with patch.dict(self.manager, {"run": Mock(return_value=result)}), contextlib.redirect_stdout(output):
            with self.assertRaisesRegex(RuntimeError, "inactive"):
                self.manager["status"](state)
        self.assertIn("Enabled: no (disabled)", output.getvalue())
        self.assertIn("Started: no (inactive/dead)", output.getvalue())
        self.assertIn("PID: -", output.getvalue())

    def test_cli_exit_codes(self):
        script = str(Path(__file__).resolve().parents[1] / "orbitctl")
        for args, expected in ((["--version"], 0), (["unknown-command"], 2)):
            result = subprocess.run([sys.executable, script, *args], capture_output=True)
            self.assertEqual(result.returncode, expected)

    def test_start_failure_propagates(self):
        state = {"installed": True, "service_name": "orbit-server", "config_file": "missing-config"}
        with patch.dict(self.manager, {"run": Mock(), "wait_service": Mock(side_effect=RuntimeError("not ready"))}):
            with self.assertRaisesRegex(RuntimeError, "not ready"):
                self.manager["service_action"]("start", state)

    def test_create_application_user_via_admin_api(self):
        args = self.manager["parser"]().parse_args(["users", "create", "alice", "--role", "operator"])
        request = Mock(side_effect=[
            {"token": "token", "role": "administrator"}, {"users": []}, {"status": "created"}
        ])
        prompts = Mock(side_effect=["admin-password", "a sufficiently long password"])
        overrides = {"local_api_url": lambda state: "http://127.0.0.1:8000",
                     "prompt_password": prompts, "api_request": request}
        output = io.StringIO()
        with patch.dict(self.manager, overrides), contextlib.redirect_stdout(output):
            self.manager["manage_users"](args, {"installed": True})
        request.assert_called_with("http://127.0.0.1:8000", "POST", "/api/v1/admin/users",
                                   {"username": "alice", "role": "operator",
                                    "password": "a sufficiently long password"}, "token")
        self.assertNotIn("password", output.getvalue())

    def test_cannot_delete_authenticated_admin(self):
        args = self.manager["parser"]().parse_args(["users", "delete", "admin", "--yes"])
        request = Mock(side_effect=[
            {"token": "token", "role": "administrator"},
            {"users": [{"id": "1", "username": "admin", "role": "administrator"}]}
        ])
        overrides = {"local_api_url": lambda state: "http://127.0.0.1:8000",
                     "prompt_password": lambda *a, **k: "password", "api_request": request}
        with patch.dict(self.manager, overrides), self.assertRaisesRegex(RuntimeError, "Cannot delete"):
            self.manager["manage_users"](args, {"installed": True})
        self.assertEqual(request.call_count, 2)

    def test_config_masks_secrets_and_updates_only_requested_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config"
            config.write_text("ORBIT_PORT=8000\nORBIT_WORKERS=4\nORBIT_API_TOKEN=secret\n")
            state = {"installed": True, "config_file": str(config), "service_name": "orbit-server"}
            parser = self.manager["parser"]()
            output = io.StringIO()
            overrides = {"active": lambda: True, "check_port": lambda *a: None,
                         "firewall": lambda port, owned: [*owned, port], "save_state": Mock()}
            with patch.dict(self.manager, overrides), contextlib.redirect_stdout(output):
                self.manager["manage_config"](parser.parse_args(["config", "get", "--api-token"]), state)
                self.manager["manage_config"](parser.parse_args(
                    ["config", "set", "--port", "8080", "--no-restart"]), state)
            self.assertNotIn("secret", output.getvalue())
            self.assertIn("********", output.getvalue())
            self.assertIn("ORBIT_PORT=8080", config.read_text())
            self.assertIn("ORBIT_WORKERS=4", config.read_text())
            self.assertTrue(state["pending_restart"])

    def test_config_restores_on_restart_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config"
            original = "ORBIT_PORT=8000\nORBIT_WORKERS=4\n"
            config.write_text(original)
            state = {"installed": True, "config_file": str(config), "service_name": "orbit-server"}
            overrides = {"active": lambda: True, "check_port": lambda *a: None,
                         "firewall": lambda port, owned: [*owned, port], "remove_firewall": lambda *a: [],
                         "run": Mock(side_effect=[RuntimeError("restart failed"), Mock()]), "save_state": Mock()}
            args = self.manager["parser"]().parse_args(["config", "set", "--port", "8080"])
            with patch.dict(self.manager, overrides), self.assertRaisesRegex(RuntimeError, "restart failed"):
                self.manager["manage_config"](args, state)
            self.assertEqual(config.read_text(), original)
            self.assertNotIn("pending_restart", state)

    def test_adopt_registers_without_modifying_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "app"
            (path / "venv/bin").mkdir(parents=True)
            (path / "venv/bin/gunicorn").touch()
            (path / "main.py").touch()
            (path / "requirements.txt").touch()
            (path / "VERSION").write_text("v1")
            config = Path("/etc/default/orbit-server")
            unit = root / "unit"
            content = (f"[Service]\nUser=orbit\nGroup=orbit\nWorkingDirectory={path}\n"
                       f"EnvironmentFile=-{config}\nExecStart={path / 'venv/bin/gunicorn'} main:app\n")
            unit.write_text(content)
            directory_info = SimpleNamespace(is_symlink=lambda: False, is_dir=lambda: True,
                                             stat=lambda: SimpleNamespace(st_uid=123))
            simulated_shutil = Mock(wraps=shutil)
            simulated_shutil.which.return_value = "present"
            save = Mock()
            overrides = {
                "UNIT": unit, "ROTATE": root / "rotate", "DATA": directory_info, "LOG": directory_info,
                "safe_path": Path, "trusted_file": lambda *a: None, "shutil": simulated_shutil,
                "pwd": SimpleNamespace(getpwnam=lambda *a: SimpleNamespace(pw_uid=123, pw_gid=456)),
                "grp": SimpleNamespace(getgrnam=lambda *a: SimpleNamespace(gr_gid=456)),
                "save_state": save,
            }
            args = argparse.Namespace(path=None, config=None, python_bin="python3", dry_run=True, yes=True)
            with patch.dict(self.manager, overrides):
                self.manager["adopt"](args, None)
                save.assert_not_called()
                args.dry_run = False
                self.manager["adopt"](args, None)
            self.assertEqual(unit.read_text(), content)
            record = save.call_args.args[0]
            self.assertEqual(record["version"], "v1")
            self.assertFalse(record["created_user"])
            self.assertEqual(record["firewall_ports"], [])

    def test_config_preserves_unrequested_values(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "config"
            config.write_text("# custom\nORBIT_PORT=8000\nORBIT_WORKERS=4\n")
            self.manager["update_config"](config, {"ORBIT_PORT": "8080"})
            self.assertEqual(config.read_text(), "# custom\nORBIT_PORT=8080\nORBIT_WORKERS=4\n")

    def test_invalid_port(self):
        with self.assertRaises(RuntimeError):
            self.manager["validate_config"]({"ORBIT_PORT": "65536"})

    def test_install_reports_each_conflicting_resource(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "app"
            path.mkdir()
            unit, rotate = root / "unit", root / "rotate"
            unit.touch()
            rotate.touch()
            overrides = {
                "safe_path": Path, "UNIT": unit, "ROTATE": rotate,
                "config_path": lambda: root / "config",
            }
            args = argparse.Namespace(action="install", path=str(path), dry_run=True)
            with patch.dict(self.manager, overrides):
                with self.assertRaises(RuntimeError) as error:
                    self.manager["provision"](args, None, "")
            for resource in (path, unit, rotate):
                self.assertIn(str(resource), str(error.exception))

    def test_unit_uses_systemd_variables(self):
        unit = self.manager["unit_text"](Path("/opt/orbit-server"), Path("/etc/default/orbit-server"))
        self.assertIn("${ORBIT_WORKERS}", unit)
        self.assertIn("${ORBIT_PORT}", unit)
        self.assertIn("orbit_worker.OrbitWorker", unit)

    def test_worker_migration_preserves_custom_settings(self):
        migrate = self.manager["migrate_worker_unit"]
        old = "[Service]\nEnvironment=EXTRA=1\nExecStart=/opt/orbit/venv/bin/python -m gunicorn main:app -k uvicorn.workers.UvicornWorker --timeout 90\n"
        new = migrate(old)
        self.assertEqual(new, old.replace("uvicorn.workers.UvicornWorker", "orbit_worker.OrbitWorker"))
        self.assertEqual(migrate(new), new)
        with self.assertRaises(RuntimeError):
            migrate("[Service]\nExecStart=/usr/bin/custom-server\n")

    def test_update_preserves_unrequested_configuration_and_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "app"
            path.mkdir()
            (path / "main.py").write_text("old")
            config, unit, rotate, state_file = [root / n for n in ("config", "unit", "rotate", "state")]
            config.write_text("# custom\nORBIT_PORT=8000\nORBIT_WORKERS=4\n")
            old_unit = "[Service]\nEnvironment=EXTRA=1\nExecStart=/opt/orbit/venv/bin/python -m gunicorn main:app --worker-class uvicorn.workers.UvicornWorker --timeout 90\n"
            unit.write_text(old_unit)
            state = {"installed": True, "install_path": str(path), "config_file": str(config)}

            def source(version, stage, source_dir):
                stage.mkdir()
                (stage / "main.py").write_text("new")
                (stage / "requirements.txt").write_text("")
                (stage / "orbit_worker.py").write_text("")
                return "v2"

            simulated_shutil = Mock(wraps=shutil)
            simulated_shutil.which.return_value = "present"
            run_command = Mock(return_value=Mock(returncode=0))
            overrides = {
                "UNIT": unit, "ROTATE": rotate, "STATE": state_file,
                "safe_path": Path, "active": lambda: True, "check_port": lambda *a: None,
                "wait_service": lambda *a: None,
                "source_archive": source, "run": run_command,
                "remove_firewall": lambda *a, **k: [], "firewall": lambda *a, **k: [],
                "ensure_user": lambda: (False, False), "permissions": lambda *a: None,
                "pwd": SimpleNamespace(getpwnam=lambda *a: SimpleNamespace(pw_uid=123)),
                "grp": SimpleNamespace(getgrnam=lambda *a: SimpleNamespace(gr_gid=123)),
                "time": SimpleNamespace(sleep=lambda *a: None), "shutil": simulated_shutil,
            }
            args = argparse.Namespace(action="update", port="8080", dry_run=False)
            with patch.dict(self.manager, overrides):
                self.manager["provision"](args, state, "")
            commands = [call.args for call in run_command.call_args_list]
            bootstrap = next(i for i, command in enumerate(commands) if "pip>=26.2" in command)
            install = next(i for i, command in enumerate(commands) if "-r" in command)
            self.assertLess(bootstrap, install)
            self.assertEqual((path / "main.py").read_text(), "new")
            self.assertIn("ORBIT_PORT=8080", config.read_text())
            self.assertIn("ORBIT_WORKERS=4", config.read_text())
            self.assertIn("# custom", config.read_text())
            self.assertEqual(unit.read_text(), old_unit.replace("uvicorn.workers.UvicornWorker", "orbit_worker.OrbitWorker"))
            self.assertTrue(state_file.exists())
            first_record = json.loads(state_file.read_text())
            self.assertEqual(len(first_record["backup_paths"]), 1)
            self.assertTrue(Path(first_record["backup_paths"][0]).is_dir())
            args.backup = False
            with patch.dict(self.manager, overrides):
                self.manager["provision"](args, first_record, "")
            second_record = json.loads(state_file.read_text())
            self.assertEqual(second_record["backup_paths"], first_record["backup_paths"])
            self.assertEqual(len(list(root.glob(".orbit-backup-*"))), 1)
    def test_failed_update_restores_code_and_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "app"
            path.mkdir()
            (path / "main.py").write_text("old")
            config, unit, rotate, state_file = [root / n for n in ("config", "unit", "rotate", "state")]
            config.write_text("ORBIT_PORT=8000\nORBIT_WORKERS=4\n")
            unit.write_text("custom unit")
            state = {"installed": True, "install_path": str(path), "config_file": str(config)}

            def source(version, stage, source_dir):
                stage.mkdir()
                (stage / "main.py").write_text("new")
                (stage / "requirements.txt").write_text("")
                return "v2"

            def command(*args, **kwargs):
                if "venv" in args:
                    raise RuntimeError("venv failed")
                return Mock(returncode=0)

            simulated_shutil = Mock(wraps=shutil)
            simulated_shutil.which.return_value = "present"
            overrides = {
                "UNIT": unit, "ROTATE": rotate, "STATE": state_file,
                "safe_path": Path, "active": lambda: True, "check_port": lambda *a: None,
                "source_archive": source, "run": command, "remove_firewall": lambda *a, **k: [],
                "firewall": lambda *a, **k: [], "shutil": simulated_shutil,
            }
            args = argparse.Namespace(action="update", port="8080", dry_run=False, backup=False)
            with patch.dict(self.manager, overrides):
                with self.assertRaisesRegex(RuntimeError, "venv failed"):
                    self.manager["provision"](args, state, "")
            self.assertEqual((path / "main.py").read_text(), "old")
            self.assertEqual(config.read_text(), "ORBIT_PORT=8000\nORBIT_WORKERS=4\n")
            self.assertEqual(unit.read_text(), "custom unit")


if __name__ == "__main__":
    unittest.main()

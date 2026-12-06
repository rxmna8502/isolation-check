"""Unit tests for Docker Compose capability and Docker daemon reachability checks."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from isolation_check import cli
from isolation_check.create.manager import perform_create, perform_dry_run
from isolation_check.create.spec import load_spec_from_cli
from isolation_check.runtime.capabilities import (
    DockerDaemonUnavailableError,
    verify_docker_daemon_reachable,
)


class TestRuntimeCapabilities(unittest.TestCase):
    def test_verify_docker_daemon_reachable_success(self):
        proc = MagicMock(returncode=0, stdout="27.3.1\n", stderr="")
        with patch("isolation_check.runtime.capabilities.subprocess.run", return_value=proc) as mock_run:
            verify_docker_daemon_reachable(timeout_seconds=7.5)
        mock_run.assert_called_once()
        args, kwargs = mock_run.call_args
        self.assertEqual(args[0], ["docker", "info", "--format", "{{.ServerVersion}}"])
        self.assertEqual(kwargs["timeout"], 7.5)

    def test_verify_docker_daemon_reachable_unavailable_and_empty_response(self):
        proc_fail = MagicMock(returncode=1, stdout="", stderr="Cannot connect to the Docker daemon")
        with patch("isolation_check.runtime.capabilities.subprocess.run", return_value=proc_fail):
            with self.assertRaises(DockerDaemonUnavailableError) as ctx:
                verify_docker_daemon_reachable()
        self.assertIn("unavailable or unreachable", str(ctx.exception))
        self.assertIn("Cannot connect to the Docker daemon", str(ctx.exception))

        proc_empty = MagicMock(returncode=0, stdout="   \n", stderr="")
        with patch("isolation_check.runtime.capabilities.subprocess.run", return_value=proc_empty):
            with self.assertRaises(DockerDaemonUnavailableError) as ctx_empty:
                verify_docker_daemon_reachable()
        self.assertIn("valid server version", str(ctx_empty.exception))

    def test_verify_docker_daemon_reachable_timeout(self):
        with patch(
            "isolation_check.runtime.capabilities.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["docker", "info"], timeout=5.0),
        ):
            with self.assertRaises(DockerDaemonUnavailableError) as ctx:
                verify_docker_daemon_reachable(timeout_seconds=5.0)
        self.assertIn("timed out", str(ctx.exception))

    def test_verify_docker_daemon_reachable_cli_missing_and_oserror(self):
        with patch("isolation_check.runtime.capabilities.subprocess.run", side_effect=FileNotFoundError()):
            with self.assertRaises(DockerDaemonUnavailableError) as ctx:
                verify_docker_daemon_reachable()
        self.assertIn("not found on PATH", str(ctx.exception))

        with patch("isolation_check.runtime.capabilities.subprocess.run", side_effect=OSError("exec format error")):
            with self.assertRaises(DockerDaemonUnavailableError) as ctx_os:
                verify_docker_daemon_reachable()
        self.assertIn("Failed to execute 'docker info'", str(ctx_os.exception))

    def test_verify_docker_daemon_reachable_preserves_docker_context_env(self):
        proc = MagicMock(returncode=0, stdout="27.3.1\n", stderr="")
        env_updates = {
            "DOCKER_CONTEXT": "remote-dev",
            "DOCKER_HOST": "ssh://dev@example.internal",
            "DOCKER_TLS_VERIFY": "1",
            "UNRELATED_SECRET": "should-not-propagate",
        }
        with patch.dict(os.environ, env_updates, clear=False), \
             patch("isolation_check.runtime.capabilities.subprocess.run", return_value=proc) as mock_run:
            verify_docker_daemon_reachable()
        passed_env = mock_run.call_args.kwargs["env"]
        self.assertEqual(passed_env.get("DOCKER_CONTEXT"), "remote-dev")
        self.assertEqual(passed_env.get("DOCKER_HOST"), "ssh://dev@example.internal")
        self.assertEqual(passed_env.get("DOCKER_TLS_VERIFY"), "1")
        self.assertNotIn("UNRELATED_SECRET", passed_env)

    def test_create_dry_run_create_and_check_do_not_invoke_daemon_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fixture = {
                "services": {
                    "web": {"image": "node:20", "ports": ["3000:3000"]},
                    "db": {"image": "postgres:16", "volumes": ["pg:/var/lib/postgresql/data"]},
                },
                "volumes": {"pg": {}},
            }
            left = tmp_path / "left.json"
            right = tmp_path / "right.json"
            left.write_text(json.dumps(fixture), encoding="utf-8")
            right.write_text(json.dumps(fixture), encoding="utf-8")

            spec = load_spec_from_cli(
                name="no-daemon-env",
                repo_arg=str(tmp_path),
                compose_files_arg=["compose.yaml"],
                app_service_arg="web",
                db_service_arg="db",
                db_env_var_arg="DATABASE_URL",
            )

            with patch(
                "isolation_check.runtime.capabilities.verify_docker_daemon_reachable",
                side_effect=AssertionError("daemon preflight must not run"),
            ):
                # check on JSON fixtures
                code = cli.main(["check", str(left), str(right), "--format", "json"])
                self.assertIn(code, (0, 1, 2))

                # create --dry-run (with validation mocked only past git/compose)
                with patch("isolation_check.create.validate.is_git_repository", return_value=False):
                    dry = perform_dry_run(spec)
                    self.assertFalse(dry.valid)

                # perform_create
                with patch("isolation_check.create.validate.is_git_repository", return_value=False):
                    cre = perform_create(spec)
                    self.assertFalse(cre.success)


if __name__ == "__main__":
    unittest.main()

"""Unit tests for runtime lifecycle (up, status, down) commands."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch

from isolation_check.runtime.lifecycle import (
    execute_down,
    execute_status,
    execute_up,
)
from isolation_check.version import get_package_version


class TestRuntimeLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        (self.repo / ".isolation-check" / "environments").mkdir(parents=True)

        self.wt = Path(self.tmp.name) / "wt"
        self.wt.mkdir()
        (self.wt / ".isolation-check").mkdir(parents=True)

        # Base compose file in worktree
        (self.wt / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
        # Override file in worktree
        (self.wt / ".isolation-check" / "compose.override.yaml").write_text("services: {}\n", encoding="utf-8")
        # Env file in worktree containing secret password
        (self.wt / ".isolation-check" / "isolation.env").write_text(
            "DATABASE_URL=postgresql://postgres:secret_pass_123@db:5432/app_dev\n",
            encoding="utf-8",
        )

        self.manifest_file = self.wt / ".isolation-check" / "manifest.json"
        self.manifest_data = {
            "tool": "isolation-check",
            "tool_version": get_package_version(),
            "manifest_schema_version": 1,
            "environment": {"name": "feature-x"},
            "compose": {
                "project_name": "feature-x",
                "base_compose_files": ["compose.yaml"],
                "override_file": ".isolation-check/compose.override.yaml",
                "env_file": ".isolation-check/isolation.env",
            },
            "database": {
                "service_name": "db",
                "volume_name": "feature-x_pgdata",
                "host_ports_published": False,
            },
            "application": {
                "service_name": "web",
                "app_port": 3000,
                "database_env_var": "DATABASE_URL",
                "binding_policy": "loopback-only",
                "bind_address": "127.0.0.1",
            },
            "managed_files": [
                ".isolation-check/compose.override.yaml",
                ".isolation-check/isolation.env",
                ".isolation-check/manifest.json",
            ],
        }
        self.manifest_file.write_text(json.dumps(self.manifest_data), encoding="utf-8")

        self.rec_file = self.repo / ".isolation-check" / "environments" / "feature-x.json"
        self.rec_data = {
            "name": "feature-x",
            "worktree_path": str(self.wt),
            "compose_project_name": "feature-x",
            "manifest_file": str(self.manifest_file),
        }
        self.rec_file.write_text(json.dumps(self.rec_data), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    @patch("isolation_check.runtime.lifecycle.verify_docker_daemon_reachable")
    @patch("isolation_check.runtime.lifecycle.verify_compose_capabilities")
    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_up_success(self, mock_cmd, mock_wt_list, mock_repo_root, mock_caps, mock_daemon):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        # Call 1: initial inspect ps -> returns empty list (not running)
        # Call 2: docker compose up -d -> returns 0
        # Call 3: post-up inspect ps -> returns running container with port
        mock_cmd.side_effect = [
            (0, "[]", ""),
            (0, "", ""),
            (
                0,
                json.dumps([
                    {
                        "Name": "feature-x-web-1",
                        "Service": "web",
                        "State": "running",
                        "Status": "Up 2 seconds",
                        "Ports": "127.0.0.1:10001->3000/tcp",
                        "Publishers": [{"TargetPort": 3000, "PublishedPort": 10001, "URL": "127.0.0.1"}],
                        "Labels": {"com.docker.compose.project": "feature-x"},
                    }
                ]),
                "",
            ),
        ]

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = execute_up("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 0)
            output = out.getvalue()
            self.assertIn("ENVIRONMENT STARTED", output)
            self.assertIn("127.0.0.1:10001", output)
            self.assertIn("Internal container network only, host unpublished", output)

        state_file = self.wt / ".isolation-check" / "runtime-state.json"
        self.assertTrue(state_file.is_file())
        state = json.loads(state_file.read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "RUNNING")
        self.assertEqual(state["host_port"], 10001)
        self.assertEqual(state["url"], "http://127.0.0.1:10001")

    @patch("isolation_check.runtime.lifecycle.verify_docker_daemon_reachable")
    @patch("isolation_check.runtime.lifecycle.verify_compose_capabilities")
    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_up_idempotency_when_already_running(self, mock_cmd, mock_wt_list, mock_repo_root, mock_caps, mock_daemon):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        # Initial inspect ps returns already running container
        mock_cmd.return_value = (
            0,
            json.dumps([
                {
                    "Name": "feature-x-web-1",
                    "Service": "web",
                    "State": "running",
                    "Publishers": [{"TargetPort": 3000, "PublishedPort": 10001, "URL": "127.0.0.1"}],
                    "Labels": {"com.docker.compose.project": "feature-x"},
                }
            ]),
            "",
        )

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = execute_up("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 0)
            output = out.getvalue()
            self.assertIn("ALREADY ACTIVE", output)
            self.assertIn("http://127.0.0.1:10001", output)

        # Did not run `docker compose up -d`
        self.assertEqual(mock_cmd.call_count, 1)

    @patch("isolation_check.runtime.lifecycle.verify_docker_daemon_reachable")
    @patch("isolation_check.runtime.lifecycle.verify_compose_capabilities")
    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_up_retries_on_port_conflict(self, mock_cmd, mock_wt_list, mock_repo_root, mock_caps, mock_daemon):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        mock_cmd.side_effect = [
            (0, "[]", ""),  # initial inspect ps (not running)
            (1, "", "Error: bind: address already in use (port 10001)"),  # attempt 1 fails on port collision
            (0, "", ""),  # attempt 2 succeeds!
            (
                0,
                json.dumps([
                    {
                        "Name": "feature-x-web-1",
                        "Service": "web",
                        "State": "running",
                        "Publishers": [{"TargetPort": 3000, "PublishedPort": 10002, "URL": "127.0.0.1"}],
                        "Labels": {"com.docker.compose.project": "feature-x"},
                    }
                ]),
                "",
            ),
        ]

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = execute_up("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 0)
            output = out.getvalue()
            self.assertIn("ENVIRONMENT STARTED", output)

    @patch("isolation_check.runtime.lifecycle.verify_docker_daemon_reachable")
    @patch("isolation_check.runtime.lifecycle.verify_compose_capabilities")
    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_up_failure_preserves_worktree_and_files(self, mock_cmd, mock_wt_list, mock_repo_root, mock_caps, mock_daemon):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        mock_cmd.side_effect = [
            (0, "[]", ""),  # initial inspect ps
            (1, "", "ImagePullBackOff: network timeout pulling postgres:16"),  # up fails
        ]

        with patch("sys.stderr", new_callable=io.StringIO) as err:
            code = execute_up("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 1)
            err_output = err.getvalue()
            self.assertIn("have been preserved", err_output)

        # Confirm worktree and generated files are intact
        self.assertTrue(self.wt.is_dir())
        self.assertTrue(self.manifest_file.is_file())
        self.assertTrue((self.wt / ".isolation-check" / "compose.override.yaml").is_file())

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_status_running_and_healthy(self, mock_cmd, mock_wt_list, mock_repo_root):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        mock_cmd.return_value = (
            0,
            json.dumps([
                {
                    "Name": "feature-x-web-1",
                    "Service": "web",
                    "State": "running",
                    "Status": "Up 10 seconds (healthy)",
                    "Publishers": [{"TargetPort": 3000, "PublishedPort": 10001, "URL": "127.0.0.1"}],
                    "Labels": {"com.docker.compose.project": "feature-x"},
                }
            ]),
            "",
        )

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = execute_status("feature-x", repo_hint=self.repo, output_json=True)
            self.assertEqual(code, 0)
            data = json.loads(out.getvalue())
            self.assertEqual(data["status"], "RUNNING")
            self.assertEqual(data["health"], "HEALTHY")
            self.assertEqual(data["url"], "http://127.0.0.1:10001")

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_status_running_distinguished_from_healthy_unknown(self, mock_cmd, mock_wt_list, mock_repo_root):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        mock_cmd.return_value = (
            0,
            json.dumps([
                {
                    "Name": "feature-x-web-1",
                    "Service": "web",
                    "State": "running",
                    "Status": "Up 5 seconds",
                    "Publishers": [{"TargetPort": 3000, "PublishedPort": 10001, "URL": "127.0.0.1"}],
                    "Labels": {"com.docker.compose.project": "feature-x"},
                }
            ]),
            "",
        )

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = execute_status("feature-x", repo_hint=self.repo, output_json=True)
            self.assertEqual(code, 0)
            data = json.loads(out.getvalue())
            self.assertEqual(data["status"], "RUNNING")
            # Without healthcheck configured, must report UNKNOWN rather than healthy
            self.assertEqual(data["health"], "UNKNOWN")

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_status_stopped_and_stale_detection(self, mock_cmd, mock_wt_list, mock_repo_root):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        # Write runtime-state claiming RUNNING
        state_file = self.wt / ".isolation-check" / "runtime-state.json"
        state_file.write_text(
            json.dumps({
                "status": "RUNNING",
                "host_port": 10001,
                "url": "http://127.0.0.1:10001",
            }),
            encoding="utf-8",
        )

        # But Docker reports empty (stopped)
        mock_cmd.return_value = (0, "[]", "")

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = execute_status("feature-x", repo_hint=self.repo, output_json=True)
            self.assertEqual(code, 0)
            data = json.loads(out.getvalue())
            self.assertEqual(data["status"], "STOPPED")
            self.assertTrue(data["stale_runtime_state"])
            # Stale URL must NOT be presented
            self.assertIsNone(data["url"])
            self.assertIsNone(data["host_port"])

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_down_non_destructive_and_preserves_volumes(self, mock_cmd, mock_wt_list, mock_repo_root):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        # Call 1: inspect ps shows active containers
        # Call 2: docker compose down
        mock_cmd.side_effect = [
            (
                0,
                json.dumps([
                    {
                        "Name": "feature-x-web-1",
                        "Service": "web",
                        "State": "running",
                        "Labels": {"com.docker.compose.project": "feature-x"},
                    }
                ]),
                "",
            ),
            (0, "", ""),
        ]

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = execute_down("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 0)
            output = out.getvalue()
            self.assertIn("ENVIRONMENT STOPPED", output)
            self.assertIn("Dedicated volume 'feature-x_pgdata' was PRESERVED", output)

        # Verify command sent to compose
        down_cmd = mock_cmd.call_args_list[1][0][0]
        self.assertIn("down", down_cmd)
        self.assertNotIn("-v", down_cmd)
        self.assertNotIn("--volumes", down_cmd)

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_down_idempotency_when_already_stopped(self, mock_cmd, mock_wt_list, mock_repo_root):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        # Containers already stopped
        mock_cmd.return_value = (0, "[]", "")

        with patch("sys.stdout", new_callable=io.StringIO) as out:
            code = execute_down("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 0)
            output = out.getvalue()
            self.assertIn("already stopped", output)

        # Did not run `docker compose down` again
        self.assertEqual(mock_cmd.call_count, 1)

    def test_down_refuses_destructive_flag(self):
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            code = execute_down("feature-x", repo_hint=self.repo, destructive=True)
            self.assertEqual(code, 2)
            self.assertIn("Destructive flags are not supported", err.getvalue())

    @patch("isolation_check.runtime.lifecycle.verify_docker_daemon_reachable")
    @patch("isolation_check.runtime.lifecycle.verify_compose_capabilities")
    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    @patch("isolation_check.runtime.port_allocator.is_port_free_on_loopback", return_value=True)
    def test_generated_postgres_password_survives_up_down_up(
        self, mock_port_free, mock_cmd, mock_wt_list, mock_repo_root, mock_caps, mock_daemon
    ):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        gen_pw = "GeneratedSecretPw123"
        (self.wt / ".isolation-check" / "isolation.env").write_text(
            f"COMPOSE_PROJECT_NAME=feature-x\n"
            f"DATABASE_URL=postgresql://postgres:{gen_pw}@db:5432/postgres\n"
            f"POSTGRES_PASSWORD={gen_pw}\n"
            f"ISOLATION_CHECK_ENV=feature-x\n",
            encoding="utf-8",
        )

        running_ps = json.dumps([
            {
                "Name": "feature-x-web-1",
                "Service": "web",
                "State": "running",
                "Health": "healthy",
                "Publishers": [{"URL": "127.0.0.1", "TargetPort": 3000, "PublishedPort": 10001}],
                "Labels": {"com.docker.compose.project": "feature-x"},
            }
        ])

        mock_cmd.side_effect = [
            (0, "[]", ""),          # up 1: pre-ps
            (0, "", ""),            # up 1: compose up -d
            (0, running_ps, ""),    # up 1: post-ps
            (0, running_ps, ""),    # status: ps
            (0, running_ps, ""),    # down: ps
            (0, "", ""),            # down: compose down
            (0, "[]", ""),          # up 2: pre-ps
            (0, "", ""),            # up 2: compose up -d
            (0, running_ps, ""),    # up 2: post-ps
        ]

        with patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(execute_up("feature-x", repo_hint=self.repo), 0)
            self.assertEqual(execute_status("feature-x", repo_hint=self.repo), 0)
            self.assertEqual(execute_down("feature-x", repo_hint=self.repo), 0)
            self.assertEqual(execute_up("feature-x", repo_hint=self.repo), 0)

        override_text = (self.wt / ".isolation-check" / "compose.override.yaml").read_text(encoding="utf-8")
        self.assertIn(f"POSTGRES_PASSWORD: {gen_pw}", override_text)

    @patch("isolation_check.runtime.lifecycle.verify_docker_daemon_reachable")
    @patch("isolation_check.runtime.lifecycle.verify_compose_capabilities")
    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    @patch("isolation_check.runtime.port_allocator.is_port_free_on_loopback", return_value=True)
    def test_up_failure_redacts_postgres_password_and_database_url(
        self, mock_port_free, mock_cmd, mock_wt_list, mock_repo_root, mock_caps, mock_daemon
    ):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]

        gen_pw = "SuperSecretPw999"
        db_url = f"postgresql://postgres:{gen_pw}@db:5432/postgres"
        (self.wt / ".isolation-check" / "isolation.env").write_text(
            f"COMPOSE_PROJECT_NAME=feature-x\n"
            f"DATABASE_URL={db_url}\n"
            f"POSTGRES_PASSWORD={gen_pw}\n",
            encoding="utf-8",
        )
        mock_cmd.side_effect = [
            (0, "[]", ""),
            (1, "", f"compose failed with {db_url} and {gen_pw}"),
        ]

        with patch("sys.stderr", new_callable=io.StringIO) as err:
            code = execute_up("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 1)
            self.assertNotIn(gen_pw, err.getvalue())
            self.assertNotIn(db_url, err.getvalue())
            self.assertIn("[REDACTED]", err.getvalue())

    @patch("isolation_check.runtime.lifecycle.verify_compose_capabilities")
    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle.verify_docker_daemon_reachable")
    @patch("isolation_check.runtime.lifecycle._inspect_compose_containers")
    @patch("isolation_check.runtime.lifecycle.acquire_environment_lock")
    @patch("isolation_check.runtime.lifecycle.allocate_candidate_loopback_port")
    @patch("isolation_check.runtime.lifecycle._render_and_write_override")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_up_fails_fast_when_daemon_unavailable_without_mutations(
        self,
        mock_cmd,
        mock_render,
        mock_alloc_port,
        mock_lock,
        mock_inspect,
        mock_daemon,
        mock_wt_list,
        mock_repo_root,
        mock_caps,
    ):
        from isolation_check.runtime.capabilities import DockerDaemonUnavailableError

        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]
        override_file = self.wt / ".isolation-check" / "compose.override.yaml"
        original_override = "services:\n  web:\n    ports: !override ['127.0.0.1:0:3000']\n"
        override_file.write_text(original_override, encoding="utf-8")
        mock_daemon.side_effect = DockerDaemonUnavailableError("Docker daemon is unavailable or unreachable: stopped")

        with patch("sys.stderr", new_callable=io.StringIO) as err:
            code = execute_up("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 1)
            self.assertIn("Docker daemon is unavailable", err.getvalue())

        mock_inspect.assert_not_called()
        mock_lock.assert_not_called()
        mock_alloc_port.assert_not_called()
        mock_render.assert_not_called()
        mock_cmd.assert_not_called()
        self.assertEqual(override_file.read_text(encoding="utf-8"), original_override)
        ports_dir = self.repo / ".isolation-check" / "ports"
        self.assertFalse(ports_dir.exists() and any(ports_dir.iterdir()))

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_status_daemon_unavailable_returns_unknown_and_nonzero_exit(
        self, mock_cmd, mock_wt_list, mock_repo_root
    ):
        from isolation_check.runtime.lifecycle import query_environment_status

        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]
        (self.wt / ".isolation-check" / "runtime-state.json").write_text(
            json.dumps({"status": "RUNNING", "host_port": 10001}),
            encoding="utf-8",
        )
        mock_cmd.return_value = (1, "", "Cannot connect to the Docker daemon")

        res = query_environment_status("feature-x", repo_hint=self.repo)
        self.assertFalse(res.success)
        self.assertEqual(res.status, "UNKNOWN")
        self.assertEqual(res.health, "UNKNOWN")
        self.assertEqual(res.exit_code, 1)
        self.assertIn("Failed to inspect Docker Compose project", res.error or "")

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_down_daemon_unavailable_fails_safely_without_mutating_state_or_ports(
        self, mock_cmd, mock_wt_list, mock_repo_root
    ):
        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]
        state_file = self.wt / ".isolation-check" / "runtime-state.json"
        original_state = json.dumps({"status": "RUNNING", "host_port": 10001})
        state_file.write_text(original_state, encoding="utf-8")
        ports_dir = self.repo / ".isolation-check" / "ports"
        ports_dir.mkdir(parents=True, exist_ok=True)
        port_file = ports_dir / "10001.json"
        port_file.write_text(json.dumps({"port": 10001, "env_name": "feature-x"}), encoding="utf-8")

        mock_cmd.return_value = (1, "", "Cannot connect to the Docker daemon")
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            code = execute_down("feature-x", repo_hint=self.repo)
            self.assertEqual(code, 1)
            self.assertIn("Failed to inspect Docker Compose project", err.getvalue())

        self.assertEqual(state_file.read_text(encoding="utf-8"), original_state)
        self.assertTrue(port_file.is_file())

    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_inspect_compose_containers_raises_on_nonzero_and_empty_on_zero(self, mock_cmd):
        from isolation_check.runtime.lifecycle import ComposeInspectionError, _inspect_compose_containers

        mock_cmd.return_value = (1, "", "compose config invalid")
        with self.assertRaises(ComposeInspectionError):
            _inspect_compose_containers(self.wt, "feature-x", ["compose.yaml"], ".isolation-check/compose.override.yaml")

        for empty_out in ("", "[]"):
            mock_cmd.return_value = (0, empty_out, "")
            self.assertEqual(
                _inspect_compose_containers(self.wt, "feature-x", ["compose.yaml"], ".isolation-check/compose.override.yaml"),
                [],
            )

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_stop_environment_redacts_known_secrets_from_isolation_env(
        self, mock_cmd, mock_wt_list, mock_repo_root
    ):
        from isolation_check.runtime.lifecycle import stop_environment

        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]
        pw = "SyntheticDownSecret99"
        db_url = f"postgresql://postgres:{pw}@db:5432/postgres"
        (self.wt / ".isolation-check" / "isolation.env").write_text(
            f"COMPOSE_PROJECT_NAME=feature-x\nDATABASE_URL={db_url}\nPOSTGRES_PASSWORD={pw}\n",
            encoding="utf-8",
        )
        running_ps = json.dumps([
            {
                "Name": "feature-x-web-1",
                "Service": "web",
                "State": "running",
                "Labels": {"com.docker.compose.project": "feature-x"},
            }
        ])
        mock_cmd.side_effect = [
            (0, running_ps, ""),
            (1, "", f"down failed with raw {pw} and {db_url}"),
        ]
        res = stop_environment("feature-x", repo_hint=self.repo)
        self.assertFalse(res.success)
        assert res.error is not None
        self.assertNotIn(pw, res.error)
        self.assertNotIn(db_url, res.error)
        self.assertIn("[REDACTED]", res.error)

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_stop_environment_handles_invalid_encoding_in_isolation_env(
        self, mock_cmd, mock_wt_list, mock_repo_root
    ):
        from isolation_check.runtime.lifecycle import stop_environment

        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]
        (self.wt / ".isolation-check" / "isolation.env").write_bytes(b"\xff\xfe\x00\x81")
        mock_cmd.return_value = (0, "[]", "")

        res = stop_environment("feature-x", repo_hint=self.repo)
        self.assertTrue(res.success)
        self.assertEqual(res.status, "STOPPED")

    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._run_compose_cmd")
    def test_status_inspection_error_redacts_known_secrets_and_returns_unknown(
        self, mock_cmd, mock_wt_list, mock_repo_root
    ):
        from isolation_check.runtime.lifecycle import query_environment_status

        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]
        pw = "SyntheticStatusSecret88"
        db_url = f"postgresql://postgres:{pw}@db:5432/postgres"
        (self.wt / ".isolation-check" / "isolation.env").write_text(
            f"COMPOSE_PROJECT_NAME=feature-x\nDATABASE_URL={db_url}\nPOSTGRES_PASSWORD={pw}\n",
            encoding="utf-8",
        )
        mock_cmd.return_value = (1, "", f"compose ps failed with raw {pw} and {db_url}")

        res = query_environment_status("feature-x", repo_hint=self.repo)
        self.assertFalse(res.success)
        self.assertEqual(res.status, "UNKNOWN")
        self.assertEqual(res.exit_code, 1)
        assert res.error is not None
        self.assertNotIn(pw, res.error)
        self.assertNotIn(db_url, res.error)
        self.assertIn("[REDACTED]", res.error)

    @patch("isolation_check.runtime.lifecycle.verify_docker_daemon_reachable")
    @patch("isolation_check.runtime.lifecycle.verify_compose_capabilities")
    @patch("isolation_check.runtime.validation._resolve_repo_root")
    @patch("isolation_check.runtime.validation._get_registered_git_worktrees")
    @patch("isolation_check.runtime.lifecycle._inspect_compose_containers")
    @patch("isolation_check.runtime.lifecycle.allocate_candidate_loopback_port")
    @patch("isolation_check.runtime.lifecycle.release_port_reservation")
    @patch("isolation_check.runtime.lifecycle._render_and_write_override")
    def test_start_environment_compose_inspection_error_preserves_state_and_override(
        self,
        mock_render,
        mock_release_port,
        mock_alloc_port,
        mock_inspect,
        mock_wt_list,
        mock_repo_root,
        mock_caps,
        mock_daemon,
    ):
        from isolation_check.runtime.lifecycle import ComposeInspectionError, start_environment

        mock_repo_root.return_value = self.repo
        mock_wt_list.return_value = [self.wt]
        state_file = self.wt / ".isolation-check" / "runtime-state.json"
        override_file = self.wt / ".isolation-check" / "compose.override.yaml"
        original_state = json.dumps({"status": "STOPPED"})
        original_override = "services:\n  web:\n    ports: !override ['127.0.0.1:0:3000']\n"
        state_file.write_text(original_state, encoding="utf-8")
        override_file.write_text(original_override, encoding="utf-8")
        mock_inspect.side_effect = ComposeInspectionError("Failed to inspect Docker Compose project 'feature-x': ps error")

        res = start_environment("feature-x", repo_hint=self.repo)
        self.assertFalse(res.success)
        self.assertEqual(res.error_kind, "runtime")
        self.assertEqual(res.exit_code, 1)
        mock_alloc_port.assert_not_called()
        mock_release_port.assert_not_called()
        mock_render.assert_not_called()
        self.assertEqual(state_file.read_text(encoding="utf-8"), original_state)
        self.assertEqual(override_file.read_text(encoding="utf-8"), original_override)

    def test_load_known_secrets_matches_real_generated_isolation_env_format(self):
        from isolation_check.create.generator import plan_generated_environment, write_generated_environment_files
        from isolation_check.create.spec import CreateSpec
        from isolation_check.runtime.lifecycle import _load_known_secrets

        spec = CreateSpec(
            name="feature-x",
            repo=self.repo,
            base_ref="HEAD",
            branch="feature-x",
            worktree_path=self.wt,
            compose_files=["compose.yaml"],
            app_service="web",
            db_service="db",
            db_env_var="DATABASE_URL",
            app_port=3000,
        )
        raw_compose = {
            "services": {
                "web": {"image": "node:20", "ports": ["3000:3000"]},
                "db": {"image": "postgres:16"},
            }
        }
        plan = plan_generated_environment(spec, raw_compose)
        write_generated_environment_files(spec, plan, raw_compose, base_commit="abcdef123456")

        extracted = _load_known_secrets(self.wt, plan.env_rel_path, spec.db_env_var)
        self.assertEqual(extracted, [plan.database_url, plan.db_password])


if __name__ == "__main__":
    unittest.main()

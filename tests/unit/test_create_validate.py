"""Unit tests for create validation and unsupported arrangement rejection."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from isolation_check.create.spec import CreateSpec
from isolation_check.create.validate import ValidationError, validate_spec_and_config


class TestCreateValidate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.wt = Path(self.tmp.name) / "wt"
        self.spec = CreateSpec(
            name="payments",
            repo=self.repo,
            base_ref="HEAD",
            branch="payments",
            worktree_path=self.wt,
            compose_files=["compose.yaml"],
            app_service="web",
            db_service="db",
            db_env_var="DATABASE_URL",
        )

    def tearDown(self):
        self.tmp.cleanup()

    @patch("isolation_check.create.validate.is_git_repository", return_value=False)
    def test_rejects_non_git_repository(self, _):
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("not a valid Git repository", str(ctx.exception))

    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    def test_rejects_existing_worktree_path(self, *_):
        self.wt.mkdir()
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("Destination worktree path already exists", str(ctx.exception))

    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=True)
    def test_rejects_existing_branch(self, *_):
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("already exists in repository", str(ctx.exception))

    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_rejects_missing_app_or_db_service(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {"other": {"image": "nginx"}}
        }
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("application service 'web' was not found", str(ctx.exception))

    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_rejects_custom_database_entrypoint(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {
                "web": {"image": "node:20"},
                "db": {
                    "image": "postgres:16",
                    "entrypoint": ["/entrypoint.sh"],
                },
            }
        }
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("defines a custom entrypoint", str(ctx.exception))

    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_rejects_fixed_container_names(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {
                "web": {"image": "node:20", "container_name": "fixed-web"},
                "db": {"image": "postgres:16"},
            }
        }
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("specifies fixed container_name 'fixed-web'", str(ctx.exception))

    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_rejects_external_storage_drivers(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {
                "web": {"image": "node:20"},
                "db": {"image": "postgres:16"},
            },
            "volumes": {
                "db_data": {"driver": "nfs"},
            },
        }
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("uses custom storage driver 'nfs'", str(ctx.exception))

    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_rejects_shared_network_mode_host(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {
                "web": {"image": "node:20", "network_mode": "host"},
                "db": {"image": "postgres:16"},
            }
        }
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("uses 'network_mode: host'", str(ctx.exception))

    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_rejects_external_networks(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {
                "web": {"image": "node:20"},
                "db": {"image": "postgres:16"},
            },
            "networks": {
                "shared_net": {"external": True},
            },
        }
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("is declared as external", str(ctx.exception))

    @patch("isolation_check.create.validate.verify_compose_capabilities")
    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    def test_rejects_project_or_volume_collision_with_existing_record(self, *_):
        env_dir = self.repo / ".isolation-check" / "environments"
        env_dir.mkdir(parents=True, exist_ok=True)
        (env_dir / "legacy.json").write_text(
            json.dumps({
                "name": "legacy",
                "compose_project_name": self.spec.sanitize_compose_project_name(),
                "dedicated_volume": self.spec.dedicated_volume_name(),
            }),
            encoding="utf-8",
        )
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("collides with existing managed environment 'legacy'", str(ctx.exception))

    @patch("isolation_check.create.validate.verify_compose_capabilities")
    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_warns_on_host_bind_mounts(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {
                "web": {
                    "image": "node:20",
                    "ports": ["3000:3000"],
                    "volumes": ["./src:/app/src", {"type": "bind", "source": "/tmp/shared", "target": "/shared"}],
                },
                "db": {"image": "postgres:16"},
            }
        }
        validated = validate_spec_and_config(self.spec)
        self.assertEqual(len(validated.warnings), 2)
        self.assertTrue(all("NOT isolated between environments" in w for w in validated.warnings))

    @patch("isolation_check.create.validate.verify_compose_capabilities")
    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_rejects_fixed_named_non_db_volumes(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {
                "web": {"image": "node:20", "ports": ["3000:3000"]},
                "redis": {"image": "redis:7", "volumes": ["redis_data:/data"]},
                "db": {"image": "postgres:16", "volumes": ["db_data:/var/lib/postgresql/data"]},
            },
            "volumes": {
                "db_data": {"name": "shared_pg"},
                "redis_data": {"name": "shared_redis"},
            },
        }
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(self.spec)
        self.assertIn("Non-database volume 'redis_data'", str(ctx.exception))
        self.assertIn("shared_redis", str(ctx.exception))

    @patch("isolation_check.create.validate.verify_compose_capabilities")
    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_rejects_publish_db_with_fixed_host_port(self, mock_compose, *_):
        import dataclasses
        spec_pub = dataclasses.replace(self.spec, publish_db=True)
        mock_compose.return_value = {
            "services": {
                "web": {"image": "node:20", "ports": ["3000:3000"]},
                "db": {"image": "postgres:16", "ports": ["5432:5432"]},
            }
        }
        with self.assertRaises(ValidationError) as ctx:
            validate_spec_and_config(spec_pub)
        self.assertIn("publish_db=true", str(ctx.exception))

    @patch("isolation_check.create.validate.verify_compose_capabilities")
    @patch("isolation_check.create.validate.is_git_repository", return_value=True)
    @patch("isolation_check.create.validate.resolve_commit_hash", return_value="12345678")
    @patch("isolation_check.create.validate.branch_exists", return_value=False)
    @patch("isolation_check.create.validate.collect_raw_compose_config")
    def test_detects_windows_drive_letter_bind_mounts_and_ignores_named_volumes(self, mock_compose, *_):
        mock_compose.return_value = {
            "services": {
                "web": {
                    "image": "node:20",
                    "ports": ["3000:3000"],
                    "volumes": [
                        r"C:\Users\test\data:/app/win",
                        r"D:\workspace\data:/app/data:ro",
                        "/var/log/app:/app/logs",
                        "./local:/app/local",
                        "named_vol:/app/named",
                    ],
                },
                "db": {"image": "postgres:16"},
            }
        }
        validated = validate_spec_and_config(self.spec)
        self.assertEqual(len(validated.warnings), 4)
        joined = "\n".join(validated.warnings)
        self.assertIn(r"C:\Users\test\data -> /app/win", joined)
        self.assertIn(r"D:\workspace\data -> /app/data", joined)
        self.assertIn("/var/log/app -> /app/logs", joined)
        self.assertIn("./local -> /app/local", joined)
        self.assertNotIn("named_vol", joined)


if __name__ == "__main__":
    unittest.main()

"""Unit tests verifying that secrets and credentials never leak into outputs or reports."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from isolation_check import cli
from isolation_check.models import EngineScope
from isolation_check.normalize.compose import normalize_compose_model
from isolation_check.report import build_report, format_json_report, format_text_report
from isolation_check.rules.volumes import check_volumes

SECRET_SENTINEL_PW = "SECRET_PASSWORD_SENTINEL_XYZ98765"
SECRET_SENTINEL_TOKEN = "SECRET_API_TOKEN_SENTINEL_ABC12345"


class TestSecurityRedaction(unittest.TestCase):
    def test_secrets_in_compose_env_do_not_leak_into_reports(self):
        raw_a = {
            "name": "project_a",
            "services": {
                "db": {
                    "image": "postgres:16",
                    "environment": {
                        "POSTGRES_PASSWORD": SECRET_SENTINEL_PW,
                        "DATABASE_URL": f"postgres://user:{SECRET_SENTINEL_PW}@localhost:5432/db",
                        "TOKEN": SECRET_SENTINEL_TOKEN,
                    },
                    "volumes": [
                        {
                            "type": "volume",
                            "source": "db_data",
                            "target": "/var/lib/postgresql/data",
                            "read_only": False,
                        }
                    ],
                }
            },
            "volumes": {
                "db_data": {
                    "name": "shared_pgdata",
                }
            },
        }

        raw_b = {
            "name": "project_b",
            "services": {
                "db": {
                    "image": "postgres:16",
                    "volumes": [
                        {
                            "type": "volume",
                            "source": "db_data",
                            "target": "/var/lib/postgresql/data",
                            "read_only": False,
                        }
                    ],
                }
            },
            "volumes": {
                "db_data": {
                    "name": "shared_pgdata",
                }
            },
        }

        scope = EngineScope(scope_id="local-test")
        env_a = normalize_compose_model(raw_a, "env_a", "/path/a", scope)
        env_b = normalize_compose_model(raw_b, "env_b", "/path/b", scope)

        findings = check_volumes(env_a, env_b)
        report = build_report(findings, ["env_a", "env_b"], scope)

        text_output = format_text_report(report)
        json_output = format_json_report(report)

        # Assert secret sentinels are completely absent from text and JSON output
        self.assertNotIn(SECRET_SENTINEL_PW, text_output)
        self.assertNotIn(SECRET_SENTINEL_TOKEN, text_output)
        self.assertNotIn(SECRET_SENTINEL_PW, json_output)
        self.assertNotIn(SECRET_SENTINEL_TOKEN, json_output)

    def test_cli_error_does_not_leak_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            bad_json = Path(td) / "bad_with_secret.json"
            bad_json.write_text(f'{{"invalid_json": "{SECRET_SENTINEL_PW}"')  # Malformed JSON

            valid_json = Path(td) / "valid.json"
            valid_json.write_text('{"name": "valid", "services": {}, "volumes": {}}')

            err = io.StringIO()
            out = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                code = cli.main(["check", str(bad_json), str(valid_json)])

            self.assertEqual(code, 2)
            self.assertNotIn(SECRET_SENTINEL_PW, err.getvalue())
            self.assertNotIn(SECRET_SENTINEL_PW, out.getvalue())

    def test_redact_secrets_scrubs_postgres_uri_and_password_assignments(self):
        from isolation_check.collect.compose import redact_secrets

        raw = (
            f"compose error: DATABASE_URL=postgresql://myuser:{SECRET_SENTINEL_PW}@db:5432/app "
            f"and POSTGRES_PASSWORD={SECRET_SENTINEL_PW} and {SECRET_SENTINEL_TOKEN}"
        )
        scrubbed = redact_secrets(raw, [SECRET_SENTINEL_TOKEN])
        self.assertNotIn(SECRET_SENTINEL_PW, scrubbed)
        self.assertNotIn(SECRET_SENTINEL_TOKEN, scrubbed)
        self.assertIn("postgresql://myuser:[REDACTED]@db:5432/app", scrubbed)
        self.assertIn("POSTGRES_PASSWORD=[REDACTED]", scrubbed)

    def test_redact_secrets_quoted_passwords_and_at_in_uri_without_extra_secrets(self):
        from isolation_check.collect.compose import redact_secrets

        cases = [
            ('POSTGRES_PASSWORD: "my pw@123"', "POSTGRES_PASSWORD: [REDACTED]"),
            ("POSTGRES_PASSWORD: 'my:pw/123'", "POSTGRES_PASSWORD: [REDACTED]"),
            ('POSTGRES_PASSWORD="my_pw"', "POSTGRES_PASSWORD=[REDACTED]"),
            ("POSTGRES_PASSWORD=my_pw", "POSTGRES_PASSWORD=[REDACTED]"),
            (
                "postgres://user:p@ss#word@db:5432/app",
                "postgres://user:[REDACTED]@db:5432/app",
            ),
            (
                "postgresql://user:my@complex/password@db:5432/app",
                "postgresql://user:[REDACTED]@db:5432/app",
            ),
            (
                "postgresql://postgres:NormalPw1@db:5432/app?sslmode=require&connect_timeout=5",
                "postgresql://postgres:[REDACTED]@db:5432/app?sslmode=require&connect_timeout=5",
            ),
        ]
        for raw, expected in cases:
            scrubbed = redact_secrets(raw)
            self.assertEqual(scrubbed, expected)
            scrubbed_with_extra = redact_secrets(raw, ["my pw@123", "p@ss#word", "my@complex/password"])
            self.assertEqual(scrubbed_with_extra, expected)

    def test_redact_secrets_escaped_quotes_and_malformed_uris(self):
        from isolation_check.collect.compose import redact_secrets

        pw_cases = [
            ('POSTGRES_PASSWORD: "my\\"pw@123"', "POSTGRES_PASSWORD: [REDACTED]", ["my", "pw@123"]),
            ("POSTGRES_PASSWORD: 'my\\'pw@123'", "POSTGRES_PASSWORD: [REDACTED]", ["my", "pw@123"]),
            ('POSTGRES_PASSWORD="pa\\"ss=1"', "POSTGRES_PASSWORD=[REDACTED]", ["pa", "ss=1"]),
            ('POSTGRES_PASSWORD: "my\'pw@123"', "POSTGRES_PASSWORD: [REDACTED]", ["my'pw@123"]),
            ("POSTGRES_PASSWORD: 'my\"pw@123'", "POSTGRES_PASSWORD: [REDACTED]", ['my"pw@123']),
            ('POSTGRES_PASSWORD: "sp = : @ / # pw"', "POSTGRES_PASSWORD: [REDACTED]", ["sp = : @ / # pw"]),
            ("POSTGRES_PASSWORD=unquoted_pw", "POSTGRES_PASSWORD=[REDACTED]", ["unquoted_pw"]),
        ]
        for raw, expected, fragments in pw_cases:
            for extra in ((), fragments):
                scrubbed = redact_secrets(raw, extra)
                self.assertEqual(scrubbed, expected)
                for frag in fragments:
                    self.assertNotIn(frag, scrubbed)

        uri_cases = [
            ('DATABASE_URL=postgresql://u:p@"s@db:5432/app', ["p@\"s", '"s@db']),
            ("DATABASE_URL=postgresql://u:p\\'s@db:5432/app", ["p\\'s"]),
            ('DATABASE_URL="postgresql://u:p\\"s@db:5432/app"', ['p\\"s']),
            ("postgres://user:p@ss#word@db:5432/app", ["p@ss#word", "ss#word"]),
            ("postgresql://user:my@complex/password@db:5432/app?sslmode=require", ["my@complex/password"]),
        ]
        for raw, fragments in uri_cases:
            for extra in ((), fragments):
                scrubbed = redact_secrets(raw, extra)
                self.assertIn("[REDACTED]", scrubbed)
                for frag in fragments:
                    self.assertNotIn(frag, scrubbed)

    def test_multiline_compose_collect_and_stop_environment_redaction(self):
        from unittest.mock import MagicMock, patch
        from isolation_check.create.validate import ValidationError, collect_raw_compose_config
        from isolation_check.runtime.lifecycle import stop_environment

        multiline_err = (
            'service "db" invalid:\n'
            '  POSTGRES_PASSWORD: "my\\"pw@123"\n'
            '  DATABASE_URL=postgresql://u:p@"s@db:5432/app\n'
        )

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
            # 1. collect_raw_compose_config()
            fake_proc = MagicMock(returncode=1, stderr=multiline_err, stdout="")
            with patch("isolation_check.create.validate.subprocess.run", return_value=fake_proc):
                with self.assertRaises(ValidationError) as ctx:
                    collect_raw_compose_config(repo, ["compose.yaml"])
            msg = str(ctx.exception)
            self.assertIn("[REDACTED]", msg)
            self.assertNotIn("pw@123", msg)
            self.assertNotIn('p@"s', msg)

            # 2. stop_environment()
            wt = repo / ".worktrees" / "env1"
            (wt / ".isolation-check").mkdir(parents=True, exist_ok=True)
            manifest_data = {
                "worktree_path": str(wt),
                "compose": {
                    "base_compose_files": ["compose.yaml"],
                    "override_file": ".isolation-check/compose.override.yaml",
                    "env_file": ".isolation-check/isolation.env",
                },
                "isolation": {"compose_project_name": "proj1"},
                "database": {"dedicated_volume": "proj1_pgdata"},
            }
            manifest_file = wt / ".isolation-check" / "manifest.json"
            manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")
            rec_file = repo / ".isolation-check" / "environments" / "env1.json"
            rec_data = {"name": "env1", "worktree_path": str(wt), "compose_project_name": "proj1"}
            with patch(
                "isolation_check.runtime.lifecycle.locate_and_validate_environment",
                return_value=(rec_file, rec_data, manifest_file, manifest_data),
            ), \
                 patch("isolation_check.runtime.lifecycle.acquire_environment_lock"), \
                 patch(
                     "isolation_check.runtime.lifecycle._inspect_compose_containers",
                     return_value=[{"Name": "proj1-web-1", "Service": "web", "State": "running"}],
                 ), \
                 patch("isolation_check.runtime.lifecycle._run_compose_cmd", return_value=(1, "", multiline_err)):
                res = stop_environment("env1", repo_hint=repo)
            self.assertFalse(res.success)
            assert res.error is not None
            self.assertIn("[REDACTED]", res.error)
            self.assertNotIn("pw@123", res.error)
            self.assertNotIn('p@"s', res.error)

    def test_perform_create_rollback_redacts_known_secrets(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from isolation_check.create.manager import perform_create
        from isolation_check.create.spec import load_spec_from_cli

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            spec = load_spec_from_cli(
                name="env-secret-rb",
                repo_arg=str(repo),
                compose_files_arg=["compose.yaml"],
                app_service_arg="web",
                db_service_arg="db",
                db_env_var_arg="DATABASE_URL",
            )
            pw = "SyntheticCreateRollbackPw77"
            db_url = f"postgresql://postgres:{pw}@db:5432/postgres"
            fake_plan = SimpleNamespace(
                project_name="env-secret-rb",
                dedicated_volume="env-secret-rb_pgdata",
                app_port=3000,
                db_password=pw,
                database_url=db_url,
                redacted_database_url="postgresql://postgres:[REDACTED]@db:5432/postgres",
                override_compose_rel_path=".isolation-check/compose.override.yaml",
                env_rel_path=".isolation-check/isolation.env",
                manifest_rel_path=".isolation-check/manifest.json",
            )
            fake_dry = SimpleNamespace(valid=True, plan=fake_plan, base_commit="12345678", raw_compose={}, warnings=(), error=None)
            with patch("isolation_check.create.manager.perform_dry_run", return_value=fake_dry), \
                 patch("isolation_check.create.manager.create_worktree"), \
                 patch("isolation_check.create.manager.exclude_in_worktree"), \
                 patch("isolation_check.create.manager.write_generated_environment_files", return_value=[]), \
                 patch("isolation_check.create.verify.verify_generated_environment", side_effect=RuntimeError(f"boom {pw} {db_url}")), \
                 patch("isolation_check.create.manager.has_uncommitted_changes", return_value=False), \
                 patch("isolation_check.create.manager.remove_worktree"), \
                 patch("isolation_check.create.manager.delete_branch"):
                res = perform_create(spec)
            self.assertFalse(res.success)
            self.assertTrue(res.rolled_back)
            assert res.error is not None
            self.assertNotIn(pw, res.error)
            self.assertNotIn(db_url, res.error)
            self.assertIn("[REDACTED]", res.error)


if __name__ == "__main__":
    unittest.main()

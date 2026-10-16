"""The restore check can enforce an operator-supplied pilot account count."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "db" / "restore-check.sh"


@unittest.skipUnless(shutil.which("sh"), "POSIX shell required")
class RestoreCheckTests(unittest.TestCase):
    def test_optional_minimum_users_is_validated_and_enforced(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            backups = root / "backups"
            commands = root / "bin"
            backups.mkdir()
            commands.mkdir()
            (backups / "peakclip-20261015T000000Z.dump").write_bytes(b"dump")

            for name in ("createdb", "dropdb", "pg_restore"):
                path = commands / name
                path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
                path.chmod(0o755)
            psql = commands / "psql"
            psql.write_text(
                "#!/bin/sh\n"
                "case \"$*\" in\n"
                "  *information_schema.tables*) echo 14 ;;\n"
                "  *alembic_version*) echo revision ;;\n"
                "  *'count(*) FROM users'*) echo \"${RESTORE_CHECK_USERS:-3}\" ;;\n"
                "  *'count(*) FROM plans'*) echo 2 ;;\n"
                "  *) exit 2 ;;\n"
                "esac\n",
                encoding="utf-8")
            psql.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = str(commands) + os.pathsep + env.get("PATH", "")
            env["PEAKCLIP_BACKUP_DIR"] = str(backups)

            def run(*args, users="3"):
                env["RESTORE_CHECK_USERS"] = users
                return subprocess.run(["sh", str(SCRIPT), *args], env=env,
                                      capture_output=True, text=True)

            self.assertEqual(run().returncode, 0)  # Optional for schema-only checks.
            self.assertEqual(run("03").returncode, 0)  # Decimal leading zeroes are safe.
            below = run("4")
            self.assertEqual(below.returncode, 1)
            self.assertIn("ПРОВАЛ", below.stdout)
            for invalid in ("", "-1", "1.5", "1x", "1000000000"):
                with self.subTest(invalid=invalid):
                    result = run(invalid)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("Минимум пользователей", result.stderr)


if __name__ == "__main__":
    unittest.main()

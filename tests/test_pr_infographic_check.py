import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CHECKS_WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"


def extract_infographic_script() -> str:
    content = CHECKS_WORKFLOW.read_text(encoding="utf-8")
    match = re.search(
        r"python3 - <<'PY'\n(?P<body>.*?)\n[ \t]+PY\b",
        content,
        re.DOTALL,
    )
    if match is None:
        raise AssertionError(f"Could not find inline python3 heredoc in {CHECKS_WORKFLOW}")
    return textwrap.dedent(match.group("body"))


class PrInfographicCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = Path(tempfile.mkdtemp(prefix="pr-infographic-test-"))
        self.script = extract_infographic_script()

    def tearDown(self) -> None:
        shutil.rmtree(self.tempdir)

    def run_check(
        self,
        body: str,
        env_overrides: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        for key in ("GITHUB_REPOSITORY", "GITHUB_HEAD_REF", "GITHUB_SHA", "PR_HEAD_SHA"):
            env.pop(key, None)
        env["PR_BODY"] = body
        if env_overrides:
            env.update(env_overrides)
        return subprocess.run(
            [sys.executable, "-"],
            input=self.script,
            cwd=self.tempdir,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def create_file(self, rel_path: str, data: bytes = b"\x89PNG\r\n\x1a\nfake") -> Path:
        path = self.tempdir / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_workflow_declares_input_and_live_body_fetch(self) -> None:
        content = CHECKS_WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("require_infographic:", content)
        self.assertIn("if: github.event_name == 'pull_request' && inputs.require_infographic", content)
        self.assertIn("pull-requests: read", content)
        self.assertIn("GH_TOKEN: ${{ github.token }}", content)
        self.assertIn("PR_NUMBER: ${{ github.event.pull_request.number }}", content)
        self.assertIn('gh api "repos/${GITHUB_REPOSITORY}/pulls/${PR_NUMBER}"', content)
        self.assertNotIn("github.event.pull_request.body", content)

    def test_rejects_committed_repo_blob_image_with_slashed_branch(self) -> None:
        self.create_file("docs/pr-visuals/pr-infographic-check.jpg", b"\xff\xd8\xff\xe0jpeg")
        body = (
            "## Why\nAdd check.\n\n"
            "![Infographic](https://github.com/komaksym/pr-gate/blob/"
            "t3/add-pr-infographic-check/docs/pr-visuals/pr-infographic-check.jpg?raw=true)\n"
        )
        proc = self.run_check(
            body,
            {
                "GITHUB_REPOSITORY": "komaksym/pr-gate",
                "GITHUB_HEAD_REF": "t3/add-pr-infographic-check",
                "PR_HEAD_SHA": "0123456789abcdef0123456789abcdef01234567",
                "GITHUB_SHA": "0123456789abcdef0123456789abcdef01234567",
            },
        )
        self.assertNotEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("FAIL:", proc.stderr)
        self.assertIn("mutable branch-name", proc.stderr)
        self.assertIn("404 after", proc.stderr)
        self.assertIn("blob/<head_sha>/", proc.stderr)

    def test_accepts_committed_repo_blob_image_with_commit_sha(self) -> None:
        self.create_file("docs/pr-visuals/pr-infographic-check.png")
        sha = "abcdef0123456789abcdef0123456789abcdef01"
        body = (
            f"![Infographic](https://github.com/komaksym/pr-gate/blob/"
            f"{sha}/docs/pr-visuals/pr-infographic-check.png?raw=true)\n"
        )
        proc = self.run_check(
            body,
            {
                "GITHUB_REPOSITORY": "komaksym/pr-gate",
                "GITHUB_HEAD_REF": "t3/add-pr-infographic-check",
                "PR_HEAD_SHA": sha,
                # Ephemeral test-merge SHA must not affect the decision.
                "GITHUB_SHA": "ffffffffffffffffffffffffffffffffffffffff",
            },
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PASS:", proc.stdout)

    def test_rejects_repo_blob_with_wrong_repo_or_wrong_ref(self) -> None:
        self.create_file("docs/img.png")
        env = {
            "GITHUB_REPOSITORY": "komaksym/pr-gate",
            "GITHUB_HEAD_REF": "t3/add-pr-infographic-check",
            "PR_HEAD_SHA": "0123456789abcdef0123456789abcdef01234567",
            # The wrong-sha case below uses this ephemeral SHA: it must still reject.
            "GITHUB_SHA": "ffffffffffffffffffffffffffffffffffffffff",
        }
        cases = (
            (
                "wrong-org",
                "![img](https://github.com/other-org/pr-gate/blob/"
                "t3/add-pr-infographic-check/docs/img.png?raw=true)",
            ),
            (
                "wrong-repo",
                "![img](https://github.com/komaksym/other-repo/blob/"
                "t3/add-pr-infographic-check/docs/img.png?raw=true)",
            ),
            (
                "wrong-branch",
                "![img](https://github.com/komaksym/pr-gate/blob/main/docs/img.png?raw=true)",
            ),
            (
                "wrong-sha",
                "![img](https://github.com/komaksym/pr-gate/blob/"
                "ffffffffffffffffffffffffffffffffffffffff/docs/img.png?raw=true)",
            ),
            (
                "extra-prefix-segment",
                "![img](https://github.com/komaksym/pr-gate/blob/"
                "t3/add-pr-infographic-check/extra/docs/img.png?raw=true)",
            ),
        )
        for label, body in cases:
            with self.subTest(label=label):
                proc = self.run_check(body, env)
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertIn("FAIL:", proc.stderr)

    def test_rejects_image_syntax_inside_code_blocks_and_inline_code(self) -> None:
        cases = (
            (
                "backtick-fence-md",
                "```markdown\n![fake](https://github.com/user-attachments/assets/abc-123)\n```",
            ),
            (
                "tilde-fence-html",
                '~~~html\n<img src="https://github.com/user-attachments/assets/abc-123">\n~~~',
            ),
            (
                "inline-backtick-md",
                "Example: `![fake](https://github.com/user-attachments/assets/abc-123)`",
            ),
            (
                "inline-backtick-html",
                'Example: `<img src="https://raw.githubusercontent.com/org/repo/main/a.png">`',
            ),
            (
                "double-backtick-span",
                "Example: ``![fake](https://github.com/user-attachments/assets/abc-123)``",
            ),
        )
        for label, body in cases:
            with self.subTest(label=label):
                proc = self.run_check(body)
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertIn("FAIL:", proc.stderr)

    def test_accepts_real_image_outside_code_block(self) -> None:
        body = (
            "Example: `![fake](file:///tmp/bad.png)`\n\n"
            "![real](https://github.com/user-attachments/assets/real-123)\n"
        )
        proc = self.run_check(body)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PASS:", proc.stdout)

    def test_accepts_html_img_and_angle_bracket_markdown(self) -> None:
        self.create_file("docs/img.png")
        sha = "abcdef0123456789abcdef0123456789abcdef01"
        for body in (
            f'<img src="https://github.com/org/repo/blob/{sha}/docs/img.png?raw=true" alt="shot">',
            f"![shot](<https://github.com/org/repo/blob/{sha}/docs/img.png?raw=true>)",
        ):
            with self.subTest(body=body):
                proc = self.run_check(body, {"PR_HEAD_SHA": sha})
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_accepts_raw_githubusercontent_and_user_attachments(self) -> None:
        sha = "abcdef0123456789abcdef0123456789abcdef01"
        for body in (
            f"![ok](https://raw.githubusercontent.com/org/repo/{sha}/docs/diagram.webp)",
            "![ok](https://github.com/user-attachments/assets/12345678-1234-1234-1234-1234567890ab)",
        ):
            with self.subTest(body=body):
                proc = self.run_check(body)
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_rejects_raw_githubusercontent_with_branch_name(self) -> None:
        for body in (
            "![ok](https://raw.githubusercontent.com/org/repo/main/docs/diagram.webp)",
            "![ok](https://raw.githubusercontent.com/org/repo/feat/my-branch/docs/diagram.png)",
        ):
            with self.subTest(body=body):
                proc = self.run_check(
                    body,
                    {"PR_HEAD_SHA": "abcdef0123456789abcdef0123456789abcdef01"},
                )
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertIn("FAIL:", proc.stderr)
                self.assertIn("mutable branch-name", proc.stderr)
                self.assertIn("404 after", proc.stderr)

    def test_rejects_blob_url_using_github_sha_when_it_differs_from_pr_head_sha(self) -> None:
        self.create_file("docs/img.png")
        head_sha = "abcdef0123456789abcdef0123456789abcdef01"
        merge_sha = "ffffffffffffffffffffffffffffffffffffffff"
        env = {
            "GITHUB_REPOSITORY": "komaksym/pr-gate",
            "PR_HEAD_SHA": head_sha,
            "GITHUB_SHA": merge_sha,
        }
        rejected = self.run_check(
            f"![img](https://github.com/komaksym/pr-gate/blob/{merge_sha}/docs/img.png?raw=true)",
            env,
        )
        self.assertNotEqual(rejected.returncode, 0, rejected.stdout)
        self.assertIn("FAIL:", rejected.stderr)
        accepted = self.run_check(
            f"![img](https://github.com/komaksym/pr-gate/blob/{head_sha}/docs/img.png?raw=true)",
            env,
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn("PASS:", accepted.stdout)

    def test_raw_githubusercontent_requires_exact_repo_and_pr_head_sha(self) -> None:
        head_sha = "abcdef0123456789abcdef0123456789abcdef01"
        merge_sha = "ffffffffffffffffffffffffffffffffffffffff"
        env = {
            "GITHUB_REPOSITORY": "komaksym/pr-gate",
            "PR_HEAD_SHA": head_sha,
            "GITHUB_SHA": merge_sha,
        }
        cases = (
            (
                "wrong-repo",
                f"![img](https://raw.githubusercontent.com/komaksym/other-repo/{head_sha}/docs/img.png)",
                "must reference komaksym/pr-gate",
            ),
            (
                "wrong-org",
                f"![img](https://raw.githubusercontent.com/other-org/pr-gate/{head_sha}/docs/img.png)",
                "must reference komaksym/pr-gate",
            ),
            (
                "github-sha-not-pr-head-sha",
                f"![img](https://raw.githubusercontent.com/komaksym/pr-gate/{merge_sha}/docs/img.png)",
                "did not match PR_HEAD_SHA",
            ),
            (
                "other-sha",
                "![img](https://raw.githubusercontent.com/komaksym/pr-gate/"
                "0123456789abcdef0123456789abcdef01234567/docs/img.png)",
                "did not match PR_HEAD_SHA",
            ),
        )
        for label, body, message in cases:
            with self.subTest(label=label):
                proc = self.run_check(body, env)
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertIn("FAIL:", proc.stderr)
                self.assertIn(message, proc.stderr)
        accepted = self.run_check(
            f"![img](https://raw.githubusercontent.com/komaksym/pr-gate/{head_sha}/docs/img.png)",
            env,
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn("PASS:", accepted.stdout)

    def test_accepts_blob_with_any_40hex_sha_when_no_sha_env(self) -> None:
        self.create_file("docs/img.png")
        sha = "0123456789abcdef0123456789abcdef01234567"
        body = f"![ok](https://github.com/org/repo/blob/{sha}/docs/img.png?raw=true)"
        proc = self.run_check(body)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_accepts_when_second_image_is_valid(self) -> None:
        body = (
            "![badge](https://img.shields.io/badge/ci-pass-green.png)\n"
            "![infographic](https://github.com/user-attachments/assets/abc-123)\n"
        )
        proc = self.run_check(body)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_rejects_empty_body_or_missing_image(self) -> None:
        for body in ("", "   \n  ", "## Why\nNo image here."):
            with self.subTest(body=body):
                proc = self.run_check(body)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("FAIL:", proc.stderr)

    def test_rejects_invalid_urls_and_missing_or_empty_files(self) -> None:
        self.create_file("docs/empty.png", b"")
        self.create_file("docs/notes.md", b"hello")
        cases = (
            "![local](file:///tmp/img.png)",
            "![abs](/tmp/img.png)",
            "![rel](docs/img.png)",
            "![http](http://raw.githubusercontent.com/org/repo/main/img.png)",
            "![no-raw](https://github.com/org/repo/blob/main/docs/empty.png)",
            "![empty](https://github.com/org/repo/blob/main/docs/empty.png?raw=true)",
            "![missing](https://github.com/org/repo/blob/main/docs/missing.png?raw=true)",
            "![ext](https://github.com/org/repo/blob/main/docs/notes.md?raw=true)",
            "![traversal](https://github.com/org/repo/blob/main/../etc/passwd.png?raw=true)",
            "![host](https://example.com/infographic.png)",
            "![raw-no-ext](https://raw.githubusercontent.com/org/repo/main/docs/diagram.svg)",
        )
        for body in cases:
            with self.subTest(body=body):
                proc = self.run_check(body)
                self.assertNotEqual(proc.returncode, 0, proc.stdout)
                self.assertIn("FAIL:", proc.stderr)


if __name__ == "__main__":
    unittest.main()

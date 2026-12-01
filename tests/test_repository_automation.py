"""Policy tests for the repository's own automation.

The workflows, the composite Action and the helper scripts are part of what
adopters run, so they get the same regression treatment as the linter. The
checks parse YAML line by line on purpose: the runtime has no dependencies and
the suite must not grow one just to read its own CI files.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
ACTION = ROOT / "action.yml"
SHA_PIN = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d+(\.\d+)*$")


def _uses(path: Path) -> list[str]:
    refs = []
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*(?:-\s+)?uses:\s*(.+?)\s*$", line)
        if match:
            refs.append(match.group(1))
    return refs


def _block(text: str, key: str) -> list[str]:
    """Lines of a top-level mapping such as ``inputs:``, without the key line."""
    lines = text.splitlines()
    start = lines.index(f"{key}:")
    out = []
    for line in lines[start + 1 :]:
        if line and not line.startswith(" "):
            break
        out.append(line)
    return out


def _children(block: list[str], indent: int) -> dict[str, list[str]]:
    children: dict[str, list[str]] = {}
    current = None
    for line in block:
        match = re.match(rf"^ {{{indent}}}([\w-]+):\s*$", line)
        if match:
            current = match.group(1)
            children[current] = []
        elif current is not None:
            children[current].append(line)
    return children


def _action_step_script(name: str) -> str:
    """The ``run: |`` body of the named composite step, dedented."""
    lines = ACTION.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"    - name: {name}")
    run = next(i for i in range(start, len(lines)) if lines[i] == "      run: |")
    body = []
    for line in lines[run + 1 :]:
        if line.strip() and not line.startswith("        "):
            break
        body.append(line)
    return textwrap.dedent("\n".join(body)) + "\n"


class PinnedAndLeastPrivilegeTests(unittest.TestCase):
    def test_locked_certifi_excludes_the_compromised_ca(self) -> None:
        lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        certifi = next(package for package in lock["package"] if package["name"] == "certifi")
        self.assertGreaterEqual(tuple(map(int, certifi["version"].split("."))), (2026, 10, 19))

    @unittest.skipIf(os.name == "nt", "the POSIX shell stub runs on Unix; CI exercises the real Action on Windows")
    def test_failed_pip_bootstrap_stops_before_installing_the_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake = root / "python3"
            fake.write_text(f"#!{sys.executable}\n" + textwrap.dedent('''\
                import json, os, pathlib, sys
                if sys.argv[1:3] == ['-m', 'venv']:
                    target = pathlib.Path(sys.argv[3]) / 'bin' / 'python'
                    target.parent.mkdir(parents=True)
                    target.write_bytes(pathlib.Path(__file__).read_bytes())
                    target.chmod(0o755)
                elif sys.argv[1:4] == ['-m', 'pip', 'install']:
                    with open(os.environ['CALLS'], 'a', encoding='utf-8') as out:
                        out.write(json.dumps(sys.argv[1:]) + '\\n')
                    if any(arg.startswith('pip @ https://') for arg in sys.argv):
                        sys.exit(37)
                elif sys.argv[1] == '-c' and 'sysconfig.get_path' in sys.argv[2]:
                    print(pathlib.Path(__file__).parent)
                '''), encoding="utf-8")
            fake.chmod(0o755)
            calls = root / "calls.jsonl"
            result = subprocess.run(
                ["bash", "-c", _action_step_script("Install the exact WhyKit action revision")],
                env={**os.environ, "PATH": str(root) + os.pathsep + os.environ["PATH"],
                     "RUNNER_TEMP": str(root), "WHYKIT_ACTION_PATH": str(ROOT), "CALLS": str(calls)},
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 37, result.stdout + result.stderr)
            argv = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(argv), 1)
            self.assertIn('--isolated', argv[0])
            self.assertIn('pip @ https://files.pythonhosted.org/packages/3f/06/3e4420302363fbb71be3c7f35ce042f54bfca330e3e66b3a2e3c4cca579f/pip-26.2.2-py3-none-any.whl#sha256=fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70', argv[0])

    def test_every_remote_action_is_pinned_to_a_commit_with_a_version_comment(self) -> None:
        for path in [*WORKFLOWS, ACTION]:
            for ref in _uses(path):
                if ref.startswith("./"):
                    continue
                with self.subTest(file=path.name, ref=ref):
                    self.assertRegex(ref, SHA_PIN)

    def test_workflows_declare_top_level_permissions(self) -> None:
        for path in WORKFLOWS:
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertRegex(text, r"(?m)^permissions:")
                self.assertNotIn("write-all", text)
                self.assertNotIn("pull_request_target", text)

    def test_checkouts_do_not_persist_the_token(self) -> None:
        for path in WORKFLOWS:
            lines = path.read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines):
                if "uses: actions/checkout@" not in line:
                    continue
                indent = len(line) - len(line.lstrip(" -"))
                step = []
                for following in lines[index + 1 :]:
                    stripped = following.lstrip(" ")
                    if following.strip() and (
                        len(following) - len(stripped) < indent or stripped.startswith("- ")
                    ):
                        break
                    step.append(following)
                with self.subTest(file=path.name, line=index + 1):
                    self.assertIn("persist-credentials: false", "\n".join(step))

    def test_release_publishing_fires_only_on_version_tags_without_caches(self) -> None:
        text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        triggers = "\n".join(_block(text, "on"))
        self.assertEqual(triggers.strip(), 'push:\n    tags: ["v*"]')
        self.assertNotIn("enable-cache: true", text)
        # No other workflow may hold the OIDC permission PyPI trusts.
        # The one exception is the Pages deploy job, which the deployment API
        # requires to hold an OIDC token; it is confined to that job below.
        for path in WORKFLOWS:
            if path.name != "release.yml":
                text = path.read_text(encoding="utf-8")
                with self.subTest(file=path.name):
                    self.assertNotIn("pypi-publish", text)
                    if path.name == "pages.yml":
                        self._assert_pages_oidc_is_confined(text)
                    elif path.name == "mcp-registry.yml":
                        self._assert_mcp_registry_oidc_is_confined(text)
                    else:
                        self.assertNotRegex(text, r"(?m)^\s*id-token:\s*write")

    def _assert_mcp_registry_oidc_is_confined(self, text: str) -> None:
        # The MCP Registry needs an OIDC token to prove the org namespace. The
        # job holding it is manual, main-only, builds nothing and runs only
        # the signature-verified registry client: PyPI's trusted publisher is
        # bound to release.yml and the pypi environment, never to this file.
        self.assertEqual("\n".join(_block(text, "on")).strip(), "workflow_dispatch:")
        self.assertNotRegex("\n".join(_block(text, "permissions")), r"id-token")
        jobs = _children(_block(text, "jobs"), 2)
        self.assertEqual(list(jobs), ["publish"])
        publish = "\n".join(jobs["publish"])
        self.assertIn("if: github.ref == 'refs/heads/main'", publish)
        self.assertNotIn("environment:", publish)
        for forbidden in ("uv build", "twine", "pip install", "setup-python", "setup-uv", "secrets.", "contents: write"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, publish)
        self.assertEqual(
            [ref.split("@", 1)[0] for ref in re.findall(r"uses:\s*(\S+)", publish)],
            ["actions/checkout", "sigstore/cosign-installer"],
        )
        self.assertIn("cosign verify-blob", publish)
        self.assertIn("./mcp-publisher login github-oidc", publish)

    def _assert_pages_oidc_is_confined(self, text: str) -> None:
        self.assertNotRegex("\n".join(_block(text, "permissions")), r"id-token")
        jobs = _children(_block(text, "jobs"), 2)
        holders = [name for name, lines in jobs.items() if re.search(r"(?m)^\s*id-token:\s*write", "\n".join(lines))]
        self.assertEqual(holders, ["deploy"])
        deploy = "\n".join(jobs["deploy"])
        self.assertIn("name: github-pages", deploy)
        self.assertNotIn("actions/checkout", deploy)
        self.assertNotRegex(deploy, r"(?m)^\s*run:")
        self.assertEqual(
            [ref.split("@", 1)[0] for ref in re.findall(r"uses:\s*(\S+)", deploy)],
            ["actions/deploy-pages"],
        )

    def test_pages_smoke_checks_the_assembled_site_before_upload(self) -> None:
        pages = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
        jobs = _children(_block(pages, "jobs"), 2)
        build = "\n".join(jobs["build"])
        commands = (
            "bash scripts/build-site.sh _site",
            "npx playwright test --config playwright.pages.config.ts",
            "uses: actions/upload-pages-artifact@",
            "path: _site",
        )
        order = [build.index(command) for command in commands]
        self.assertEqual(order, sorted(order))
        self.assertNotIn("continue-on-error", build)
        self.assertIn("    needs: build", jobs["deploy"])
        self.assertNotIn("always()", "\n".join(jobs["deploy"]))

    def test_release_build_is_shared_with_a_pull_request_dry_run(self) -> None:
        # The build half of the release must run on pull requests, so a broken
        # release step shows up before a tag does, and it must be the same job
        # the tag run uses: release.yml calls it instead of keeping a copy.
        build = (ROOT / ".github" / "workflows" / "release-build.yml").read_text(encoding="utf-8")
        triggers = _children(_block(build, "on"), 2)
        self.assertEqual(set(triggers), {"pull_request", "workflow_call"})
        self.assertRegex("\n".join(triggers["workflow_call"]), r"release:\n\s+description: .+\n\s+type: boolean\n\s+required: true")
        for forbidden in ("id-token", "environment:", "pypi-publish", "enable-cache: true", "secrets"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, build)
        for step in ("Verify release provenance", "The tag must match the package version"):
            with self.subTest(step=step):
                self.assertRegex(build, rf"- name: {step}\n\s+if: \$\{{\{{ inputs\.release \}}\}}\n")
        for needle in ("uv build", "scripts/check_dist.py", "twine check --strict", "cyclonedx-py", "name: release-distributions", "name: release-sbom"):
            with self.subTest(needle=needle):
                self.assertIn(needle, build)

        release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        jobs = _children(_block(release, "jobs"), 2)
        self.assertEqual(set(jobs), {"quality", "build", "publish"})
        self.assertIn("    uses: ./.github/workflows/release-build.yml", jobs["build"])
        self.assertIn("      release: true", jobs["build"])
        self.assertIn("    needs: quality", jobs["build"])
        self.assertNotIn("uv build", release, "the release must not keep its own copy of the build steps")

    def test_dependabot_covers_every_ecosystem_with_a_cooldown(self) -> None:
        text = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        entries = text.split("- package-ecosystem: ")[1:]
        ecosystems = {entry.split()[0] for entry in entries}
        self.assertEqual(ecosystems, {"uv", "github-actions", "npm"})
        for entry in entries:
            with self.subTest(ecosystem=entry.split()[0]):
                self.assertRegex(entry, r"cooldown:\s+default-days: \d+")


class CompositeActionContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = ACTION.read_text(encoding="utf-8")

    def test_inputs_and_outputs_are_documented_and_used(self) -> None:
        inputs = _children(_block(self.text, "inputs"), 2)
        outputs = _children(_block(self.text, "outputs"), 2)
        self.assertEqual(
            set(inputs),
            {"root", "profile", "strict", "base", "history", "today", "annotations", "sarif", "comment", "github-token",
             "affected", "affected-sensitivity"},
        )
        self.assertEqual(set(outputs), {"version", "sarif-file"})
        for name, body in [*inputs.items(), *outputs.items()]:
            with self.subTest(name=name):
                self.assertTrue(any(line.strip().startswith("description:") for line in body))
        for name, body in inputs.items():
            with self.subTest(input=name):
                self.assertIn("    required: false", body)
                self.assertIn("${{ inputs." + name + " }}", self.text)
        referenced = set(re.findall(r"inputs\.([\w-]+)", self.text))
        self.assertLessEqual(referenced, set(inputs))

    def test_inputs_reach_shell_only_through_the_environment(self) -> None:
        # `${{ inputs.x }}` inside a run script is template injection; values
        # must arrive as environment variables and be quoted by the shell.
        scripts = re.findall(r"run: \|\n((?:        .*\n|\n)+)", self.text)
        self.assertGreaterEqual(len(scripts), 4)
        for script in scripts:
            self.assertNotIn("${{", script)

    @unittest.skipIf(os.name == "nt" or shutil.which("bash") is None, "needs a POSIX bash")
    def test_gates_validate_inputs_and_forward_today(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / "argv"
            fake = Path(tmp) / "whykit"
            fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\n', encoding="utf-8")
            fake.chmod(0o755)
            base_env = {**os.environ, "WHYKIT": str(fake), "WHYKIT_ROOT": "vault", "WHYKIT_ANNOTATIONS": "false"}

            def run(step: str, **env: str) -> subprocess.CompletedProcess[str]:
                record.unlink(missing_ok=True)
                return subprocess.run(
                    ["bash", "-c", _action_step_script(step)],
                    cwd=ROOT, env={**base_env, **env}, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=30,
                )

            lint = "Lint the vault (legacy mode)"
            ok = run(lint, WHYKIT_STRICT="true", WHYKIT_TODAY="2026-09-17")
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertEqual(
                record.read_text(encoding="utf-8").split(),
                ["lint", "--root", "vault", "--strict", "--today", "2026-09-17"],
            )
            bad_strict = run(lint, WHYKIT_STRICT="yes", WHYKIT_TODAY="")
            self.assertEqual(bad_strict.returncode, 2)
            self.assertIn("strict must be", bad_strict.stdout)
            self.assertFalse(record.exists())
            bad_today = run(lint, WHYKIT_STRICT="false", WHYKIT_TODAY="2026-09-17; rm -rf /")
            self.assertEqual(bad_today.returncode, 2)
            self.assertIn("today must be", bad_today.stdout)
            self.assertFalse(record.exists())

            gate = "Repository policy gate"
            policy = run(
                gate, WHYKIT_PROFILE="ci", WHYKIT_HISTORY="false", WHYKIT_BASE="",
                WHYKIT_BASE_SHA="", WHYKIT_EVENT="push", WHYKIT_TODAY="2026-09-17",
            )
            self.assertEqual(policy.returncode, 0, policy.stdout + policy.stderr)
            self.assertEqual(
                record.read_text(encoding="utf-8").split(),
                ["check", "--root", "vault", "--profile", "ci", "--today", "2026-09-17"],
            )
            bad_history = run(
                gate, WHYKIT_PROFILE="ci", WHYKIT_HISTORY="maybe", WHYKIT_BASE="",
                WHYKIT_BASE_SHA="", WHYKIT_EVENT="push", WHYKIT_TODAY="",
            )
            self.assertEqual(bad_history.returncode, 2)
            self.assertFalse(record.exists())

            annotated = run(
                gate, WHYKIT_PROFILE="ci", WHYKIT_HISTORY="false", WHYKIT_BASE="",
                WHYKIT_BASE_SHA="", WHYKIT_EVENT="push", WHYKIT_TODAY="", WHYKIT_ANNOTATIONS="true",
            )
            self.assertEqual(annotated.returncode, 0, annotated.stdout + annotated.stderr)
            self.assertEqual(
                record.read_text(encoding="utf-8").split(),
                ["check", "--root", "vault", "--profile", "ci", "--format", "github"],
            )
            annotated_lint = run(lint, WHYKIT_STRICT="false", WHYKIT_TODAY="", WHYKIT_ANNOTATIONS="true")
            self.assertEqual(annotated_lint.returncode, 0, annotated_lint.stdout + annotated_lint.stderr)
            self.assertEqual(record.read_text(encoding="utf-8").split(), ["lint", "--root", "vault", "--format", "github"])
            for step, extra in ((gate, {"WHYKIT_PROFILE": "ci", "WHYKIT_HISTORY": "false", "WHYKIT_BASE": "",
                                        "WHYKIT_BASE_SHA": "", "WHYKIT_EVENT": "push", "WHYKIT_TODAY": ""}),
                                (lint, {"WHYKIT_STRICT": "false", "WHYKIT_TODAY": ""})):
                bad = run(step, WHYKIT_ANNOTATIONS="yes", **extra)
                with self.subTest(step=step):
                    self.assertEqual(bad.returncode, 2)
                    self.assertIn("annotations must be", bad.stdout)
                    self.assertFalse(record.exists())

    @unittest.skipIf(os.name == "nt" or shutil.which("bash") is None, "needs a POSIX bash")
    def test_sarif_export_tolerates_findings_but_not_failures(self) -> None:
        self.assertRegex(
            self.text,
            r"uses: github/codeql-action/upload-sarif@[0-9a-f]{40} # v\d+(\.\d+)*\n"
            r"      with:\n        sarif_file: \$\{\{ steps\.sarif\.outputs\.file \}\}",
        )
        with tempfile.TemporaryDirectory() as tmp:
            record = Path(tmp) / "argv"
            output = Path(tmp) / "github-output"
            fake = Path(tmp) / "whykit"

            def run(exit_code: int, **env: str) -> subprocess.CompletedProcess[str]:
                record.unlink(missing_ok=True)
                output.write_text("", encoding="utf-8")
                fake.write_text(
                    f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\necho \'{{"version": "2.1.0"}}\'\nexit {exit_code}\n',
                    encoding="utf-8",
                )
                fake.chmod(0o755)
                return subprocess.run(
                    ["bash", "-c", _action_step_script("Export lint findings as SARIF")],
                    cwd=ROOT, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=30,
                    env={**os.environ, "WHYKIT": str(fake), "WHYKIT_ROOT": "vault", "RUNNER_TEMP": tmp,
                         "GITHUB_OUTPUT": str(output), "WHYKIT_SARIF": "true", "WHYKIT_TODAY": "", **env},
                )

            for exit_code in (0, 1):
                with self.subTest(whykit_exit=exit_code):
                    ok = run(exit_code, WHYKIT_TODAY="2026-09-17")
                    self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
                    self.assertEqual(
                        record.read_text(encoding="utf-8").split(),
                        ["lint", "--root", "vault", "--format", "sarif", "--today", "2026-09-17"],
                    )
                    written = output.read_text(encoding="utf-8").strip()
                    self.assertRegex(written, r"^file=.+\.sarif$")
                    report = Path(written.removeprefix("file="))
                    self.assertEqual(report.parent, Path(tmp))
                    self.assertEqual(json.loads(report.read_text(encoding="utf-8")), {"version": "2.1.0"})
            broken = run(2)
            self.assertEqual(broken.returncode, 2)
            self.assertEqual(output.read_text(encoding="utf-8"), "")
            bad_flag = run(0, WHYKIT_SARIF="yes")
            self.assertEqual(bad_flag.returncode, 2)
            self.assertIn("sarif must be", bad_flag.stdout)
            self.assertFalse(record.exists())
            bad_today = run(0, WHYKIT_TODAY="tomorrow")
            self.assertEqual(bad_today.returncode, 2)
            self.assertFalse(record.exists())


@unittest.skipIf(shutil.which("git") is None or os.name == "nt" or shutil.which("bash") is None, "needs git and bash")
class AffectedReportStepTests(unittest.TestCase):
    """`affected: "true"`: an advisory report in the summary and the PR comment."""

    STEP = "Affected decisions report"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.calls = self.tmp / "argv"
        self.summary = self.tmp / "summary.md"
        self.output = self.tmp / "output"
        self.fake = self.tmp / "whykit"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_step(self, exit_code: int = 0, **env: str) -> subprocess.CompletedProcess[str]:
        self.fake.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.calls}"\nprintf "### WhyKit: decisions this change touches\\n"\nexit {exit_code}\n',
            encoding="utf-8",
        )
        self.fake.chmod(0o755)
        for path in (self.calls, self.summary, self.output):
            path.unlink(missing_ok=True)
        values = {
            "WHYKIT": str(self.fake), "WHYKIT_ROOT": "decisions", "WHYKIT_AFFECTED": "true",
            "WHYKIT_AFFECTED_SENSITIVITY": "public", "WHYKIT_BASE": "", "WHYKIT_TODAY": "",
            "WHYKIT_BASE_SHA": "abc123", "WHYKIT_EVENT": "pull_request", "RUNNER_TEMP": str(self.tmp),
            "GITHUB_STEP_SUMMARY": str(self.summary), "GITHUB_OUTPUT": str(self.output), **env,
        }
        return subprocess.run(
            ["bash", "-c", _action_step_script(self.STEP)], cwd=ROOT, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=30, env={**os.environ, **values},
        )

    def test_step_is_opt_in_runs_before_the_comment_and_never_sees_the_token(self) -> None:
        text = ACTION.read_text(encoding="utf-8")
        step = text.split(f"    - name: {self.STEP}\n", 1)[1].split("\n    - name: ", 1)[0]
        self.assertIn("if: inputs.affected != 'false'", step)
        self.assertNotIn("TOKEN", step)
        self.assertLess(text.index(self.STEP), text.index("Decision diff comment"))
        self.assertLess(text.index(self.STEP), text.index("Repository policy gate"))
        comment = text.split("    - name: Decision diff comment\n", 1)[1].split("\n    - name: ", 1)[0]
        self.assertIn("WHYKIT_AFFECTED_FILE: ${{ steps.affected.outputs.file }}", comment)

    def test_runs_the_report_with_the_pr_base_and_ceiling(self) -> None:
        ok = self.run_step(WHYKIT_TODAY="2026-11-12")
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertEqual(
            self.calls.read_text(encoding="utf-8").split(),
            ["affected", "--root", "decisions", "--base", "abc123", "--format", "markdown",
             "--max-sensitivity", "public", "--today", "2026-11-12"],
        )
        self.assertIn("decisions this change touches", self.summary.read_text(encoding="utf-8"))
        report = self.output.read_text(encoding="utf-8").strip().removeprefix("file=")
        self.assertTrue(Path(report).is_file())

    def test_validation_skips_and_advisory_failure(self) -> None:
        for env, message in (({"WHYKIT_AFFECTED": "yes"}, "affected must be"),
                             ({"WHYKIT_AFFECTED_SENSITIVITY": "secret"}, "affected-sensitivity must be"),
                             ({"WHYKIT_TODAY": "2026-11-12; rm -rf /"}, "today must be")):
            with self.subTest(env=env):
                bad = self.run_step(**env)
                self.assertEqual(bad.returncode, 2)
                self.assertIn(message, bad.stdout)
                self.assertFalse(self.calls.exists())
        push = self.run_step(WHYKIT_BASE_SHA="", WHYKIT_EVENT="push")
        self.assertEqual(push.returncode, 0)
        self.assertIn("skipped", push.stdout)
        self.assertFalse(self.calls.exists())
        failed = self.run_step(exit_code=2)
        self.assertEqual(failed.returncode, 0, "the report is advisory")
        self.assertIn("::warning::", failed.stdout)
        self.assertFalse(self.output.exists())


@unittest.skipIf(shutil.which("git") is None or os.name == "nt", "needs git and symlinks")
class DecisionDiffCommentTests(unittest.TestCase):
    """`comment: "true"`: one sticky comment, pull_request only, never for forks."""

    STEP = "Decision diff comment"

    def test_step_is_opt_in_and_reads_the_token_from_an_input(self) -> None:
        text = ACTION.read_text(encoding="utf-8")
        step = text.split(f"    - name: {self.STEP}\n", 1)[1].split("\n    - name: ", 1)[0]
        self.assertIn("if: inputs.comment != 'false'", step)
        self.assertIn("WHYKIT_GITHUB_TOKEN: ${{ inputs.github-token }}", step)
        self.assertNotIn("\n        GITHUB_TOKEN:", step)
        # Only the comment poster sees the token; `whykit diff` reads the
        # change under review and never needs it.
        self.assertIn('env -u WHYKIT_GITHUB_TOKEN "${args[@]}"', step)
        self.assertIn('GITHUB_TOKEN="${WHYKIT_GITHUB_TOKEN:-}" "$WHYKIT_PYTHON"', step)
        self.assertIn("default: ${{ github.token }}", text)
        # The step must come before the gates, so a failing gate still leaves the comment.
        self.assertLess(text.index(self.STEP), text.index("Repository policy gate"))
        self.assertLess(text.index(self.STEP), text.index("Lint the vault (legacy mode)"))

    def test_only_comment_workflow_grants_pull_request_write_to_one_same_repository_job(self) -> None:
        text = (ROOT / ".github" / "workflows" / "decision-diff.yml").read_text(encoding="utf-8")
        self.assertEqual([line.strip() for line in _block(text, "on") if line.strip()], ["pull_request:"])
        jobs = _children(_block(text, "jobs"), 2)
        writers = [name for name, body in jobs.items() if any("pull-requests: write" in line for line in body)]
        self.assertEqual(writers, ["decision-diff"])
        job = "\n".join(jobs["decision-diff"])
        permissions = job.split("permissions:", 1)[1].split("steps:", 1)[0]
        self.assertEqual(
            [line.strip() for line in permissions.splitlines() if line.strip()],
            ["contents: read", "pull-requests: write"],
        )
        self.assertIn("github.event_name == 'pull_request'", job)
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", job)
        self.assertIn('comment: "true"', job)
        for path in WORKFLOWS:
            if path.name != "decision-diff.yml":
                with self.subTest(file=path.name):
                    self.assertNotIn("pull-requests: write", path.read_text(encoding="utf-8"))

    @unittest.skipIf(os.name == "nt" or shutil.which("bash") is None, "needs a POSIX bash")
    def test_comment_step_validates_inputs_and_skips_forks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "whykit-argv"
            posted = Path(tmp) / "python-argv"
            summary = Path(tmp) / "summary.md"
            fake = Path(tmp) / "whykit"
            fake.write_text(
                f'#!/bin/sh\nprintf "%s\\n" "$@" > "{calls}"\n'
                'printf "<!-- whykit-diff root=vault -->\\nreport\\n"\n',
                encoding="utf-8",
            )
            fake.chmod(0o755)
            python = Path(tmp) / "python"
            python.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{posted}"\n', encoding="utf-8")
            python.chmod(0o755)

            def run(**env: str) -> subprocess.CompletedProcess[str]:
                for path in (calls, posted, summary):
                    path.unlink(missing_ok=True)
                values = {
                    "WHYKIT": str(fake), "WHYKIT_PYTHON": str(python), "WHYKIT_ACTION_PATH": "/action",
                    "WHYKIT_ROOT": "vault", "WHYKIT_COMMENT": "true", "WHYKIT_BASE": "", "WHYKIT_TODAY": "",
                    "WHYKIT_BASE_SHA": "abc123", "WHYKIT_PR_NUMBER": "7", "WHYKIT_EVENT": "pull_request",
                    "WHYKIT_REPOSITORY": "example/vault", "WHYKIT_HEAD_REPO": "example/vault",
                    "RUNNER_TEMP": tmp, "GITHUB_STEP_SUMMARY": str(summary), **env,
                }
                return subprocess.run(
                    ["bash", "-c", _action_step_script(self.STEP)],
                    cwd=ROOT, text=True, encoding="utf-8", errors="replace", capture_output=True, timeout=30,
                    env={**os.environ, **values},
                )

            ok = run(WHYKIT_TODAY="2026-09-17")
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertEqual(
                calls.read_text(encoding="utf-8").split(),
                ["diff", "--root", "vault", "--head", "HEAD", "--format", "markdown",
                 "--base", "abc123", "--today", "2026-09-17"],
            )
            self.assertIn("<!-- whykit-diff root=vault -->", summary.read_text(encoding="utf-8"))
            argv = posted.read_text(encoding="utf-8").split("\n")
            self.assertEqual(argv[0], "/action/scripts/pr_comment.py")
            self.assertEqual(argv[3:7], ["--repository", "example/vault", "--pull", "7"])

            explicit = run(WHYKIT_BASE="origin/main")
            self.assertEqual(explicit.returncode, 0, explicit.stdout + explicit.stderr)
            self.assertIn("origin/main", calls.read_text(encoding="utf-8").split())

            fork = run(WHYKIT_HEAD_REPO="someone/fork")
            self.assertEqual(fork.returncode, 0, fork.stdout + fork.stderr)
            self.assertTrue(calls.exists())
            self.assertTrue(summary.exists())
            self.assertFalse(posted.exists(), "a fork must never get a comment")

            push = run(WHYKIT_EVENT="push")
            self.assertEqual(push.returncode, 0)
            self.assertFalse(calls.exists())
            self.assertFalse(posted.exists())

            affected = Path(tmp) / "affected.md"
            affected.write_text("### WhyKit: decisions this change touches\n", encoding="utf-8")
            body_copy = Path(tmp) / "body-copy"
            python.write_text(
                f'#!/bin/sh\nprintf "%s\\n" "$@" > "{posted}"\ncp "$3" "{body_copy}"\n', encoding="utf-8")
            joined = run(WHYKIT_AFFECTED_FILE=str(affected))
            self.assertEqual(joined.returncode, 0, joined.stdout + joined.stderr)
            body = body_copy.read_text(encoding="utf-8")
            self.assertTrue(body.startswith("<!-- whykit-diff root=vault -->"))
            self.assertIn("decisions this change touches", body)

            target = run(WHYKIT_EVENT="pull_request_target")
            self.assertEqual(target.returncode, 0)
            self.assertFalse(posted.exists())

            for env, message in (({"WHYKIT_COMMENT": "yes"}, "comment must be"),
                                 ({"WHYKIT_TODAY": "2026-09-17; id"}, "today must be")):
                bad = run(**env)
                with self.subTest(env=env):
                    self.assertEqual(bad.returncode, 2)
                    self.assertIn(message, bad.stdout)
                    self.assertFalse(posted.exists())


class InstallHooksTests(unittest.TestCase):
    def _git(self, *args: str, cwd: Path) -> None:
        subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, timeout=30)

    def test_installs_into_a_linked_worktree(self) -> None:
        # In a linked worktree `.git` is a file, so a hard-coded .git/hooks
        # path cannot exist. The hook must land where Git will look for it.
        with tempfile.TemporaryDirectory() as tmp:
            main = Path(tmp) / "main"
            (main / "scripts").mkdir(parents=True)
            for name in ("install-hooks.sh", "pre-commit"):
                shutil.copy2(ROOT / "scripts" / name, main / "scripts" / name)
            self._git("init", "-q", "-b", "main", cwd=main)
            self._git("add", ".", cwd=main)
            self._git(
                "-c", "user.name=Example", "-c", "user.email=dev@example.com",
                "commit", "-q", "-m", "init", cwd=main,
            )
            linked = Path(tmp) / "linked"
            self._git("worktree", "add", "-q", str(linked), cwd=main)
            self.assertTrue((linked / ".git").is_file())

            result = subprocess.run(
                ["sh", "scripts/install-hooks.sh"], cwd=linked, text=True, encoding="utf-8", errors="replace",
                capture_output=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            hooks = subprocess.run(
                ["git", "rev-parse", "--path-format=absolute", "--git-path", "hooks"],
                cwd=linked, text=True, encoding="utf-8", errors="replace", capture_output=True, check=True, timeout=30,
            ).stdout.strip()
            hook = Path(hooks) / "pre-commit"
            source = linked / "scripts" / "pre-commit"
            if hook.is_symlink():
                self.assertEqual(hook.resolve(), source.resolve())
            else:
                # Git Bash on Windows without symlink rights makes `ln -s` copy the file.
                self.assertEqual(os.name, "nt", "the hook should be a symlink on POSIX")
                self.assertEqual(hook.read_bytes(), source.read_bytes())


class ExplorerAutomationTests(unittest.TestCase):
    """The optional Explorer jobs: useful signal, never a blocker, least privilege."""

    EXPLORER = ROOT / "apps" / "explorer"

    def _job(self, name: str) -> str:
        text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        jobs = _children(_block(text, "jobs"), 2)
        self.assertIn(name, jobs)
        return "\n".join(jobs[name])

    def test_explorer_jobs_cannot_block_a_merge(self) -> None:
        for name in ("explorer", "explorer-e2e"):
            with self.subTest(job=name):
                job = self._job(name)
                self.assertIn("continue-on-error: true", job)
                self.assertRegex(job, r"timeout-minutes: \d+")
                self.assertNotIn("secrets.", job)

    def test_e2e_job_is_read_only_and_uses_the_bundled_chromium(self) -> None:
        job = self._job("explorer-e2e")
        permissions = job.split("permissions:", 1)[1].split("steps:", 1)[0]
        self.assertEqual(
            [line.strip() for line in permissions.splitlines() if line.strip()],
            ["contents: read"],
        )
        self.assertIn("npm ci --prefix apps/explorer", job)
        self.assertIn("npx playwright install --with-deps chromium", job)
        self.assertIn("npm run e2e", job)
        config = (self.EXPLORER / "playwright.config.ts").read_text(encoding="utf-8")
        # A `channel` would launch an installed branded browser instead.
        self.assertNotIn("channel", config)
        self.assertNotIn("executablePath", config)
        self.assertIn('testDir: "e2e"', config)

    def test_check_script_runs_eslint_and_e2e_builds_static_sites(self) -> None:
        import json

        package = json.loads((self.EXPLORER / "package.json").read_text(encoding="utf-8"))
        scripts = package["scripts"]
        self.assertEqual(scripts["lint"], "eslint .")
        self.assertIn("npm run lint", scripts["check"])
        self.assertIn("e2e:build", scripts["e2e"])
        self.assertIn("playwright test", scripts["e2e"])
        dev = package["devDependencies"]
        for name in ("eslint", "typescript-eslint", "eslint-plugin-react-hooks",
                     "eslint-plugin-jsx-a11y", "@playwright/test", "@axe-core/playwright"):
            with self.subTest(dependency=name):
                self.assertIn(name, dev)
        # TypeScript stays on the 5.9 line until the toolchain is migrated on purpose.
        self.assertRegex(dev["typescript"], r"^[~^]5\.9\.")
        eslint = (self.EXPLORER / "eslint.config.js").read_text(encoding="utf-8")
        for plugin in ("typescript-eslint", "eslint-plugin-react-hooks", "eslint-plugin-jsx-a11y"):
            with self.subTest(plugin=plugin):
                self.assertIn(f'from "{plugin}"', eslint)

    def test_dependabot_does_not_propose_a_typescript_major(self) -> None:
        text = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        npm = text.split("- package-ecosystem: npm", 1)[1]
        self.assertRegex(
            npm,
            r'- dependency-name: typescript\s+update-types: \["version-update:semver-major"\]',
        )


if __name__ == "__main__":
    unittest.main()

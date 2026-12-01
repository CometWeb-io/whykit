"""`whykit affected`: decision scopes, change mapping and review signals."""
from __future__ import annotations

import contextlib
import io
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _jsonschema import validate  # noqa: E402
from _vaults import fill_decision, fresh_vault  # noqa: E402

from whykit import cli  # noqa: E402
from whykit.affected import declared_scope, glob_match, pattern_problem  # noqa: E402
from whykit.immutability import allowed_lifecycle_change, approval_record_hash  # noqa: E402
from whykit.review import approve_decision  # noqa: E402

SCHEMA = json.loads((ROOT / "schemas" / "affected-report.schema.json").read_text(encoding="utf-8"))
# Records written by `whykit new` carry the real date, so "today" must not
# lag behind the clock or every fresh record looks future-dated.
TODAY = datetime.date.today().isoformat()


def call(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class GlobTests(unittest.TestCase):
    def test_matching(self) -> None:
        cases = [
            ("src/payments/**", "src/payments/ledger.py", True),
            ("src/payments/**", "src/payments/deep/x/y.py", True),
            ("src/payments/**", "src/paymentsx/ledger.py", False),
            ("src/payments/", "src/payments/a.py", True),
            ("src/*.py", "src/a.py", True),
            ("src/*.py", "src/sub/a.py", False),
            ("**/*.sql", "db/migrations/001.sql", True),
            ("**/*.sql", "001.sql", True),
            ("Dockerfile", "Dockerfile", True),
            ("Dockerfile", "app/Dockerfile", False),
            ("src/?.py", "src/a.py", True),
        ]
        for pattern, path, expected in cases:
            with self.subTest(pattern=pattern, path=path):
                self.assertEqual(glob_match(pattern, path), expected)

    def test_invalid_patterns(self) -> None:
        for pattern in ("", " src/**", "/etc/**", "C:/x", "../up/**", "src/../x", "src\\x", 3):
            with self.subTest(pattern=pattern):
                self.assertIsNotNone(pattern_problem(pattern))
        self.assertIsNone(pattern_problem("src/**"))

    def test_declared_scope_accepts_a_string_or_a_list(self) -> None:
        self.assertEqual(declared_scope({"applies_to": "src/**"}), (["src/**"], []))
        valid, invalid = declared_scope({"applies_to": ["src/**", "../x"]})
        self.assertEqual(valid, ["src/**"])
        self.assertEqual(invalid[0]["pattern"], "../x")
        self.assertEqual(declared_scope({}), ([], []))


class UnifiedDiffTests(unittest.TestCase):
    def test_imported_git_rename_decodes_quoted_paths_on_both_sides(self) -> None:
        from whykit.affected import parse_unified_diff
        patch = r'''diff --git "a/src/\303\237 \"old\".py" "b/lib/\303\237 \"new\".py"
similarity index 80%
rename from "src/\303\237 \"old\".py"
rename to "lib/\303\237 \"new\".py"
--- "a/src/\303\237 \"old\".py"
+++ "b/lib/\303\237 \"new\".py"
@@ -1 +1 @@
-old_fee()
+new_fee()
'''
        self.assertEqual(parse_unified_diff(patch), ({
            'src/ß "old".py': ["old_fee()"],
            'lib/ß "new".py': ["new_fee()"],
        }, False))

    def test_metadata_only_path_with_spaces_and_a_literal_b_directory(self) -> None:
        from whykit.affected import parse_unified_diff
        name = "nested b/path with spaces"
        patch = f"diff --git a/{name} b/{name}\nold mode 100644\nnew mode 100755\n"
        self.assertEqual(parse_unified_diff(patch), ({name: []}, False))

    def test_plain_unified_patch_keeps_later_paths_after_the_line_budget(self) -> None:
        from whykit.affected import parse_unified_diff
        patch = (
            "--- a/old file.py\t2026-10-01\n+++ /dev/null\n@@ -1 +0,0 @@\n-1234567\n"
            "--- /dev/null\n+++ b/new file.py\t2026-10-02\n@@ -0,0 +1 @@\n+abc\n"
        )
        with mock.patch("whykit.affected.MAX_DIFF_BYTES", 4):
            self.assertEqual(parse_unified_diff(patch), ({"old file.py": [], "new file.py": []}, True))

    def test_copy_with_edits_does_not_report_changes_to_the_source(self) -> None:
        from whykit.affected import parse_unified_diff
        patch = (
            "diff --git a/source.py b/dest.py\nsimilarity index 90%\ncopy from source.py\ncopy to dest.py\n"
            "--- a/source.py\n+++ b/dest.py\n@@ -1 +1 @@\n-old\n+new\n"
        )
        self.assertEqual(parse_unified_diff(patch), ({"dest.py": ["new"]}, False))


class ScopeIsRoutingMetadataTests(unittest.TestCase):
    BASE = "---\ntitle: X\nstatus: approved\nreview_by: 2027-01-01\napplies_to: [\"src/a/**\"]\n---\n# Body\n"

    def test_approved_decision_may_change_its_scope_only(self) -> None:
        moved = self.BASE.replace('["src/a/**"]', '["src/b/**", "lib/**"]')
        self.assertTrue(allowed_lifecycle_change(self.BASE, moved))
        block = self.BASE.replace('applies_to: ["src/a/**"]\n', "applies_to:\n  - src/b/**\n  - lib/**\n")
        self.assertTrue(allowed_lifecycle_change(self.BASE, block))
        self.assertFalse(allowed_lifecycle_change(self.BASE, moved.replace("# Body", "# Changed body")))

    def test_scope_does_not_change_the_approval_hash(self) -> None:
        without = self.BASE.replace('applies_to: ["src/a/**"]\n', "")
        self.assertEqual(approval_record_hash(self.BASE), approval_record_hash(without))

    def test_indented_lines_under_scalar_keys_are_still_compared(self) -> None:
        sneaky = self.BASE.replace("review_by: 2027-01-01\n", "review_by: 2027-01-01\n  hidden: change\n")
        self.assertFalse(allowed_lifecycle_change(self.BASE, sneaky))


class AffectedCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "shop"
        self.repo.mkdir()
        self.vault = self.repo / "decisions"
        fresh_vault(self.vault)
        root = str(self.vault)
        self.assertEqual(call("new", "--root", root, "evidence", "--source", "Audit checklist", "--type", "document",
                              "--location", "https://example.com/audit.pdf", "--claims", "Rounding must be exact")[0], 0)
        self.assertEqual(call("new", "--root", root, "decision", "Store money as integer cents", "--owner", "Payments",
                              "--status", "draft", "--source", "E-001", "--applies-to", "src/payments/**")[0], 0)
        self.assertEqual(call("new", "--root", root, "decision", "Server-render the storefront", "--owner", "Web",
                              "--status", "draft", "--source", "E-001")[0], 0)
        for did in ("D-001", "D-002"):
            fill_decision(next((self.vault / "06-decisions").glob(f"d-{did[2:]}-*.md")))
            plan = approve_decision(self.vault, did, reviewer="Team")
            approve_decision(self.vault, did, reviewer="Team", write=True, expected_sha256=plan["expected_sha256"])

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def affected(self, *extra: str) -> tuple[int, dict]:
        code, out, err = call("affected", "--root", str(self.vault), "--repo", str(self.repo),
                              "--today", TODAY, "--json", *extra)
        report = json.loads(out)
        if "error" not in report:
            self.assertEqual(validate(report, SCHEMA), [], report)
        return code, report

    def test_new_decision_writes_the_scope(self) -> None:
        text = next((self.vault / "06-decisions").glob("d-001-*.md")).read_text(encoding="utf-8")
        self.assertIn('applies_to: ["src/payments/**"]', text)
        code, out, _ = call("new", "--root", str(self.vault), "decision", "Bad", "--applies-to", "../x", "--json")
        self.assertEqual((code, json.loads(out)["error"]["code"]), (2, "operation_rejected"))

    def test_planned_files_map_to_decisions_and_report_gaps(self) -> None:
        code, report = self.affected("--files", "src/payments/ledger.py", "src/web/home.html")
        self.assertEqual(code, 0)
        self.assertEqual([d["decision_id"] for d in report["decisions"]], ["D-001"])
        self.assertEqual(report["decisions"][0]["matched_files"], ["src/payments/ledger.py"])
        self.assertFalse(report["decisions"][0]["review_signal"])
        self.assertEqual(report["uncovered_files"], ["src/web/home.html"])
        self.assertEqual(report["unscoped_decisions"], ["D-002"])
        self.assertFalse(report["semantics_checked"])
        # A configuration gap is a caveat, not a review signal on every decision.
        self.assertIn("evidence_age_unbounded", report["caveats"])

    def test_retired_source_is_a_review_signal_and_strict_fails(self) -> None:
        self.assertEqual(call("evidence", "--root", str(self.vault), "retire", "E-001", "--why", "Replaced")[0], 0)
        code, report = self.affected("--files", "src/payments/ledger.py")
        self.assertEqual(code, 0)
        self.assertEqual(report["decisions"][0]["problems"], ["retired_evidence"])
        self.assertEqual(report["decisions"][0]["reasons"], ["a cited source was retired"])
        self.assertTrue(report["review_required"])
        code, _ = self.affected("--files", "src/payments/ledger.py", "--strict")
        self.assertEqual(code, 1)

    def test_overdue_review_is_a_review_signal(self) -> None:
        _, report = self.affected("--files", "src/payments/a.py", "--today", "2030-01-01")
        self.assertIn("review_overdue", report["decisions"][0]["problems"])

    def test_superseded_decisions_do_not_apply(self) -> None:
        root = str(self.vault)
        self.assertEqual(call("new", "--root", root, "decision", "Use a money library", "--owner", "Payments",
                              "--status", "draft", "--source", "E-001", "--supersedes", "D-001",
                              "--applies-to", "src/payments/**")[0], 0)
        fill_decision(next((self.vault / "06-decisions").glob("d-003-*.md")))
        plan = approve_decision(self.vault, "D-003", reviewer="Team")
        approve_decision(self.vault, "D-003", reviewer="Team", write=True, expected_sha256=plan["expected_sha256"])
        _, report = self.affected("--files", "src/payments/ledger.py")
        self.assertEqual([d["decision_id"] for d in report["decisions"]], ["D-003"])

    def test_sensitivity_ceiling_withholds_decisions(self) -> None:
        _, report = self.affected("--files", "src/payments/ledger.py", "--max-sensitivity", "public")
        self.assertEqual((report["decisions"], report["withheld_decisions"]), ([], 1))
        self.assertEqual(report["summary"]["applicable_decisions"], 1)

    def test_markdown_output_never_claims_the_change_is_safe(self) -> None:
        code, out, _ = call("affected", "--root", str(self.vault), "--repo", str(self.repo), "--today", TODAY,
                            "--files", "src/payments/ledger.py", "--format", "markdown")
        self.assertEqual(code, 0)
        self.assertIn("| **D-001** Store money as integer cents | `src/payments/ledger.py` |", out)
        self.assertIn("does not judge whether this change is consistent", out)
        self.assertNotIn("safe", out.casefold())

    def test_bad_input_is_reported(self) -> None:
        code, out, _ = call("affected", "--root", str(self.vault), "--repo", str(self.repo), "--json",
                            "--files", "../outside.py")
        self.assertEqual((code, json.loads(out)["error"]["code"]), (2, "invalid_argument"))
        code, out, _ = call("affected", "--root", str(self.vault), "--repo", str(self.repo), "--json",
                            "--files", "a.py", "--base", "HEAD")
        self.assertEqual((code, json.loads(out)["error"]["code"]), (2, "usage"))

    @unittest.skipIf(shutil.which("git") is None, "git is required")
    def test_git_changes_exclude_the_vault_inside_the_repository(self) -> None:
        def git(*args: str) -> None:
            subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                           check=True, capture_output=True)
        (self.repo / "src" / "payments").mkdir(parents=True)
        (self.repo / "src" / "payments" / "ledger.py").write_text("x = 1\n", encoding="utf-8")
        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "init")
        (self.repo / "src" / "payments" / "ledger.py").write_text("x = 2\n", encoding="utf-8")
        (self.repo / "src" / "payments" / "refunds.py").write_text("y = 1\n", encoding="utf-8")
        (self.vault / "Home.md").write_text((self.vault / "Home.md").read_text(encoding="utf-8") + "\n", encoding="utf-8")
        code, report = self.affected()
        self.assertEqual(code, 0)
        self.assertEqual(report["source"], {"kind": "git", "base": "HEAD"})
        self.assertEqual(report["changed_files"], ["src/payments/ledger.py", "src/payments/refunds.py"])
        self.assertEqual(report["decisions"][0]["matched_files"], ["src/payments/ledger.py", "src/payments/refunds.py"])
        code, out, _ = call("affected", "--root", str(self.vault), "--repo", str(self.repo), "--json", "--base", "no-such-ref")
        self.assertEqual((code, json.loads(out)["error"]["code"]), (2, "git_error"))


@unittest.skipIf(shutil.which("git") is None, "git is required")
class AffectedGitPatchTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "shop"
        self.vault = self.repo / "team decisions"
        shutil.copytree(ROOT / "examples" / "payments", self.vault)
        self.git("init", "-q", "-b", "main")
        record = next((self.vault / "06-decisions").glob("d-003-*.md"))
        record.write_text(record.read_text(encoding="utf-8").replace(
            "tags: []", 'tags: []\nwatch_terms: ["legacy_provider", "new_provider", "unchanged_provider"]',
        ), encoding="utf-8")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.repo), "-c", "user.name=Test", "-c", "user.email=t@example.com",
             "-c", "commit.gpgsign=false", *args], check=True, capture_output=True,
        ).stdout.decode("utf-8")

    def write(self, name: str, content: str) -> None:
        target = self.repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def commit(self, msg: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-qm", msg)

    def report(self, *extra: str) -> tuple[int, dict]:
        code, out, _ = call("affected", "--root", str(self.vault), "--repo", str(self.repo),
                            "--strict", "--json", "--today", "2026-11-12", *extra)
        payload = json.loads(out)
        if "error" not in payload:
            self.assertEqual(validate(payload, SCHEMA), [], payload)
        return code, payload

    def assert_patch_parity(self) -> dict:
        code, expected = self.report("--base", "HEAD")
        patch = self.git("diff", "--find-renames", "HEAD", "--")
        patch_file = self.repo.parent / "review.patch"
        patch_file.write_text(patch, encoding="utf-8")
        for value in (str(patch_file), "-"):
            with self.subTest(diff_file=value), mock.patch("sys.stdin", io.StringIO(patch)):
                observed_code, report = self.report("--diff-file", value)
                self.assertEqual(observed_code, code)
                self.assertEqual({**report, "source": expected["source"]}, expected)
        self.assertEqual(code, 1)
        return expected

    def test_pure_rename_retains_scope_without_turning_unchanged_lines_into_edits(self) -> None:
        old, new = "src/payments/ß fee.py", "lib/ß fee module.py"
        self.write(old, "use(unchanged_provider)\n")
        self.commit("begin")
        (self.repo / "lib").mkdir()
        self.git("mv", old, new)
        report = self.assert_patch_parity()
        self.assertEqual(report["changed_files"], sorted([old, new]))
        self.assertEqual([d["decision_id"] for d in report["decisions"]], ["D-001"])
        self.assertEqual(report["decisions"][0]["problems"], ["retired_evidence"])

    def test_edited_rename_attributes_only_changed_lines_to_their_own_side(self) -> None:
        old, new = "src/payments/ß old fee.py", "lib/ß new fee.py"
        common = "use(unchanged_provider)\n" + "".join(f"value_{i} = {i}\n" for i in range(16))
        self.write(old, common + "use(legacy_provider)\n")
        self.commit("begin")
        (self.repo / "lib").mkdir()
        self.git("mv", old, new)
        self.write(new, common + "use(new_provider)\n")
        report = self.assert_patch_parity()
        self.assertEqual(report["changed_files"], sorted([old, new]))
        decisions = {d["decision_id"]: d for d in report["decisions"]}
        self.assertEqual(set(decisions), {"D-001", "D-003"})
        self.assertEqual(decisions["D-003"]["matched_terms"], [
            {"term": "legacy_provider", "files": [old]}, {"term": "new_provider", "files": [new]},
        ])

        self.commit("move and edit")
        replay = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "eval_affected.py"), str(self.repo), "--root", self.vault.name,
             "--commits", "1", "--diff", "--json"], check=True, capture_output=True,
        )
        self.assertEqual(set(json.loads(replay.stdout)["term_hits"]), {"legacy_provider", "new_provider"})

    def test_deleted_file_preserves_terms_even_when_the_content_looks_like_a_patch_header(self) -> None:
        old = 'src/payments/ß old fee.py'
        self.write(old, "-- legacy_provider\n++ unchanged_provider\nuse(new_provider)\n")
        self.commit("begin")
        self.git("rm", old)
        report = self.assert_patch_parity()
        self.assertEqual(report["changed_files"], [old])
        decision = next(d for d in report["decisions"] if d["decision_id"] == "D-003")
        # A line beginning with -- is a comment. A literal ++ line is code.
        self.assertEqual(decision["matched_terms"], [
            {"term": "new_provider", "files": [old]}, {"term": "unchanged_provider", "files": [old]},
        ])
        from whykit.mcp_server import VaultTools
        result, error = VaultTools(self.vault, max_sensitivity="internal").call(
            "affected", {"files": [old], "diff": self.git("diff", "HEAD")},
        )
        self.assertFalse(error, result)
        self.assertEqual(next(d for d in result["decisions"] if d["decision_id"] == "D-003")["matched_terms"][0],
                         {"term": "new_provider", "files": [old]})

    def test_branch_head_local_edits_and_merge_checkout_use_the_same_pr_base(self) -> None:
        shared = [f"value_{i} = {i}\n" for i in range(20)]
        self.write("shared.py", "".join(shared))
        self.commit("common ancestor")
        ancestor = self.git("rev-parse", "HEAD").strip()
        self.git("branch", "feature")
        shared[0] = "use(legacy_provider)\n"
        self.write("shared.py", "".join(shared))
        self.write("src/payments/main.py", "x = 1\n")
        self.commit("base branch moves")
        base_sha = self.git("rev-parse", "HEAD").strip()
        self.git("checkout", "-q", "feature")
        feature = (self.repo / "shared.py").read_text(encoding="utf-8").replace("value_19 = 19", "value_19 = 20")
        self.write("shared.py", feature)
        self.commit("feature changes another line")
        self.write("staged.py", "s = 1\n")
        self.git("add", "staged.py")
        self.write("shared.py", feature + "use(new_provider)\n")
        self.write("untracked.py", "use(unchanged_provider)\n")
        code, report = self.report("--base", "main")
        self.assertEqual(code, 0)
        self.assertEqual(report["source"], {"kind": "git", "base": "main", "merge_base": ancestor})
        self.assertEqual(report["changed_files"], ["shared.py", "staged.py", "untracked.py"])
        self.assertEqual(report["decisions"][0]["matched_terms"], [
            {"term": "new_provider", "files": ["shared.py"]}, {"term": "unchanged_provider", "files": ["untracked.py"]},
        ])
        code, direct = self.report("--compare-to", "main")
        self.assertEqual(code, 1)
        self.assertIn("src/payments/main.py", direct["changed_files"])
        self.assertIn({"term": "legacy_provider", "files": ["shared.py"]}, direct["decisions"][1]["matched_terms"])
        self.commit("finish feature")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "simulated pull request checkout", "feature")
        code, merged = self.report("--base", base_sha)
        self.assertEqual(code, 0)
        self.assertEqual(merged["source"]["merge_base"], base_sha)
        self.assertEqual((merged["changed_files"], merged["decisions"]), (report["changed_files"], report["decisions"]))

    def test_missing_common_ancestor_returns_an_actionable_error(self) -> None:
        self.commit("main")
        self.git("checkout", "--orphan", "other")
        self.write("unrelated.txt", "y\n")
        self.commit("unrelated root")
        code, report = self.report("--base", "main")
        self.assertEqual((code, report["error"]["code"]), (2, "git_error"))
        self.assertIn("--compare-to", report["error"]["hint"])
        code, direct = self.report("--compare-to", "main")
        self.assertEqual((code, direct["changed_files"]), (0, ["unrelated.txt"]))

    def test_legacy_record_ids_keep_their_scope_and_history_without_trusting_non_records(self) -> None:
        from whykit.explorer_index import build_explorer_index
        from whykit.graph import build_graph
        from whykit.scope import check_scopes, suggest_scopes
        from whykit.trace import build_trace

        records = self.vault / "06-decisions"
        old = next(records.glob("d-004-*.md"))
        new = next(records.glob("d-006-*.md"))
        # The predecessor uses the v1 alias, the successor uses its Decision ID section.
        old.write_text(old.read_text(encoding="utf-8").replace("decision_id: D-004\n", "").replace(
            "aliases: []", "aliases: [D-004]").replace("## Decision ID\n\nD-004", ""), encoding="utf-8")
        new.write_text(new.read_text(encoding="utf-8").replace("decision_id: D-006\n", ""), encoding="utf-8")
        # A note outside the canonical record path cannot replace a decision using a body ID.
        self.write(f"{self.vault.name}/notes/memo.md",
                   "---\ntype: decision\nstatus: approved\nsupersedes: D-006\n---\n## Decision ID\n\nD-099\n")
        self.commit("legacy ledger")
        rows = {r["decision_id"]: r for r in build_trace(self.vault)["decisions"]}
        self.assertEqual(rows["D-004"]["superseded_by"], ["D-006"])
        self.assertTrue(rows["D-006"]["live"])
        self.assertNotIn("D-099", rows)
        graph = build_graph(self.vault)
        ids = {n["decision_id"]: n["id"] for n in graph["nodes"] if n.get("decision_id")}
        self.assertIn({"from": ids["D-006"], "to": ids["D-004"], "type": "supersedes"}, graph["edges"])
        export = build_explorer_index(self.vault, private=True)
        self.assertEqual(next(r for r in export["decisions"] if r["id"] == "D-004")["supersededBy"], "D-006")
        for r in (check_scopes(self.vault, self.repo), suggest_scopes(self.vault, self.repo, ["D-006"])):
            self.assertIn("D-006", [item["decision_id"] for item in r["decisions"]])
        _, report = self.report("--files", "src/web/checkout/view.ts")
        self.assertEqual([r["decision_id"] for r in report["decisions"]], ["D-006"])
        self.assertIn("unverified_local_approval", report["decisions"][0]["problems"])

    def test_evidence_locations_with_spaces_match_files_and_directories_at_either_root(self) -> None:
        register = self.vault / "00-context" / "evidence-register.md"
        original = register.read_text(encoding="utf-8")
        url = "https://example.com/harbor/provider-webhooks.html"
        for location, changed in (
            ("docs/provider guide.md", "docs/provider guide.md"),
            ("docs/deep/provider guides/", "docs/deep/provider guides/retry.md"),
            ("internal/provider guide.md", "team decisions/internal/provider guide.md"),
        ):
            with self.subTest(location=location):
                register.write_text(original.replace(url, location), encoding="utf-8")
                code, report = self.report("--files", changed, "docs/deep/provider guides-old/retry.md")
                self.assertEqual(code, 1)
                self.assertEqual([d["decision_id"] for d in report["decisions"]], ["D-003"])
                self.assertEqual(report["decisions"][0]["matched_sources"], [{"evidence_id": "E-003", "files": [changed]}])
                self.assertIn("cited_source_changed", report["decisions"][0]["problems"])
        register.write_text(original, encoding="utf-8")
        self.assertEqual(self.report("--files", "harbor/provider-webhooks.html")[1]["decisions"], [])


class AdrModeTests(unittest.TestCase):
    """Zero-migration: plain ADR files, no vault."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        for path in ("src/payments/ledger.py", "src/web/home.html"):
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text("x\n", encoding="utf-8")
        adr = self.repo / "docs" / "decisions"
        adr.mkdir(parents=True)
        (adr / "0001-integer-cents.md").write_text(
            "---\nstatus: accepted\ndeciders: Payments\n---\n# Use integer cents\n\n"
            "## Context and Problem Statement\n\nRounding in `src/payments/` and `src/billing/rounding.py`.\n\n"
            "## Decision Outcome\n\nInteger cents.\n", encoding="utf-8")
        (adr / "0002-server-render.md").write_text(
            "# 2. Server-render the home page\n\n## Status\n\nSuperseded by 0003\n\n## Context\n\n"
            "src/web/home.html must work without scripts.\n\n## Decision\n\nServer rendering.\n", encoding="utf-8")
        (adr / "0003-cache.md").write_text(
            "# 3. Cache the home page\n\n## Status\n\nAccepted\n\n## Context\n\nThe page src/web/home.html is static; "
            "see https://example.com/cdn/docs/caching.\n\n## Decision\n\nCache at the edge.\n", encoding="utf-8")
        (adr / "0004-declared.md").write_text(
            "---\nstatus: accepted\napplies_to: [\"src/web/**\"]\nsensitivity: confidential\n---\n# 4. Web owns the design system\n\n"
            "## Context\n\nx\n\n## Decision\n\ny\n", encoding="utf-8")
        (adr / "README.md").write_text("# Decisions\n\nIndex of src/web/ decisions.\n", encoding="utf-8")
        (adr / "template.md").write_text("# Title\n\n## Status\n\nAccepted\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_adr(self, *extra: str) -> tuple[int, dict]:
        code, out, _ = call("affected", "--adr", "docs/decisions", "--repo", str(self.repo), "--today", TODAY,
                            "--json", *extra)
        report = json.loads(out)
        if "error" not in report:
            self.assertEqual(validate(report, SCHEMA), [], report)
        return code, report

    def test_live_adrs_map_by_declared_or_inferred_scope(self) -> None:
        code, report = self.run_adr("--files", "src/payments/ledger.py", "src/web/home.html", "README.md")
        self.assertEqual(code, 0)
        self.assertEqual(report["mode"], "adr")
        ids = {d["decision_id"]: d for d in report["decisions"]}
        # The superseded ADR, the index and the template are not decisions in force.
        self.assertEqual(set(ids), {"adr:0001-integer-cents.md", "adr:0003-cache.md", "adr:0004-declared.md"})
        self.assertEqual(ids["adr:0001-integer-cents.md"]["matched_patterns"], ["src/payments/**"])
        self.assertEqual(ids["adr:0001-integer-cents.md"]["scope_source"], "inferred")
        self.assertEqual(ids["adr:0004-declared.md"]["scope_source"], "declared")
        self.assertEqual(report["uncovered_files"], ["README.md"])
        self.assertEqual(report["caveats"], ["adr_mode", "inferred_scope"])
        self.assertEqual(report["adr"], {"files": 4, "live": 3, "status_unknown": 0, "unreadable": 0})

    def test_moved_code_is_a_review_signal_and_urls_are_ignored(self) -> None:
        _, report = self.run_adr("--files", "src/payments/ledger.py", "src/web/home.html")
        ids = {d["decision_id"]: d for d in report["decisions"]}
        cents = ids["adr:0001-integer-cents.md"]
        self.assertEqual((cents["problems"], cents["missing_paths"]), (["missing_referenced_path"], ["src/billing/rounding.py"]))
        self.assertIn("src/billing/rounding.py", cents["reasons"][0])
        self.assertEqual(ids["adr:0003-cache.md"]["problems"], [])

    def test_status_words_after_lifecycle_markers_drive_plain_adr_routing(self) -> None:
        statuses = {
            "0101": "❌ Rejected (see replacement)",
            "0102": "⌛\ufe0f Superseded by another record",
            "0103": "✅ Rejected",
            "0104": "✅ Accepted",
            "0105": "⌛ Pending discussion",
            "0106": "Status under discussion: rejected alternative",
            "0107": "⌛ Drafting alternatives",
            "0108": "✅ Actively discussing",
            "0109": "✅",
            "0110": "❌ Odrzucona",
            "0111": "❌ **Rejected**",
            "0112": "❌Rejected",
            "0113": "⌛\ufe0f __Superseded__",
            "0114": "✅ **Accepted**",
            "0115": "❌ **Drafting alternatives**",
            "0116": "⌛ Rejected? Pending review",
            "0117": "⌛ Superseded?",
            "0118": "⌛ Rejected/Accepted — pending decision",
            "0119": "✅ **Accepted** ?",
            "0120": "❌ Rejected (see Why?)",
            "0121": "❌ **Odrzucona**?",
            "0122": "⌛ __Superseded__ by another record",
            "0123": "❌ _Rejected_ (see replacement)",
            "0124": "❌ __Rejected__ / accepted",
            "0125": "❌ rejected_review",
        }
        for number, status in statuses.items():
            (self.repo / "docs" / "decisions" / f"{number}.md").write_text(
                '---\napplies_to: ["src/demo/**"]\n---\n# Service selection\n\n'
                f"## Status\n\n{status}\n\n## Decision\n\nUse the selected service.\n", encoding="utf-8")
        code, report = self.run_adr("--files", "src/demo/client.py")
        self.assertEqual(code, 0)
        self.assertEqual({d["decision_id"] for d in report["decisions"]},
                         {"adr:0104.md", "adr:0105.md", "adr:0106.md", "adr:0107.md",
                          "adr:0108.md", "adr:0109.md", "adr:0114.md", "adr:0115.md",
                          "adr:0116.md", "adr:0117.md", "adr:0118.md", "adr:0119.md", "adr:0121.md",
                          "adr:0124.md", "adr:0125.md"})
        self.assertEqual(report["adr"]["status_unknown"], 13)

    def test_sensitivity_ceiling_treats_unlabelled_adrs_as_internal(self) -> None:
        _, report = self.run_adr("--files", "src/web/home.html", "--max-sensitivity", "internal")
        self.assertEqual([d["decision_id"] for d in report["decisions"]], ["adr:0003-cache.md"])
        self.assertEqual(report["withheld_decisions"], 1)
        _, report = self.run_adr("--files", "src/web/home.html", "--max-sensitivity", "public")
        self.assertEqual((report["decisions"], report["withheld_decisions"]), ([], 2))

    def test_missing_vault_points_at_the_adr_folder(self) -> None:
        code, out, err = call("affected", "--repo", str(self.repo), "--files", "a.py")
        self.assertEqual(code, 2)
        self.assertIn("whykit affected --adr docs/decisions", err)
        code, out, _ = call("affected", "--adr", "nope", "--repo", str(self.repo), "--json", "--files", "a.py")
        self.assertEqual(json.loads(out)["error"]["code"], "invalid_target")


class McpAffectedToolTests(unittest.TestCase):
    """The MCP `affected` tool follows the server's sensitivity rules."""

    def setUp(self) -> None:
        from whykit.mcp_server import VaultTools

        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        fresh_vault(self.vault)
        root = str(self.vault)
        call("new", "--root", root, "evidence", "--source", "Audit", "--type", "document",
             "--location", "https://example.com/a.pdf", "--claims", "Exact rounding")
        for title, label in (("Public cents rule", "public"), ("Confidential pricing rule", "confidential")):
            self.assertEqual(call("new", "--root", root, "decision", title, "--owner", "Team", "--status", "draft",
                                  "--source", "E-001", "--sensitivity", label, "--applies-to", "src/**")[0], 0)
        for did in ("D-001", "D-002"):
            fill_decision(next((self.vault / "06-decisions").glob(f"d-{did[2:]}-*.md")))
            plan = approve_decision(self.vault, did, reviewer="Team")
            approve_decision(self.vault, did, reviewer="Team", write=True, expected_sha256=plan["expected_sha256"])
        call("evidence", "--root", root, "retire", "E-001", "--why", "Replaced")
        self.tools = lambda level: VaultTools(self.vault, max_sensitivity=level)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_ceiling_hides_decisions_and_register_details(self) -> None:
        payload, is_error = self.tools("public").call("affected", {"files": ["src/a.py"], "today": TODAY})
        self.assertFalse(is_error, payload)
        self.assertEqual([d["decision_id"] for d in payload["decisions"]], ["D-001"])
        # Hidden decisions are absent, not counted.
        self.assertEqual((payload["withheld_decisions"], payload["summary"]["applicable_decisions"]), (0, 1))
        # The register is internal: its state is not reported under a public ceiling.
        self.assertEqual(payload["evidence_details"], "withheld")
        self.assertNotIn("retired_evidence", payload["decisions"][0]["problems"])
        text = json.dumps(payload)
        self.assertNotIn(str(self.vault), text)
        self.assertNotIn("Confidential pricing rule", text)
        self.assertNotIn("root", payload)

    def test_higher_ceiling_shows_both_with_signals(self) -> None:
        payload, _ = self.tools("confidential").call("affected", {"files": ["src/a.py"]})
        self.assertEqual([d["decision_id"] for d in payload["decisions"]], ["D-001", "D-002"])
        self.assertTrue(all("retired_evidence" in d["problems"] for d in payload["decisions"]))
        self.assertNotIn("evidence_details", payload)

    def test_invalid_files_are_refused(self) -> None:
        tools = self.tools("internal")
        for files in ([], ["../x"], ["/etc/passwd"], ["src/*.py"], [7], ["a"] * 201, "src/a.py"):
            with self.subTest(files=files):
                payload, is_error = tools.call("affected", {"files": files})
                self.assertTrue(is_error)
                self.assertEqual(payload["error"]["code"], "invalid_argument")


class FieldFindingsTests(unittest.TestCase):
    """Regression tests for what replaying real ADR repositories showed."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        for path in ("src/app.ts", "packages/a/index.ts"):
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text("x\n", encoding="utf-8")
        self.adr = self.repo / "docs" / "adr"
        self.adr.mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def adr_file(self, name: str, text: str) -> None:
        (self.adr / name).write_text(text, encoding="utf-8")

    def report(self, paths: list[str], diff: dict | None = None) -> dict:
        import datetime as dt
        from whykit.affected import build_affected_adr
        report = build_affected_adr(self.adr, self.repo, paths, {"kind": "files", "base": None},
                                    today=dt.date(2026, 11, 12), diff=diff)
        self.assertEqual(validate(report, SCHEMA), [], report)
        return report

    def test_prose_slashes_are_not_paths_and_unanchored_paths_are_not_moved_code(self) -> None:
        from whykit.affected import _inferred_scope, referenced_paths
        mentioned = referenced_paths("Use dd/mm/yyyy, CI/CD and/or backstage.io/v1alpha1; see components/index.ts "
                                     "and src/gone/old.ts and packages/a.")
        patterns, missing = _inferred_scope(self.repo, mentioned)
        self.assertEqual(patterns, ["packages/a/**"])
        self.assertEqual(missing, ["src/gone/old.ts"])

    def test_broad_scopes_are_marked_and_listed_last(self) -> None:
        self.adr_file("0001-structure.md", "---\nstatus: accepted\napplies_to: [\"packages/**\"]\n---\n# 1. Package structure\n\n## Context\n\nx\n\n## Decision\n\ny\n")
        self.adr_file("0002-app.md", "---\nstatus: accepted\napplies_to: [\"packages/a/**\"]\n---\n# 2. App rule\n\n## Context\n\nx\n\n## Decision\n\ny\n")
        report = self.report(["packages/a/index.ts"])
        broad = {d["decision_id"]: d["broad"] for d in report["decisions"]}
        self.assertEqual(broad, {"adr:0001-structure.md": True, "adr:0002-app.md": False})
        from whykit.affected import render_markdown, render_text
        self.assertIn("(1 broad)", render_text(report))
        markdown = render_markdown(report)
        self.assertLess(markdown.index("App rule"), markdown.index("Package structure"))
        self.assertIn("applies broadly", markdown)

    def test_watch_terms_match_code_lines_only(self) -> None:
        self.adr_file("0003-luxon.md", "---\nstatus: accepted\nwatch_terms: [\"moment\", \"export default\"]\n---\n# 3. Use Luxon\n\n## Context\n\nx\n\n## Decision\n\ny\n")
        noise = {
            "src/app.ts": ["  // at the same moment the holder", "# moment", "const momentum = 1"],
            "yarn.lock": ['    moment: "npm:^2"'],
            "docs/guide.md": ["export default app.createRoot();"],
            "CHANGELOG.md": ["moment"],
        }
        report = self.report(list(noise), noise)
        self.assertEqual(report["decisions"], [])
        real = {"src/app.ts": ['import moment from "moment";'], "packages/a/index.ts": ["export default function A() {}"]}
        report = self.report(list(real), real)
        hits = report["decisions"][0]["matched_terms"]
        self.assertEqual(hits, [{"term": "moment", "files": ["src/app.ts"]},
                                {"term": "export default", "files": ["packages/a/index.ts"]}])
        self.assertFalse(report["decisions"][0]["broad"])

    def test_terms_need_a_diff(self) -> None:
        self.adr_file("0003-luxon.md", "---\nstatus: accepted\nwatch_terms: [\"moment\"]\n---\n# 3. Use Luxon\n\n## Context\n\nx\n\n## Decision\n\ny\n")
        report = self.report(["src/app.ts"])
        self.assertIn("terms_not_checked", report["caveats"])
        self.assertEqual(report["unscoped_decisions"], [])

    def test_superseded_marker_in_the_title_is_not_live(self) -> None:
        self.adr_file("0013-fetch.md", "---\napplies_to: [\"src/**\"]\n---\n# ADR013: [superseded] Use node-fetch\n\n## Context\n\nx\n\n## Decision\n\ny\n")
        self.assertEqual(self.report(["src/app.ts"])["decisions"], [])

    def test_diff_file_and_planned_patch_for_agents(self) -> None:
        self.adr_file("0003-luxon.md", "---\nstatus: accepted\nwatch_terms: [\"moment\"]\n---\n# 3. Use Luxon\n\n## Context\n\nx\n\n## Decision\n\ny\n")
        patch = self.repo / "plan.diff"
        patch.write_text("diff --git a/src/app.ts b/src/app.ts\n--- a/src/app.ts\n+++ b/src/app.ts\n@@ -1 +1,2 @@\n x\n"
                         "+import moment from 'moment';\ndiff --git a/src/new.ts b/src/new.ts\nnew file mode 100644\n"
                         "--- /dev/null\n+++ b/src/new.ts\n@@ -0,0 +1 @@\n+export const y = 1;\n", encoding="utf-8")
        code, out, _ = call("affected", "--adr", "docs/adr", "--repo", str(self.repo), "--diff-file", str(patch), "--json")
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(report["source"]["kind"], "diff")
        self.assertEqual(report["changed_files"], ["src/app.ts", "src/new.ts"])
        self.assertEqual(report["decisions"][0]["matched_terms"], [{"term": "moment", "files": ["src/app.ts"]}])
        code, out, _ = call("affected", "--adr", "docs/adr", "--repo", str(self.repo), "--diff-file", str(patch),
                            "--files", "a.ts", "--json")
        self.assertEqual(json.loads(out)["error"]["code"], "usage")


class WatchTermsVaultTests(AffectedCommandTests):
    """watch_terms in a vault: CLI option, envelope and the MCP diff argument."""

    def test_new_decision_writes_terms_and_they_are_routing_not_reasoning(self) -> None:
        root = str(self.vault)
        self.assertEqual(call("new", "--root", root, "decision", "Use Luxon", "--owner", "Web", "--status", "draft",
                              "--source", "E-001", "--watch-term", "moment", "--watch-term", "date-fns")[0], 0)
        text = next((self.vault / "06-decisions").glob("d-003-*.md")).read_text(encoding="utf-8")
        self.assertIn('watch_terms: ["moment", "date-fns"]', text)
        base = "---\nstatus: approved\nwatch_terms: [\"moment\"]\n---\n# Body\n"
        self.assertTrue(allowed_lifecycle_change(base, base.replace('["moment"]', '["moment", "dayjs"]')))
        self.assertEqual(approval_record_hash(base), approval_record_hash(base.replace('watch_terms: ["moment"]\n', "")))
        code, out, _ = call("new", "--root", root, "decision", "Bad", "--watch-term", "x", "--json")
        self.assertEqual(json.loads(out)["error"]["code"], "operation_rejected")

    def test_mcp_tool_checks_terms_in_a_planned_diff(self) -> None:
        from whykit.mcp_server import VaultTools
        record = next((self.vault / "06-decisions").glob("d-002-*.md"))
        record.write_text(record.read_text(encoding="utf-8").replace("tags: []\n", 'tags: []\nwatch_terms: ["moment"]\n', 1),
                          encoding="utf-8")
        tools = VaultTools(self.vault, max_sensitivity="internal")
        diff = "diff --git a/src/web/a.ts b/src/web/a.ts\n--- a/src/web/a.ts\n+++ b/src/web/a.ts\n@@ -0,0 +1 @@\n+import moment from 'moment'\n"
        payload, is_error = tools.call("affected", {"files": ["src/web/a.ts"], "diff": diff})
        self.assertFalse(is_error, payload)
        self.assertEqual([d["decision_id"] for d in payload["decisions"]], ["D-002"])
        payload, is_error = tools.call("affected", {"files": ["src/web/a.ts"], "diff": "a\x00b"})
        self.assertTrue(is_error)


class ReadmeDemoTests(unittest.TestCase):
    def test_readme_demo_is_real_output(self) -> None:
        import re
        import shlex
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        block = re.search(
            r"```bash\nuv tool install whykit\n(git clone [^\n]+)\n(cd [^\n]+)\n(whykit affected.*?)\n```"
            r"\n\n```text\n(WhyKit affected.*?)\n```",
            readme, re.S,
        )
        self.assertIsNotNone(block, "README affected demo is missing")
        self.assertEqual(shlex.split(block.group(1))[-1], shlex.split(block.group(2))[-1])
        command = block.group(3).replace("\\\n", " ")
        argv = shlex.split(command)[1:]
        root_arg = argv.index("--root") + 1
        self.assertEqual(Path(argv[root_arg]), Path("examples/payments"))
        argv[root_arg] = str(ROOT / argv[root_arg])
        code, out, _ = call(*argv)
        runs = [("checkout", code, out)]
        if published := os.environ.get("WHYKIT_PUBLISHED_CLI"):
            env = {key: value for key, value in os.environ.items() if key not in {"PYTHONPATH", "PYTHONHOME"}}
            env["PYTHONIOENCODING"] = "utf-8"
            result = subprocess.run(
                [published, *argv], cwd=ROOT, env=env, encoding="utf-8", capture_output=True, timeout=60,
            )
            runs.append(("published", result.returncode, result.stdout))
        for client, code, out in runs:
            with self.subTest(client=client):
                self.assertEqual(code, 0, out)
                self.assertIn(block.group(4), out)

    def test_payments_example_is_public_and_scoped(self) -> None:
        example = ROOT / "examples" / "payments"
        for note in example.rglob("*.md"):
            text = note.read_text(encoding="utf-8")
            if text.startswith("---"):
                with self.subTest(note=note.relative_to(example).as_posix()):
                    self.assertRegex(text, r"(?m)^sensitivity: public$")


if __name__ == "__main__":
    unittest.main()

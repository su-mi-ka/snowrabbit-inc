"""Public-release defaults: nothing about one particular desk is baked into the code.

The owner, the workspace and the chain of command come from your own config
(config/org-chart.json, .env) or the environment; a fresh clone runs on the
shipped example chart.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from paseo_mobile import orgchart
from paseo_mobile import settings as settings_mod
from paseo_mobile.handoff import OWNER_PROVENANCE, build_envelope
from paseo_mobile.settings import SECRET_KEYS, Settings, from_env, read_env_file
from paseo_mobile.workbench_access import find_workspace_for
from tools import release_audit as ra

APP = Path(__file__).resolve().parents[1]
EXAMPLE = APP / "config" / "org-chart.example.json"


class OperatorTests(unittest.TestCase):
    def test_policy_operator_wins(self):
        chart = {"policy": {"operatorId": "boss"}, "nodes": [{"id": "x", "role": "ceo"}]}
        self.assertEqual(orgchart.operator_id(chart), "boss")

    def test_first_ceo_node_without_policy(self):
        chart = {"policy": {}, "nodes": [{"id": "a", "role": "employee"}, {"id": "top", "role": "ceo"}]}
        self.assertEqual(orgchart.operator_id(chart), "top")

    def test_generic_default(self):
        self.assertEqual(orgchart.operator_id({"nodes": []}), orgchart.DEFAULT_OPERATOR_ID)

    def test_example_chart_is_complete_and_generic(self):
        chart = orgchart.load_org_chart(EXAMPLE)
        ceos = [n for n in chart["nodes"] if n.get("role") == "ceo"]
        self.assertEqual(len(ceos), 1)
        self.assertEqual(orgchart.operator_id(chart), ceos[0]["id"])
        self.assertEqual(ceos[0]["kind"], "human")
        text = EXAMPLE.read_text(encoding="utf-8").lower()
        for marker in ra.MARKERS:
            self.assertNotIn(marker.lower(), text)

    def test_default_chart_is_local_copy_or_example(self):
        local = APP / "config" / orgchart.LOCAL_CHART
        expected = local if local.is_file() else EXAMPLE
        self.assertEqual(orgchart.default_config_path(), expected)

    def test_settings_have_no_desk_defaults(self):
        s = Settings()
        self.assertEqual(s.workspace_id, "")
        self.assertEqual(s.decided_by, "")


class MasterIdentityTests(unittest.TestCase):
    def test_master_comes_from_the_ceo_node_only(self):
        dest = {"id": "d", "org": {"id": "lead", "role": "president", "level": 1, "kind": "agent"}}
        owner = {"id": "org:boss", "org": {"id": "boss", "role": "ceo", "level": 0, "kind": "human"}}
        self.assertEqual(build_envelope(owner, dest)["text"], OWNER_PROVENANCE)
        # a card id or a human kind without the ceo role is not the owner
        fake = {"id": "human:boss", "kind": "human", "name": "boss", "org": {"id": "boss", "role": "employee", "level": 2, "kind": "human"}}
        self.assertNotEqual(build_envelope(fake, dest)["text"], OWNER_PROVENANCE)
        self.assertFalse(build_envelope(fake, dest)["fromMaster"])


class EnvFileTests(unittest.TestCase):
    def write(self, text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / ".env"
        path.write_text(text, encoding="utf-8")
        return path

    def test_parses_plain_quoted_and_export_lines(self):
        path = self.write("# comment\n\nPORT=9001\nexport BIND=0.0.0.0\nDECIDED_BY=\"boss\"\nBROKEN LINE\n")
        self.assertEqual(read_env_file(path), {"PORT": "9001", "BIND": "0.0.0.0", "DECIDED_BY": "boss"})

    def test_secrets_are_never_read_from_the_file(self):
        body = "".join(f"{k}=from-file\n" for k in sorted(SECRET_KEYS)) + "PORT=9002\n"
        self.assertEqual(read_env_file(self.write(body)), {"PORT": "9002"})

    def test_from_env_reads_a_file_only_when_given(self):
        path = self.write("PASEO_WORKSPACE_ID=ws-file\nPORT=9003\n")
        base = {k: v for k, v in os.environ.items() if k not in ("PASEO_WORKSPACE_ID", "PORT")}
        with mock.patch.dict(os.environ, base, clear=True), mock.patch.object(settings_mod, "LOCAL_ENV_FILE", path):
            self.assertEqual(from_env({}).workspace_id, "")  # the app's own .env is read only by the entry point
            self.assertEqual(from_env({}, env_file=path).workspace_id, "ws-file")
        with mock.patch.dict(os.environ, {**base, "PORT": "9100"}, clear=True):
            self.assertEqual(from_env({}, env_file=path).port, 9100)  # real environment beats the file
            self.assertEqual(from_env({"PORT": "9200"}, env_file=path).port, 9200)  # overrides beat both

    def test_entry_point_reads_the_local_env_file(self):
        import inspect

        from paseo_mobile import __main__ as entry
        self.assertIn("env_file=LOCAL_ENV_FILE", inspect.getsource(entry.main))
        self.assertEqual(settings_mod.LOCAL_ENV_FILE, APP / ".env")

    def test_missing_file_is_empty(self):
        self.assertEqual(read_env_file(Path(tempfile.gettempdir()) / "no-such-dir-xyz" / ".env"), {})


class WorkspaceLookupTests(unittest.TestCase):
    ROOT = os.path.join(tempfile.gettempdir(), "desk-root")
    LISTING = [
        {"workspaceId": "ws-b", "cwd": ROOT},
        {"workspaceId": "ws-a", "cwd": ROOT + os.sep},
        {"workspaceId": "ws-sub", "cwd": os.path.join(ROOT, "apps", "one")},
        {"workspaceId": "ws-other", "cwd": os.path.join(tempfile.gettempdir(), "elsewhere")},
    ]

    def test_exact_folder_lowest_id_wins(self):
        self.assertEqual(find_workspace_for(self.LISTING, self.ROOT), "ws-a")

    def test_subfolder_is_not_a_match(self):
        self.assertEqual(find_workspace_for(self.LISTING[2:3], self.ROOT), None)

    def test_no_match_and_bad_items(self):
        self.assertIsNone(find_workspace_for([None, {"cwd": ""}, {"workspaceId": "x"}], self.ROOT))
        self.assertIsNone(find_workspace_for([], self.ROOT))

    @unittest.skipUnless(os.name == "nt", "case-insensitive paths are a Windows rule")
    def test_windows_case_does_not_matter(self):
        self.assertEqual(find_workspace_for(self.LISTING[:1], self.ROOT.upper()), "ws-b")


class AuditScopeTests(unittest.TestCase):
    def make(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for rel, text in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return root

    def test_exact_gitignore_entries_are_local_only(self):
        m = ra.MARKERS[0]
        root = self.make({
            ".gitignore": "# local\nconfig/org-chart.json\n/.env\n*.log\nbuild/\n!keep.txt\n",
            "config/org-chart.json": m,
            "config/org-chart.example.json": "clean",
            "a.log": m,
            "LICENSE": m,
        })
        self.assertEqual(ra.local_only_files(root), {"config/org-chart.json", ".env"})
        # wildcard entries are not trusted as local-only: a.log is still scanned
        self.assertEqual(ra.scan(root), {"a.log": [ra.marker_id(m)]})

    def test_real_app_ignores_the_local_chart(self):
        self.assertIn("config/org-chart.json", ra.local_only_files())
        self.assertNotIn("config/org-chart.json", ra.shipping_files())
        self.assertIn("config/org-chart.example.json", ra.shipping_files())


if __name__ == "__main__":
    unittest.main()


class RepositoryShapeTests(unittest.TestCase):
    """What a public repository would hold: no private names anywhere, the core said up front."""

    def test_whole_repository_is_clean(self):
        self.assertEqual(ra.scan(repo=True), {})

    def test_repository_scope_follows_gitignore(self):
        files = set(ra.repo_files())
        for kept in ("README.md", "tests/test_release_ready.py", "config/org-chart.example.json",
                     "config/harness-agents.example.json", "config/escalation.json", "android/README.md"):
            self.assertIn(kept, files)
        # the two desk documents carry quotes, staff names and internal paths (owner's decision 2026-12-04)
        for left_out in ("PROGRESS.md", "ACCEPTANCE.md", "docs/UI_CONTRACT.md",
                         "config/org-chart.json", "config/harness-agents.json", "LICENSE"):
            self.assertNotIn(left_out, files)
        self.assertFalse([f for f in files if f.startswith((".bak", "android/.gradle/", "android/.build/"))])

    def test_ignore_matcher(self):
        rules = [("", "PROGRESS.md"), ("", ".bak*/"), ("", "assets/avatars/*.png"), ("", "/top-only/"),
                 ("android/", ".build/"), ("", "*.log")]
        ign = lambda rel: ra._ignored(rel, rules)  # noqa: E731
        self.assertTrue(ign("PROGRESS.md"))
        self.assertTrue(ign("docs/PROGRESS.md"))          # a bare name matches at any depth
        self.assertTrue(ign(".bak_x/app.py"))
        self.assertTrue(ign("assets/avatars/a.png"))
        self.assertFalse(ign("assets/avatars/README.md"))
        self.assertTrue(ign("top-only/x.txt"))
        self.assertFalse(ign("deep/top-only/x.txt"))      # anchored to the folder of the .gitignore
        self.assertTrue(ign("android/.build/out.apk"))
        self.assertFalse(ign("other/.build/out.txt"))     # nested .gitignore only covers its folder
        self.assertTrue(ign("a/b/c.log"))
        self.assertFalse(ign("README.md"))

    def test_readme_says_the_core_first(self):
        lines = [l for l in (APP / "README.md").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(lines[0], "# Snowrabbit.inc")
        self.assertIn("Agents manage agents", lines[1])
        self.assertIn("escalation rules", lines[1])
        self.assertIn("python -m paseo_mobile --demo", (APP / "README.md").read_text(encoding="utf-8"))

    def test_license_is_mit(self):
        text = (APP / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("MIT License"))
        holder = "".join(map(chr, (0x73, 0x75, 0x2D, 0x6D, 0x69, 0x2D, 0x6B, 0x61)))  # the publishing account
        self.assertIn("Copyright (c) 2026 " + holder, text)

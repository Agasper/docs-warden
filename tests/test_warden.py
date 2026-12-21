"""Scenario tests: each one builds a small git repository and runs warden.py on it.

    python3 -m unittest discover -s tests
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
WARDEN = os.path.join(HERE, "..", "warden.py")


class Link:
    """A symbolic link to write into a fixture."""

    def __init__(self, target):
        self.target = target


BASE = {
    "docs/README.md": "# Docs\n\n- [Spec](spec/README.md)\n",
    "docs/spec/README.md": "# Spec\n\n- [Map](map.md)\n",
    "docs/spec/map.md": "# Map\n\n## Regions\n\nText.\n",
    "src/World.cs": "class World\n{\n    void Rebuild() {}\n}\n",
}


class Repo:
    def __init__(self, test, files=None, settings=None, commit=True):
        self.path = tempfile.mkdtemp(prefix="warden-test-")
        test.addCleanup(shutil.rmtree, self.path, True)
        self.env = dict(os.environ)
        for key in list(self.env):
            if key.startswith("GIT_") or key.startswith("DOCS_WARDEN"):
                del self.env[key]
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        content = dict(BASE)
        content.update(files or {})
        if settings is not None:
            content["docs-warden.json"] = json.dumps(settings)
        self.write(content)
        if commit:
            self.commit("init")

    def write(self, files):
        for rel, content in files.items():
            full = os.path.join(self.path, rel)
            if content is None:
                if os.path.lexists(full):
                    os.remove(full)
                continue
            os.makedirs(os.path.dirname(full), exist_ok=True)
            if isinstance(content, Link):
                os.symlink(content.target, full)
            else:
                with open(full, "w", encoding="utf-8") as fh:
                    fh.write(content)

    def git(self, *args, check=True):
        return subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.com",
             "-c", "commit.gpgsign=false", *args],
            cwd=self.path, env=self.env, check=check, capture_output=True, text=True)

    def commit(self, message, verify=False):
        self.git("add", "-A")
        args = ["commit", "-q", "-m", message] + ([] if verify else ["--no-verify"])
        return self.git(*args, check=False)

    def warden(self, *args, env=None):
        run_env = dict(self.env)
        run_env.update(env or {})
        proc = subprocess.run([sys.executable, WARDEN, "--root", self.path, *args],
                              env=run_env, capture_output=True, text=True)
        return proc.returncode, proc.stdout + proc.stderr


class WardenTest(unittest.TestCase):
    def assertPasses(self, repo, *args):
        code, out = repo.warden(*args)
        self.assertEqual(code, 0, out)
        return out

    def assertFails(self, repo, *expected, args=()):
        code, out = repo.warden(*args)
        self.assertEqual(code, 1, out)
        for text in expected:
            self.assertIn(text, out)
        return out


class LinkTests(WardenTest):
    def test_clean_repository_passes(self):
        self.assertPasses(Repo(self))

    def test_broken_link(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\nSee [old](gone.md).\n"})
        self.assertFails(repo, "docs/spec/map.md:3  [links] broken link: gone.md")

    def test_anchors_follow_github_for_any_script_and_duplicates(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\n## 2.6 Деревья вкладок\n\n## Пример\n\n## Пример\n\n"
            "[a](#26-деревья-вкладок) [b](#пример-1) [c](#пример)\n")})
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": "# Map\n\n## 2.6 Деревья вкладок\n\n[a](#26-ветки-раздела)\n"})
        self.assertFails(repo, "no heading #26-ветки-раздела", "did you mean #26-деревья-вкладок?")

    def test_heading_with_code_and_emphasis(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\n## The `snake_case` **rule**\n\n[a](#the-snake_case-rule)\n")})
        self.assertPasses(repo)

    def test_links_inside_code_are_not_links(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\n```\n[x](gone.md)\n```\n\nInline `[x](gone.md)` too.\n\n[^1]: a footnote\n")})
        self.assertPasses(repo)

    def test_reports_do_not_check_code_links_but_check_document_links(self):
        repo = Repo(self, {
            "docs/README.md": "# Docs\n\n- [Spec](spec/README.md)\n- [Reports](reports/README.md)\n",
            "docs/reports/README.md": "# Reports\n\n- [Run](2026-01-01-run.md)\n",
            "docs/reports/2026-01-01-run.md": "# Run\n\n[code](../../src/Gone.cs)\n",
        })
        out = self.assertPasses(repo)
        self.assertIn("not checked, code links in reports and research (1)", out)
        repo.write({"docs/reports/2026-01-01-run.md": "# Run\n\n[doc](../spec/gone.md)\n"})
        self.assertFails(repo, "[links] broken link: ../spec/gone.md")

    def test_links_through_a_symbolic_link(self):
        repo = Repo(self, {
            "shared/pic.png": "png",
            "docs/assets/shared": Link("../../shared"),
            "docs/spec/map.md": "# Map\n\n![p](../assets/shared/pic.png)\n",
        })
        self.assertPasses(repo)


class CodeReferenceTests(WardenTest):
    def test_code_to_documents(self):
        repo = Repo(self, {"src/A.cs": "// rules: docs/spec/map.md#regions\n"})
        self.assertPasses(repo)
        repo.write({"src/A.cs": "// docs/spec/map.md#nowhere and docs/spec/gone.md\n"})
        self.assertFails(repo, "src/A.cs:1  [code-to-docs] no heading #nowhere",
                         "reference to a missing document: docs/spec/gone.md")

    def test_section_numbers(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n## 1. Regions\n",
                           "src/A.cs": "// docs/spec/map.md §1\n"})
        self.assertFails(repo, "section number reference")
        repo.write({"docs-warden.json": json.dumps({"sectionRefs": True})})
        self.assertPasses(repo)
        repo.write({"src/A.cs": "// docs/spec/map.md §2\n"})
        self.assertFails(repo, "no section 2 in docs/spec/map.md")

    def test_documents_to_code(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\n`src/World.cs`, `World.cs`, `src/World.cs:3 → Rebuild`, `news/<id>/`\n")})
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": "# Map\n\n`src/Gone.cs`\n\n`src/World.cs:3`\n\n`src/World.cs:40 → Rebuild`\n"})
        self.assertFails(repo, "path does not exist: src/Gone.cs",
                         "line reference without a symbol",
                         "Rebuild now stands at line 3")

    def test_bare_names_when_enabled(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n`World.cs:3 → Rebuild`\n"},
                    settings={"resolveBareNames": True})
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": "# Map\n\n`World.cs:1 → Rebuild`\n\n`World.cs:3 → Gone`\n"})
        self.assertFails(repo, "Gone is not in src/World.cs any more")


class ValueTests(WardenTest):
    CONFIG = json.dumps({"price": 1600, "items": [
        {"key": "a"}, {"key": "b", "off": True}, {"key": "c"}]})

    def test_list_from_json_with_filter(self):
        marker = "<!-- lint:list json=config.json:items[*].key where=off!=true -->"
        repo = Repo(self, {"config.json": self.CONFIG,
                           "docs/spec/map.md": f"# Map\n\n{marker}\n`a`, `c`\n"})
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": f"# Map\n\n{marker}\n`a`, `c`, `c`, `z`\n"})
        self.assertFails(repo, "list differs from its source", "not in the source: z", "listed twice: c")
        repo.write({"config.json": json.dumps({"items": [{"key": "a"}, {"key": "c"}, {"key": "d"}]}),
                    "docs/spec/map.md": f"# Map\n\n{marker}\n`a`, `c`\n"})
        self.assertFails(repo, "missing in the document: d")

    def test_list_from_regex_with_region(self):
        source = "enum Kind { Alpha, Beta }\nenum Other { Gamma }\n"
        marker = r"<!-- lint:list src=src/Kind.cs in=enum Kind \{(.*?)\} re=(\w+) -->"
        repo = Repo(self, {"src/Kind.cs": source,
                           "docs/spec/map.md": f"# Map\n\n{marker}\n- `Alpha`\n- `Beta`\n"})
        self.assertPasses(repo)

    def test_single_value(self):
        line = "Price: <!-- lint:value json=config.json:price -->**1 600**<!-- /lint:value --> credits."
        repo = Repo(self, {"config.json": self.CONFIG, "docs/spec/map.md": f"# Map\n\n{line}\n"})
        self.assertPasses(repo)
        repo.write({"config.json": json.dumps({"price": 1700})})
        self.assertFails(repo, "value **1 600** differs from its source: 1700")

    def test_plugin_source_and_generated_block(self):
        plugin = (
            "SOURCES = {'names': lambda ctx: ctx.read_json('config.json')['names']}\n"
            "GENERATORS = {'table': lambda ctx: '\\n'.join("
            "'| ' + n + ' |' for n in ctx.read_json('config.json')['names'])}\n"
        )
        doc = ("# Map\n\n<!-- lint:list source=names -->\n`x`, `y`\n\n"
               "<!-- generated:table -->\n| x |\n| y |\n<!-- /generated:table -->\n")
        repo = Repo(self, {"config.json": json.dumps({"names": ["x", "y"]}),
                           "tools/docs-warden/plugins/project.py": plugin,
                           "docs/spec/map.md": doc})
        self.assertPasses(repo)
        repo.write({"config.json": json.dumps({"names": ["x", "y", "z"]}),
                    "docs/spec/map.md": doc.replace("`x`, `y`", "`x`, `y`, `z`")})
        self.assertFails(repo, "generated block table is out of date")
        code, out = repo.warden("generate")
        self.assertEqual(code, 0, out)
        self.assertPasses(repo)


class GenreTests(WardenTest):
    def test_spec_headings_plan_links_and_report_names(self):
        repo = Repo(self, {
            "docs/README.md": ("# Docs\n\n- [Spec](spec/README.md)\n- [Plans](plans/README.md)\n"
                               "- [Reports](reports/README.md)\n"),
            "docs/plans/README.md": "# Plans\n\n- [Market](market.md)\n",
            "docs/plans/market.md": "# Market rework\n",
            "docs/reports/README.md": "# Reports\n\n- [Run](run.md)\n",
            "docs/reports/run.md": "# Run\n",
            "docs/spec/map.md": ("# Map\n\n## M4.2 Market\n\nSee [plan](../plans/market.md).\n\n"
                                 "## Related plans\n\n- [Market rework](../plans/market.md)\n"),
        })
        out = self.assertFails(repo, "spec heading names an event: M4.2 Market",
                               "docs/spec/map.md:5  [genre] spec links to a plan",
                               "report name does not start with a date: run.md")
        self.assertNotIn("docs/spec/map.md:9", out)

    def test_nothing_links_into_the_attic(self):
        repo = Repo(self, {"docs/attic/old.md": "# Old\n\n[broken](nowhere.md)\n",
                           "docs/spec/map.md": "# Map\n\n[old](../attic/old.md)\n"})
        out = self.assertFails(repo, "[genre] link into the attic")
        self.assertNotIn("nowhere.md", out)


class ReachabilityTests(WardenTest):
    def test_every_document_reachable_from_the_index(self):
        repo = Repo(self, {"docs/spec/orphan.md": "# Orphan\n"})
        self.assertFails(repo, "docs/spec/orphan.md:1  [reachability] not reachable from the index",
                         "list it in docs/spec/README.md")
        repo.write({"docs/spec/README.md": "# Spec\n\n- [Map](map.md)\n- [Orphan](orphan.md)\n"})
        self.assertPasses(repo)


class AssetTests(WardenTest):
    def test_unused_assets(self):
        repo = Repo(self, {
            "docs/assets/a.png": "png",
            "docs/assets/b.png": "png",
            "docs/spec/map.md": "# Map\n\n![a](../assets/a.png)\n",
        })
        self.assertFails(repo, "docs/assets/b.png:1  [assets] asset is not used")
        repo.write({"docs/assets/b.png": None})
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": "# Map\n"})
        self.assertFails(repo, "docs/assets/a.png:1  [assets] asset is not used")

    def test_owners_mentions_symlinks_and_albums(self):
        repo = Repo(self, {
            "docs/assets/build.py": "print('builds icons')\n",
            "docs/assets/icons/x.svg": "svg",
            "docs/assets/album.html": "<img src=\"pic.png\">\n",
            "docs/assets/pic.png": "png",
            "docs/assets/stale.html": "<img src=\"other.png\">\n",
            "docs/assets/other.png": "png",
            "docs/assets/linked.png": "png",
            "tools/linked.png": Link("../docs/assets/linked.png"),
            "tools/importer.cs": "var path = \"../docs/assets/build.py\";\n",
            "docs/spec/map.md": "# Map\n\n[album](../assets/album.html)\n",
        }, settings={"assetOwners": {"docs/assets/icons/": "docs/assets/build.py"}})
        out = self.assertFails(repo, "docs/assets/stale.html:1  [assets]", "docs/assets/other.png:1  [assets]")
        for used in ("icons/x.svg", "assets/pic.png", "assets/linked.png", "assets/build.py", "assets/album.html"):
            self.assertNotIn(f"docs/{used}:1", out.replace("docs/assets/", "docs/assets/"))
        repo.write({"docs/assets/build.py": None, "tools/importer.cs": "// nothing\n"})
        self.assertFails(repo, "owner docs/assets/build.py of docs/assets/icons does not exist")

    def test_assets_command_lists_and_deletes(self):
        repo = Repo(self, {"docs/assets/b.png": "png"})
        code, out = repo.warden("assets", "--delete")
        self.assertEqual(code, 0, out)
        self.assertIn("docs/assets/b.png", out)
        self.assertFalse(os.path.exists(os.path.join(repo.path, "docs/assets/b.png")))


class LocalResultTests(WardenTest):
    def test_local_results_only_from_reports_and_research(self):
        files = {
            ".gitignore": "artifacts/\n",
            "docs/README.md": "# Docs\n\n- [Spec](spec/README.md)\n- [Reports](reports/README.md)\n",
            "docs/reports/README.md": "# Reports\n\n- [Run](2026-01-01-run.md)\n",
            "docs/reports/2026-01-01-run.md": "# Run\n\n[table](../../artifacts/run.csv)\n",
        }
        repo = Repo(self, files)
        out = self.assertPasses(repo)
        self.assertIn("local results, not in git (1)", out)
        repo.write({"docs/spec/map.md": "# Map\n\n[table](../../artifacts/run.csv)\n"})
        self.assertFails(repo, "[local-results] link to a local file that git does not keep")


class StagedTests(WardenTest):
    def test_staged_version_is_checked(self):
        marker = "<!-- lint:list json=config.json:names[*] -->"
        repo = Repo(self, {"config.json": json.dumps({"names": ["a"]}),
                           "docs/spec/map.md": f"# Map\n\n{marker}\n`a`\n"})
        repo.write({"config.json": json.dumps({"names": ["a", "b"]})})
        repo.git("add", "config.json")
        repo.write({"docs/spec/map.md": f"# Map\n\n{marker}\n`a`, `b`\n"})  # fixed but not staged
        self.assertPasses(repo)
        self.assertFails(repo, "missing in the document: b", args=("--staged",))

    def test_unstaged_mess_does_not_block_a_commit(self):
        repo = Repo(self)
        repo.write({"docs/spec/map.md": "# Map\n\n[broken](gone.md)\n", "src/New.cs": "class New {}\n"})
        repo.git("add", "src/New.cs")
        self.assertPasses(repo, "--staged")


class BaselineTests(WardenTest):
    def test_adopting_recording_and_shrinking(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[old](gone.md)\n"})
        code, out = repo.warden("--accept-baseline")
        self.assertEqual(code, 1, out)
        self.assertIn("New violations, not recorded", out)
        code, out = repo.warden("--accept-baseline", "--adopting")
        self.assertEqual(code, 0, out)
        self.assertPasses(repo)
        # one old violation fixed and a new one added: the new one is caught
        repo.write({"docs/spec/map.md": "# Map\n\n[new](other.md)\n"})
        self.assertFails(repo, "broken link: other.md", "baseline entry no longer matches")
        # the old one fixed for real: the improvement must be recorded
        repo.write({"docs/spec/map.md": "# Map\n"})
        self.assertFails(repo, "baseline entry no longer matches")
        code, out = repo.warden("--accept-baseline")
        self.assertEqual(code, 0, out)
        self.assertPasses(repo)

    def test_staged_baseline_may_only_shrink(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[old](gone.md)\n"})
        repo.warden("--accept-baseline", "--adopting")
        repo.git("add", "-A")
        self.assertFails(repo, "baseline grew", args=("--staged",))
        code, out = repo.warden("--staged", env={"DOCS_WARDEN_ADOPTING": "1"})
        self.assertEqual(code, 0, out)
        repo.commit("adopt")
        self.assertPasses(repo, "--staged")

    def test_renamed_document_moves_its_violation(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[old](gone.md)\n"})
        repo.warden("--accept-baseline", "--adopting")
        repo.git("mv", "docs/spec/map.md", "docs/spec/world.md")
        repo.write({"docs/spec/README.md": "# Spec\n\n- [World](world.md)\n"})
        self.assertFails(repo, "docs/spec/world.md:3  [links] broken link: gone.md",
                         "baseline entry no longer matches: [links] docs/spec/map.md")


class HookTests(WardenTest):
    def test_install_hooks_blocks_a_bad_commit_and_keeps_the_old_hook(self):
        repo = Repo(self)
        os.makedirs(os.path.join(repo.path, "tools/docs-warden"))
        shutil.copy(WARDEN, os.path.join(repo.path, "tools/docs-warden/warden.py"))
        hooks = os.path.join(repo.path, ".git", "hooks")
        os.makedirs(hooks, exist_ok=True)
        old = os.path.join(hooks, "pre-commit")
        with open(old, "w") as fh:
            fh.write("#!/bin/sh\ntouch \"$(git rev-parse --show-toplevel)/old-hook-ran\"\n")
        os.chmod(old, 0o755)
        proc = subprocess.run([sys.executable, os.path.join(repo.path, "tools/docs-warden/warden.py"),
                               "--root", repo.path, "install-hooks"],
                              env=repo.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(os.path.exists(old + ".local"))
        repo.write({"docs/spec/map.md": "# Map\n\n[broken](gone.md)\n", ".gitignore": "old-hook-ran\n"})
        result = repo.commit("bad", verify=True)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("broken link: gone.md", result.stdout + result.stderr)
        self.assertTrue(os.path.exists(os.path.join(repo.path, "old-hook-ran")))
        repo.write({"docs/spec/map.md": "# Map\n"})
        result = repo.commit("good", verify=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class ModeTests(WardenTest):
    def test_report_lists_everything_and_never_fails(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[old](gone.md)\n"},
                    settings={"enabled": ["reachability"]})
        self.assertPasses(repo)
        out = self.assertPasses(repo, "--report")
        self.assertIn("== links: 1", out)

    def test_this_repository_follows_its_own_rules(self):
        proc = subprocess.run([sys.executable, WARDEN, "--root", os.path.join(HERE, "..")],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()

"""Scenario tests: each one builds a small git repository and runs warden.py on it.

    python3 -m unittest discover -s tests
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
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
            if os.path.lexists(full):
                os.remove(full)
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

    def commit(self, message, verify=False, expect_ok=True, paths=()):
        if not paths:
            self.git("add", "-A")
        args = ["commit", "-q", "-m", message] + ([] if verify else ["--no-verify"]) + list(paths)
        result = self.git(*args, check=False)
        if expect_ok and result.returncode != 0:
            raise AssertionError(f"commit failed: {result.stdout}{result.stderr}")
        return result

    def warden(self, *args, env=None, script=WARDEN):
        run_env = dict(self.env)
        run_env.update(env or {})
        proc = subprocess.run([sys.executable, script, "--root", self.path, *args],
                              env=run_env, capture_output=True, text=True)
        return proc.returncode, proc.stdout + proc.stderr

    def install_copy(self, folder="tools/docs-warden"):
        os.makedirs(os.path.join(self.path, folder), exist_ok=True)
        target = os.path.join(self.path, folder, "warden.py")
        shutil.copy(WARDEN, target)
        return target

    def exists(self, rel):
        return os.path.lexists(os.path.join(self.path, rel))

    def read(self, rel):
        with open(os.path.join(self.path, rel), encoding="utf-8", newline="") as fh:
            return fh.read()

    def rename_args(self, mapping, *options):
        self.write({".git/map.json": json.dumps(mapping)})
        return ("rename-map", os.path.join(self.path, ".git/map.json"), *options)


class WardenTest(unittest.TestCase):
    def assertPasses(self, repo, *args, **kwargs):
        code, out = repo.warden(*args, **kwargs)
        self.assertEqual(code, 0, out)
        return out

    def assertFails(self, repo, *expected, args=(), code=1):
        got, out = repo.warden(*args)
        self.assertEqual(got, code, out)
        for text in expected:
            self.assertIn(text, out)
        return out


class LinkTests(WardenTest):
    def test_clean_repository_passes(self):
        self.assertPasses(Repo(self))

    def test_broken_link(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\nSee [old](gone.md).\n"})
        self.assertFails(repo, "docs/spec/map.md:3  [links] broken link: gone.md")

    def test_anchors_follow_github(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\n## 2.6 Деревья вкладок\n\n## A\n\n## A-1\n\n## A\n\n## Меч &amp; Щит\n\n"
            "## [`World`](map.md)\n\n## The `snake_case` **rule** and \\_private\n\n"
            "[a](#26-деревья-вкладок) [b](#a) [c](#a-1) [d](#a-2) [e](#меч--щит) [f](#world)"
            " [g](#the-snake_case-rule-and-_private)\n")})
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": "# Map\n\n## 2.6 Деревья вкладок\n\n[a](#26-ветки-раздела)\n"})
        self.assertFails(repo, "no heading #26-ветки-раздела", "did you mean #26-деревья-вкладок?")

    def test_code_comments_and_fences_hide_links(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\n```\n[x](gone.md)\n```\n\nInline `[x](gone.md)` too.\n\n"
            "- item\n\n    ```\n    [x](gone.md)\n    ```\n\n"
            "<!-- [x](gone.md)\n[y](gone.md) -->\n\n[^1]: a footnote\n")})
        self.assertPasses(repo)

    def test_comment_opener_inside_code_does_not_hide_the_rest(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\nComments start with `<!--`.\n\n[broken](gone.md)\n\n## Regions\n\n[ok](#regions)\n")})
        out = self.assertFails(repo, "broken link: gone.md")
        self.assertNotIn("#regions", out)

    def test_image_inside_link_and_link_text_on_two_lines(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\n[![shot](../assets/missing.png)](https://example.com)\n\n"
            "See [the old\nrules](gone.md).\n")})
        self.assertFails(repo, "broken link: ../assets/missing.png", "docs/spec/map.md:5  [links] broken link: gone.md")

    def test_decision_mark_is_not_a_link_definition(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[decided 2026-11-14]: The cap applies to all.\n"})
        self.assertPasses(repo)

    def test_reference_links(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\nSee [the regions][r].\n\n[r]: gone.md\n"})
        self.assertFails(repo, "broken link: gone.md")

    def test_html_attributes_only_inside_tags(self):
        repo = Repo(self, {"docs/spec/map.md": (
            "# Map\n\nThe attributes src=\"demo.png\" and `<a id=\"ghost\">` are text.\n\n[x](#ghost)\n")})
        self.assertFails(repo, "no heading #ghost")

    def test_reports_do_not_check_code_links_but_check_document_links(self):
        repo = Repo(self, {
            "docs/README.md": "# Docs\n\n- [Spec](spec/README.md)\n- [Reports](reports/README.md)\n",
            "docs/reports/README.md": "# Reports\n\n- [Run](2026-01-01-run.md)\n",
            "docs/reports/2026-01-01-run.md": "# Run\n\n[code](../../src/Gone.cs)\n",
        })
        out = self.assertPasses(repo)
        self.assertIn("not checked, code links in reports, research and plans (1)", out)
        repo.write({"docs/reports/2026-01-01-run.md": "# Run\n\n[doc](../spec/gone.md)\n"})
        self.assertFails(repo, "[links] broken link: ../spec/gone.md")

    def test_links_through_symbolic_links(self):
        repo = Repo(self, {
            "shared/images/pic.png": "png",
            "shared/table.csv": "a,b\n",
            "docs/assets/shared": Link("../../shared/images"),
            "docs/spec/map.md": ("# Map\n\n![p](../assets/shared/pic.png)\n\n"
                                 "[t](../assets/shared/../table.csv)\n"),
        })
        self.assertPasses(repo)


class CodeReferenceTests(WardenTest):
    def test_code_to_documents(self):
        repo = Repo(self, {"src/A.cs": "// rules: docs/spec/map.md#regions\n"})
        self.assertPasses(repo)
        repo.write({"src/A.cs": "// docs/spec/map.md#nowhere and docs/spec/gone.md\n"})
        self.assertFails(repo, "src/A.cs:1  [code-to-docs] no heading #nowhere",
                         "reference to a missing document: docs/spec/gone.md")

    def test_urls_and_longer_names_are_not_references(self):
        repo = Repo(self, {"src/A.cs": ("// https://example.com/blob/main/docs/spec/gone.md\n"
                                        "// docs/spec/map.md.meta\n")})
        self.assertPasses(repo)

    def test_long_path_does_not_hang(self):
        long_path = "docs/" + "d/" * 40 + "file.txt docs/spec/map.md"
        repo = Repo(self, {"src/A.cs": f"// {long_path}\n"})
        start = time.time()
        self.assertPasses(repo)
        self.assertLess(time.time() - start, 5)

    def test_git_settings_do_not_change_the_result(self):
        repo = Repo(self, {"src/A.cs": "// docs/spec/gone.md\n"})
        repo.git("config", "grep.column", "true")
        repo.git("config", "color.grep", "always")
        repo.git("config", "color.ui", "always")
        self.assertFails(repo, "reference to a missing document: docs/spec/gone.md")

    def test_section_numbers(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n## 1. Regions\n",
                           "src/A.cs": "// docs/spec/map.md §1\n"})
        self.assertFails(repo, "section number reference")
        repo.write({"docs-warden.json": json.dumps({"sectionRefs": True})})
        self.assertPasses(repo)
        repo.write({"src/A.cs": "// docs/spec/map.md §2\n"})
        self.assertFails(repo, "no section 2 in docs/spec/map.md")

    def test_documents_to_code(self):
        lines = "\n".join(f"// line {i}" for i in range(1, 15)) + "\nvoid Rebuild() {}\n"
        repo = Repo(self, {"src/Long.cs": lines, "docs/spec/map.md": (
            "# Map\n\n`src/World.cs`, `World.cs`, `src/World.cs:3 → Rebuild`, `news/<id>/`\n")})
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": ("# Map\n\n`src/Gone.cs`\n\n`src/World.cs:3`\n\n"
                                         "`src/Long.cs:2 → Rebuild`\n\n`src/World.cs:1-300 → Rebuild`\n")})
        self.assertFails(repo, "path does not exist: src/Gone.cs",
                         "line reference without a symbol",
                         "Rebuild now stands at line 15",
                         "line 1-300 does not exist in src/World.cs (4 lines)")

    def test_paths_into_a_folder_deleted_in_this_commit(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n`src/World.cs:3 → Rebuild`\n"})
        repo.write({"src/World.cs": None})
        repo.git("add", "-A")
        self.assertFails(repo, "line reference to a missing file", args=("--staged",))

    def test_local_files_in_inline_code_are_not_errors(self):
        repo = Repo(self, {".gitignore": "artifacts/\n.env\n",
                           "docs/spec/map.md": "# Map\n\nBuild goes to `artifacts/WebGL/`, secrets to `src/.env`.\n"})
        out = self.assertPasses(repo)
        self.assertIn("not checked, paths to local or submodule files (1)", out)  # artifacts/ is not a tracked root

    def test_plans_may_name_files_that_do_not_exist_yet(self):
        repo = Repo(self, {
            "docs/README.md": "# Docs\n\n- [Spec](spec/README.md)\n- [Plans](plans/README.md)\n",
            "docs/plans/README.md": "# Plans\n\n- [Next](next.md)\n",
            "docs/plans/next.md": "# Next\n\nAdd `src/New.cs` and [its test](../../src/NewTests.cs#L1).\n",
        })
        self.assertPasses(repo)

    def test_bare_names_when_enabled(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n`World.cs:3 → Rebuild`, `127.0.0.1:5432`\n"},
                    settings={"resolveBareNames": True})
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": "# Map\n\n`World.cs:3 → Gone`\n"})
        self.assertFails(repo, "Gone is not in src/World.cs any more")


class ValueTests(WardenTest):
    CONFIG = json.dumps({"price": 1600, "flag": True, "none": None, "big": 9007199254740993,
                         "items": [{"key": "a"}, {"key": "b", "off": True}, {"key": "c"}]})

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

    def test_single_values(self):
        line = ("Price <!-- lint:value json=config.json:price -->**1 600**<!-- /lint:value -->, "
                "flag <!-- lint:value json=config.json:flag -->true<!-- /lint:value -->, "
                "none <!-- lint:value json=config.json:none -->null<!-- /lint:value -->, "
                "id <!-- lint:value json=config.json:big -->9007199254740993<!-- /lint:value -->.")
        repo = Repo(self, {"config.json": self.CONFIG, "docs/spec/map.md": f"# Map\n\n{line}\n"})
        self.assertPasses(repo)
        repo.write({"config.json": self.CONFIG.replace("1600", "1700").replace("9007199254740993",
                                                                                "9007199254740992")})
        self.assertFails(repo, "value **1 600** differs from its source: 1700",
                         "value 9007199254740993 differs from its source: 9007199254740992")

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
                           "docs/spec/map.md": doc.replace("\n", "\r\n")})
        self.assertPasses(repo)
        repo.write({"config.json": json.dumps({"names": ["x", "y", "z"]}),
                    "docs/spec/map.md": doc.replace("`x`, `y`", "`x`, `y`, `z`").replace("\n", "\r\n")})
        self.assertFails(repo, "generated block table is out of date")
        code, out = repo.warden("generate")
        self.assertEqual(code, 0, out)
        self.assertPasses(repo)
        with open(os.path.join(repo.path, "docs/spec/map.md"), "rb") as fh:
            self.assertIn(b"| z |\r\n", fh.read())

    def test_baseline_does_not_hide_a_changed_mismatch(self):
        line = "Price <!-- lint:value json=config.json:price -->100<!-- /lint:value -->"
        repo = Repo(self, {"config.json": json.dumps({"price": 110}), "docs/spec/map.md": f"# Map\n\n{line}\n"})
        repo.warden("--accept-baseline", "--adopting")
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": f"# Map\n\n{line.replace('100', '9999')}\n"})
        self.assertFails(repo, "value 9999 differs from its source: 110")


class GenreTests(WardenTest):
    def test_spec_headings_plan_links_and_report_names(self):
        repo = Repo(self, {
            "docs/README.md": ("# Docs\n\n- [Spec](spec/README.md)\n- [Plans](plans/README.md)\n"
                               "- [Reports](reports/README.md)\n"),
            "docs/plans/README.md": "# Plans\n\n- [Market](market.md)\n",
            "docs/plans/market.md": "# Market rework\n",
            "docs/reports/README.md": "# Reports\n\n- [Run](run.md)\n",
            "docs/reports/run.md": "# Run\n",
            "docs/spec/map.md": ("# Map\n\n## M4.2 Market\n\nSee [plan](../plans/market.md) and [the plan][p].\n\n"
                                 "## Related plans\n\n- [Market rework](../plans/market.md)\n\n"
                                 "[p]: ../plans/market.md\n"),
        })
        out = self.assertFails(repo, "spec heading names an event: M4.2 Market",
                               "docs/spec/map.md:5  [genre] spec links to a plan: ../plans/market.md",
                               "report name does not start with a date: run.md")
        self.assertEqual(out.count("spec links to a plan"), 2, out)

    def test_nothing_links_into_the_attic(self):
        repo = Repo(self, {"docs/attic/old.md": "# Old\n\n[broken](nowhere.md)\n",
                           "docs/spec/map.md": "# Map\n\n[old](../attic/old.md)\n",
                           "src/A.cs": "// docs/attic/old.md\n"})
        out = self.assertFails(repo, "docs/spec/map.md:3  [genre] link into the attic",
                               "src/A.cs:1  [genre] code refers to a document in the attic")
        self.assertNotIn("nowhere.md", out)

    def test_documents_in_unknown_folders(self):
        repo = Repo(self, {"docs/notes/x.md": "# X\n"})
        self.assertFails(repo, "folder notes/ is not a genre")

    def test_only_enabled_checks_block_but_their_findings_are_complete(self):
        repo = Repo(self, {".gitignore": "artifacts/\n",
                           "docs/spec/map.md": "# Map\n\n[t](../../artifacts/run.csv) [w](../../src/World.cs#L1)\n"},
                    settings={"enabled": ["local-results", "docs-to-code"]})
        self.assertFails(repo, "[local-results] link to a local file", "[docs-to-code] line link without a symbol")


class ReachabilityTests(WardenTest):
    def test_every_document_reachable_from_the_index(self):
        repo = Repo(self, {"docs/spec/orphan.md": "# Orphan\n"})
        self.assertFails(repo, "docs/spec/orphan.md:1  [reachability] not reachable from the index",
                         "list it in docs/spec/README.md")
        repo.write({"docs/spec/README.md": "# Spec\n\n- [Map](map.md)\n- [Orphan](orphan.md)\n"})
        self.assertPasses(repo)

    def test_folder_links_reach_their_index_and_definitions_alone_do_not(self):
        repo = Repo(self, {"docs/README.md": "# Docs\n\n- [Spec](spec/)\n\n[unused]: spec/orphan.md\n",
                           "docs/spec/orphan.md": "# Orphan\n"})
        out = self.assertFails(repo, "docs/spec/orphan.md:1  [reachability]")
        self.assertNotIn("docs/spec/README.md:1  [reachability]", out)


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
            "docs/assets/My Icon.png": "png",
            "tools/linked.png": Link("../docs/assets/linked.png"),
            "tools/importer.cs": "var build = \"../docs/assets/build.py\";\nvar icon = \"docs/assets/My Icon.png\";\n",
            "docs/spec/map.md": "# Map\n\n[album](../assets/album.html)\n",
        }, settings={"assetOwners": {"docs/assets/icons/": "docs/assets/build.py"}})
        out = self.assertFails(repo)
        unused = sorted(line.split(":1  [assets]")[0] for line in out.splitlines() if "[assets] asset is not used" in line)
        self.assertEqual(unused, ["docs/assets/other.png", "docs/assets/stale.html"], out)
        repo.write({"docs/assets/build.py": None, "tools/importer.cs": "// nothing\n"})
        out = self.assertFails(repo, "owner docs/assets/build.py of docs/assets/icons does not exist",
                               "docs/assets/icons/x.svg:1  [assets] asset is not used")

    def test_a_link_to_the_asset_folder_does_not_use_everything(self):
        repo = Repo(self, {"docs/assets/a.png": "png", "docs/spec/map.md": "# Map\n\n[all](../assets/)\n"})
        self.assertFails(repo, "docs/assets/a.png:1  [assets]")

    def test_assets_delete_takes_names_literally(self):
        repo = Repo(self, {
            "docs/assets/icon1.png": "png",
            "docs/assets/icon[1].png": "png",
            "docs/spec/map.md": "# Map\n\n![i](../assets/icon1.png)\n",
        })
        repo.write({"docs/assets/untracked.png": "png"})
        code, out = repo.warden("assets", "--delete")
        self.assertEqual(code, 0, out)
        self.assertTrue(repo.exists("docs/assets/icon1.png"))
        self.assertFalse(repo.exists("docs/assets/icon[1].png"))
        self.assertFalse(repo.exists("docs/assets/untracked.png"))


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

    def test_staged_check_ignores_unstaged_gitignore_and_personal_excludes(self):
        repo = Repo(self, {".gitignore": "artifacts/\n",
                           "docs/spec/map.md": "# Map\n\n[table](../../artifacts/run.csv)\n"})
        repo.write({".gitignore": "\n"})
        with open(os.path.join(repo.path, ".git/info/exclude"), "a") as fh:
            fh.write("other/\n")
        self.assertFails(repo, "[local-results]", args=("--staged",))
        repo.write({"docs/spec/map.md": "# Map\n\n[x](../../other/run.csv)\n"})
        repo.git("add", "docs/spec/map.md")
        self.assertFails(repo, "[links] broken link: ../../other/run.csv", args=("--staged",))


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

    def test_merge_conflict_is_a_setup_error(self):
        repo = Repo(self)
        repo.git("checkout", "-q", "-b", "other")
        repo.write({"docs/spec/map.md": "# Map\n\nOther.\n"})
        repo.commit("other")
        repo.git("checkout", "-q", "-")
        repo.write({"docs/spec/map.md": "# Map\n\nMain.\n"})
        repo.commit("main")
        repo.git("merge", "other", check=False)
        self.assertFails(repo, "unresolved merge conflict in docs/spec/map.md", args=("--staged",), code=2)


class BaselineTests(WardenTest):
    def test_adopting_recording_and_shrinking(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[old](gone.md)\n"})
        code, out = repo.warden("--accept-baseline")
        self.assertEqual(code, 1, out)
        self.assertIn("New violations, not recorded", out)
        code, out = repo.warden("--accept-baseline", "--adopting")
        self.assertEqual(code, 0, out)
        self.assertPasses(repo)
        repo.write({"docs/spec/map.md": "# Map\n\n[new](other.md)\n"})
        self.assertFails(repo, "broken link: other.md", "baseline entry no longer matches")
        repo.write({"docs/spec/map.md": "# Map\n"})
        self.assertFails(repo, "baseline entry no longer matches")
        code, out = repo.warden("--accept-baseline")
        self.assertEqual(code, 0, out)
        self.assertPasses(repo)

    def test_a_document_naming_the_baseline_file_before_it_exists(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\nOld issues: `tools/docs-warden/baseline.json`.\n\n[old](gone.md)\n"})
        code, out = repo.warden("--accept-baseline", "--adopting")
        self.assertEqual(code, 0, out)
        self.assertPasses(repo)

    def test_staged_baseline_may_only_shrink(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[old](gone.md)\n"})
        repo.warden("--accept-baseline", "--adopting")
        repo.git("add", "-A")
        self.assertFails(repo, "baseline grew", args=("--staged",))
        self.assertPasses(repo, "--staged", env={"DOCS_WARDEN_ADOPTING": "1"})
        repo.commit("adopt")
        self.assertPasses(repo, "--staged")

    def test_accept_baseline_on_the_staged_version(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[a](gone.md)\n",
                           "docs/spec/README.md": "# Spec\n\n- [Map](map.md)\n- [Two](two.md)\n",
                           "docs/spec/two.md": "# Two\n\n[b](gone2.md)\n"})
        repo.warden("--accept-baseline", "--adopting")
        repo.commit("adopt")
        repo.write({"docs/spec/map.md": "# Map\n", "docs/spec/two.md": "# Two\n"})
        repo.git("add", "docs/spec/map.md")  # someone else's fix of two.md stays unstaged
        code, out = repo.warden("--accept-baseline", "--staged")
        self.assertEqual(code, 0, out)
        self.assertPasses(repo, "--staged")
        staged = repo.git("show", ":tools/docs-warden/baseline.json").stdout
        self.assertIn("gone2.md", staged)
        self.assertNotIn("gone.md\"", staged)

    def test_renamed_document_moves_its_violation(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n[old](gone.md)\n"})
        repo.warden("--accept-baseline", "--adopting")
        repo.git("mv", "docs/spec/map.md", "docs/spec/world.md")
        repo.write({"docs/spec/README.md": "# Spec\n\n- [World](world.md)\n"})
        self.assertFails(repo, "docs/spec/world.md:3  [links] broken link: gone.md",
                         "baseline entry no longer matches: [links] docs/spec/map.md")

    def test_plugin_checks_use_the_baseline(self):
        plugin = ("def arch(ctx):\n"
                  "    if ctx.exists('src/Bad.cs'):\n"
                  "        ctx.add('architecture', 'src/Bad.cs', 1, 'bad dependency', key='Bad')\n"
                  "CHECKS = {'architecture': arch}\n")
        repo = Repo(self, {"tools/docs-warden/plugins/arch.py": plugin, "src/Bad.cs": "class Bad {}\n"})
        self.assertFails(repo, "[architecture] bad dependency")
        repo.warden("--accept-baseline", "--adopting")
        self.assertPasses(repo)
        repo.write({"src/Bad.cs": None})
        self.assertFails(repo, "baseline entry no longer matches: [architecture]")


class RenameMapTests(WardenTest):
    old = "docs/spec/map.md"
    new = "docs/guides/world/map.md"

    def test_links_in_both_directions(self):
        repo = Repo(self, {
            self.old: '\ufeff# Map\r\n[Spec](README.md "title") ![pin](../assets/pin.png)\r\n'
                      '[here](#map) [root](/docs/spec/README.md)\r\n',
            "docs/assets/pin.png": "image",
            "AGENTS.md": "[map](docs/spec/map.md?view=1#map) `./docs/spec/map.md#map`\n"
                         "`src/World.cs:3 → Rebuild` [web](https://example.org/docs/spec/map.md)\n",
        })
        self.assertPasses(repo, *repo.rename_args({self.old: self.new, "src/World.cs": "game/World.cs"}))
        self.assertFalse(repo.exists(self.old))
        self.assertEqual(repo.git("ls-files", self.new).stdout, self.new + "\n")
        self.assertIn("[Map](../guides/world/map.md)", repo.read("docs/spec/README.md"))
        self.assertEqual(repo.read(self.new),
                         '\ufeff# Map\r\n[Spec](../../spec/README.md "title") ![pin](../../assets/pin.png)\r\n'
                         '[here](#map) [root](/docs/spec/README.md)\r\n')
        self.assertEqual(repo.read("AGENTS.md"),
                         "[map](docs/guides/world/map.md?view=1#map) `./docs/guides/world/map.md#map`\n"
                         "`game/World.cs:3 → Rebuild` [web](https://example.org/docs/spec/map.md)\n")
        self.assertPasses(repo)

    def test_markdown_target_positions(self):
        repo = Repo(self, {"outside.md": (
            '[docs/spec/map.md](docs/spec/map.md "docs/spec/map.md")\n'
            '[id]: <docs/spec/map.md> "title"\n'
            '[![icon](docs/spec/map.md)\nlabel](docs/spec/map.md) [id]\n'
            '<a href="docs/spec/map.md">map</a>\n'
            '<!-- [hidden](docs/spec/map.md) --> `[example](docs/spec/map.md)`\n'
            '~~~\n[example](docs/spec/map.md)\n~~~\n')})
        self.assertPasses(repo, *repo.rename_args({self.old: "docs/spec/new map.md"}))
        self.assertEqual(repo.read("outside.md"), (
            '[docs/spec/map.md](docs/spec/new%20map.md "docs/spec/map.md")\n'
            '[id]: <docs/spec/new%20map.md> "title"\n'
            '[![icon](docs/spec/new%20map.md)\nlabel](docs/spec/new%20map.md) [id]\n'
            '<a href="docs/spec/new%20map.md">map</a>\n'
            '<!-- [hidden](docs/spec/map.md) --> `[example](docs/spec/map.md)`\n'
            '~~~\n[example](docs/spec/map.md)\n~~~\n'))
        self.assertPasses(repo)

    def test_anchor_override_and_code_references(self):
        repo = Repo(self, {
            "src/World.cs": "// ../docs/spec/map.md#regions, § 2.4 and /docs/spec/map.md §3\n"
                            "// docs/spec/map.md.meta https://example.org/docs/spec/map.md\n",
            "config.json": '["docs/spec/map.md#regions"]',
            "script.sh": "# docs/spec/map.md#map.\n",
            self.old: "# Map\n[Regions](#regions) `docs/spec/map.md#regions`\n",
            "docs/README.md": "# Docs\n[Spec](spec/README.md) [Regions](spec/map.md#regions)\n",
        })
        mapping = {self.old: self.new, "anchors": {self.old + "#regions": "docs/spec/README.md#spec"}}
        self.assertPasses(repo, *repo.rename_args(mapping))
        self.assertEqual(repo.read("src/World.cs"),
                         "// ../docs/spec/README.md#spec, § 2.4 and /docs/guides/world/map.md §3\n"
                         "// docs/spec/map.md.meta https://example.org/docs/spec/map.md\n")
        self.assertEqual(repo.read("config.json"), '["docs/spec/README.md#spec"]')
        self.assertEqual(repo.read("script.sh"), "# docs/guides/world/map.md#map.\n")
        self.assertIn("[Regions](../../spec/README.md#spec) `docs/spec/README.md#spec`", repo.read(self.new))
        self.assertIn("[Regions](spec/README.md#spec)", repo.read("docs/README.md"))

    def test_anchors_without_file_moves(self):
        repo = Repo(self, {"outside.md": "[Regions](docs/spec/map.md#REGIONS)\n",
                           "src/link.cs": "// docs/spec/map.md#regions.\n"})
        args = repo.rename_args({"anchors": {self.old + "#regions": "docs/spec/README.md#spec"}})
        self.assertPasses(repo, *args)
        self.assertEqual(repo.read("outside.md"), "[Regions](docs/spec/README.md#spec)\n")
        self.assertEqual(repo.read("src/link.cs"), "// docs/spec/README.md#spec.\n")
        self.assertPasses(repo)

    def test_baseline_files_relative_and_embedded_keys(self):
        repo = Repo(self, {
            self.old: "# Map\n[missing](gone.md) [missing](gone.md)\n",
            "src/World.cs": "// docs/spec/map.md#map §2\n",
        }, settings={"baseline": "debt.json"})
        self.assertPasses(repo, "--accept-baseline", "--adopting")
        baseline = json.loads(repo.read("debt.json"))
        baseline["entries"].append({"check": "custom", "file": self.old,
                                    "key": "src=docs/spec/map.md | docs/spec/map.md.meta"})
        repo.write({"debt.json": json.dumps(baseline)})
        self.assertPasses(repo, *repo.rename_args({self.old: self.new}))
        entries = json.loads(repo.read("debt.json"))["entries"]
        self.assertIn({"check": "links", "file": self.new, "key": "../../spec/gone.md", "count": 2}, entries)
        self.assertIn({"check": "custom", "file": self.new,
                       "key": "src=docs/guides/world/map.md | docs/spec/map.md.meta", "count": 1}, entries)
        self.assertPasses(repo)

    def test_symlink_targets_and_moved_symlink(self):
        repo = Repo(self, {"links/map": Link("../docs/spec/map.md"), "alias": Link(self.old)})
        repo.write({"absolute": Link(os.path.join(repo.path, self.old))})
        self.assertPasses(repo, *repo.rename_args({self.old: self.new, "alias": "nested/alias"}))
        self.assertEqual(os.readlink(os.path.join(repo.path, "links/map")), "../" + self.new)
        self.assertEqual(os.readlink(os.path.join(repo.path, "nested/alias")), "../" + self.new)
        self.assertEqual(os.readlink(os.path.join(repo.path, "absolute")), os.path.join(repo.path, self.new))
        self.assertPasses(repo)

    def test_links_through_a_directory_symlink(self):
        repo = Repo(self, {"README.md": "# Project\n", "alias": Link("docs/spec"), "shortcut": Link("alias/map.md"),
                           "outside.md": "[Map](alias/map.md) [Index](alias/../README.md)\n"})
        self.assertPasses(repo, *repo.rename_args({self.old: self.new, "outside.md": "sub/index.md"}))
        self.assertEqual(repo.read("sub/index.md"), "[Map](../docs/guides/world/map.md) [Index](../docs/README.md)\n")
        self.assertEqual(os.readlink(os.path.join(repo.path, "shortcut")), self.new)
        self.assertPasses(repo)

    def test_generated_excluded_and_attic_are_left_alone(self):
        files = {"src/Generated/Map.cs": "// docs/spec/map.md\n",
                 "Generated/index.md": "[Map](../docs/spec/map.md)\n",
                 "docs/attic/old.md": "[Map](../spec/map.md)\n",
                 "src/other.cs": "// docs/spec/map.md\n"}
        repo = Repo(self, files, settings={"exclude": ["src/other.cs"]})
        out = self.assertPasses(repo, *repo.rename_args({self.old: self.new, "src": "app"}))
        for path, content in files.items():
            self.assertEqual(repo.read(path), content)
        self.assertIn("regenerate", out)
        self.assertIn("src/Generated/Map.cs", out)
        self.assertIn("Generated/index.md", out)
        self.assertNotIn("other.cs", out)
        self.assertNotIn("attic", out)

    def test_custom_generated_patterns(self):
        repo = Repo(self, {"auto.cs": "// docs/spec/map.md\n"}, settings={"generatedPatterns": ["auto.*"]})
        out = self.assertPasses(repo, *repo.rename_args({self.old: self.new}))
        self.assertIn("auto.cs", out)
        self.assertEqual(repo.read("auto.cs"), "// docs/spec/map.md\n")

    def test_folder_move_and_expanded_json(self):
        repo = Repo(self, {"docs/README.md": "# Docs\n[Spec](spec/) `docs/spec/`\n"})
        repo.write({"docs/spec/pics/new.png": "image"})
        args = repo.rename_args({"docs/spec/": "docs/guides/"}, "--print-map")
        proc = subprocess.run([sys.executable, WARDEN, *args], cwd=repo.path, env=repo.env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {
            "docs/spec/" + name: "docs/guides/" + name for name in ("README.md", "map.md", "pics/new.png")})
        self.assertEqual(repo.read("docs/README.md"), "# Docs\n[Spec](guides/) `docs/guides/`\n")
        self.assertEqual(repo.read("docs/guides/pics/new.png"), "image")
        self.assertFalse(repo.exists("docs/spec"))
        self.assertEqual(repo.git("ls-files", "docs/guides/pics").stdout, "")
        self.assertPasses(repo)

    def test_dry_run_changes_neither_index_nor_working_tree(self):
        repo = Repo(self, {"alias": Link(self.old)})
        args = repo.rename_args({self.old: self.new}, "--dry-run")
        out = self.assertPasses(repo, *args)
        for path in (self.old, self.new, "docs/spec/README.md", "alias"):
            self.assertIn(path, out)
        self.assertEqual(repo.git("status", "--porcelain").stdout, "")
        self.assertFalse(repo.exists("docs/guides"))

    def test_invalid_moves_fail_before_any_writes(self):
        repo = Repo(self, {"alias": Link("docs")})
        for bad in ("../escape", "/absolute", ".git/config", "alias/new.md", "docs/README.md", self.new):
            with self.subTest(bad=bad):
                args = repo.rename_args({self.old: self.new, "src/World.cs": bad})
                self.assertFails(repo, "rename-map", args=args, code=2)
                self.assertEqual(repo.git("status", "--porcelain").stdout, "")
                self.assertFalse(repo.exists("docs/guides"))


class RobustnessTests(WardenTest):
    def test_setup_problems_exit_with_code_2(self):
        repo = Repo(self, settings={"exclude": "*.tmp"})
        self.assertFails(repo, "exclude must be a list of strings", code=2)
        repo.write({"docs-warden.json": json.dumps({"baseline": "../outside.json"})})
        self.assertFails(repo, "baseline must be a path inside the repository", code=2)
        repo.write({"docs-warden.json": "{}", "tools/docs-warden/baseline.json": "[]"})
        self.assertFails(repo, "expected an object with a list of entries", code=2)
        repo.write({"tools/docs-warden/baseline.json": None,
                    "tools/docs-warden/plugins/broken.py": "def boom(ctx):\n    raise RuntimeError('x')\n"
                                                           "CHECKS = {'boom': boom}\n"})
        self.assertFails(repo, "plugin check boom failed", code=2)
        self.assertPasses(repo, "--no-plugins")
        code, out = repo.warden("--config", os.path.join(repo.path, "missing.json"))
        self.assertEqual(code, 2, out)

    def test_generate_reports_unknown_generators(self):
        repo = Repo(self, {"docs/spec/map.md": "# Map\n\n<!-- generated:nope -->\n<!-- /generated:nope -->\n"})
        self.assertFails(repo, "no generator named nope", code=1)
        code, out = repo.warden("generate")
        self.assertEqual(code, 2, out)

    def test_exclude_uses_git_glob_semantics(self):
        repo = Repo(self, {"notes/deep/a.md": "[x](gone.md)\n"}, settings={"exclude": ["notes/*.md"]})
        self.assertFails(repo, "notes/deep/a.md:1  [links] broken link")
        repo.write({"docs-warden.json": json.dumps({"exclude": ["notes/**"]})})
        self.assertPasses(repo)


class HookTests(WardenTest):
    def test_install_hooks_blocks_a_bad_commit_and_keeps_the_old_hook(self):
        repo = Repo(self)
        script = repo.install_copy()
        hooks = os.path.join(repo.path, ".git", "hooks")
        os.makedirs(hooks, exist_ok=True)
        old = os.path.join(hooks, "pre-commit")
        with open(old, "w") as fh:
            fh.write("#!/bin/sh\ntouch \"$(git rev-parse --show-toplevel)/old-hook-ran\"\n")
        os.chmod(old, 0o755)
        code, out = repo.warden("install-hooks", script=script)
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(old + ".local"))
        repo.write({"docs/spec/map.md": "# Map\n\n[broken](gone.md)\n", ".gitignore": "old-hook-ran\n"})
        result = repo.commit("bad", verify=True, expect_ok=False)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("broken link: gone.md", result.stdout + result.stderr)
        self.assertTrue(repo.exists("old-hook-ran"))
        repo.write({"docs/spec/map.md": "# Map\n"})
        repo.commit("good", verify=True)

    def test_partial_commit_checks_what_is_committed(self):
        repo = Repo(self)
        script = repo.install_copy()
        repo.commit("add linter")
        repo.warden("install-hooks", script=script)
        repo.write({"docs/spec/map.md": "# Map\n\n[broken](gone.md)\n"})
        result = repo.commit("partial", verify=True, expect_ok=False, paths=["docs/spec/map.md"])
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_commit_in_a_linked_worktree_leaves_the_repository_alone(self):
        repo = Repo(self)
        script = repo.install_copy()
        repo.commit("add linter")
        repo.warden("install-hooks", script=script)
        with open(os.path.join(repo.path, ".git/info/exclude"), "a") as fh:
            fh.write("other/\n")
        settings = repo.read(".git/config")
        linked = tempfile.mkdtemp(prefix="warden-test-linked-")
        self.addCleanup(shutil.rmtree, linked, True)
        repo.git("worktree", "add", "-q", "-b", "linked", linked)
        with open(os.path.join(linked, "docs/spec/map.md"), "w", encoding="utf-8") as fh:
            fh.write("# Map\n\n[x](../../other/run.csv)\n")
        # Git gives the hook GIT_DIR only in a linked worktree.
        result = repo.git("-C", linked, "commit", "-q", "-a", "-m", "linked", check=False)
        self.assertEqual(repo.read(".git/config"), settings)
        self.assertIn("broken link: ../../other/run.csv", result.stdout + result.stderr)
        self.assertEqual(repo.git("status", "--short").stdout, "")

    def test_a_branch_without_the_linter_can_still_commit(self):
        repo = Repo(self)
        first = repo.git("rev-parse", "HEAD").stdout.strip()
        script = repo.install_copy()
        repo.commit("add linter")
        repo.warden("install-hooks", script=script)
        repo.git("checkout", "-q", "-b", "old", first)
        repo.write({"docs/spec/map.md": "# Map\n\nHotfix.\n"})
        repo.commit("hotfix", verify=True)

    def test_paths_with_shell_characters(self):
        repo = Repo(self)
        script = repo.install_copy("tools/a$b c")
        repo.commit("add linter")
        code, out = repo.warden("install-hooks", script=script)
        self.assertEqual(code, 0, out)
        repo.write({"docs/spec/map.md": "# Map\n\n[broken](gone.md)\n"})
        result = repo.commit("bad", verify=True, expect_ok=False)
        self.assertIn("broken link: gone.md", result.stdout + result.stderr)

    def test_refuses_a_hooks_folder_outside_the_repository(self):
        repo = Repo(self)
        script = repo.install_copy()
        shared = tempfile.mkdtemp(prefix="warden-hooks-")
        self.addCleanup(shutil.rmtree, shared, True)
        repo.git("config", "core.hooksPath", shared)
        code, out = repo.warden("install-hooks", script=script)
        self.assertEqual(code, 2, out)
        self.assertIn("outside this repository", out)
        self.assertEqual(os.listdir(shared), [])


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

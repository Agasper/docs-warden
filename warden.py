#!/usr/bin/env python3
"""docs-warden: keeps project documentation findable and true to the code.

Rules:               https://github.com/Agasper/docs-warden/blob/main/docs/spec/rules.md
How this file works: https://github.com/Agasper/docs-warden/blob/main/docs/spec/linter.md

Copy this file into a project as tools/docs-warden/warden.py. It needs Python 3.9 or
later and git 2.24 or later, nothing else.

    warden.py                          check the working tree
    warden.py --staged --quiet         check what is being committed (used by the hook)
    warden.py --report                 list every violation of every check
    warden.py --accept-baseline        drop baseline entries that no longer match
    warden.py --accept-baseline --staged
                                       the same for the staged version; stages the baseline
    warden.py --accept-baseline --adopting
                                       record all current violations (only while adopting)
    warden.py generate                 rewrite generated blocks from their sources
    warden.py assets [--delete]        list unused assets, or remove them
    warden.py rename-map <map.json>    move files and update references in the working tree
    warden.py install-hooks            install the pre-commit and pre-merge-commit shims

Plugins are Python code from the checked repository and run with your rights. Run
this only on repositories you trust, or pass --no-plugins.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import html
import importlib.util
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import traceback
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, unquote

VERSION = "0.3.2"
MIN_GIT = (2, 24)
SETTINGS_FILE = "docs-warden.json"
HOOK_MARK = "# docs-warden shim"
HOOK_NAMES = ("pre-commit", "pre-merge-commit")
ADOPTING_ENV = "DOCS_WARDEN_ADOPTING"

CORE_CHECKS = (
    "links",
    "code-to-docs",
    "docs-to-code",
    "values",
    "genre",
    "reachability",
    "assets",
    "local-results",
)
# Documents whose references into code are not contracts: reports and research
# describe code as it was, plans describe code that does not exist yet.
NO_CODE_CONTRACT = ("reports", "research", "plans", "attic")
FILE_MODES = ("100644", "100755")
SYMLINK = "120000"
GITLINK = "160000"

DEFAULTS = {
    "docs": "docs",
    "index": None,
    "genres": ["spec", "guides", "plans", "reports", "research", "attic", "assets"],
    "extraFolders": [],
    "assetFolders": None,
    "assetOwners": {},
    "codeRoots": [],
    "exclude": [],
    "generatedPatterns": ["**/Generated/**"],
    "externalRepos": [],
    "resolveBareNames": False,
    "sectionRefs": False,
    "specHeadingForbidden": [
        r"\b(?:19|20)\d\d-\d\d-\d\d\b",
        r"\b[MI]\d+(?:\.\d+)*\b",
        r"\bProposal\b",
        r"\bDecision\b",
    ],
    "relatedPlansHeadings": ["Related plans"],
    "reportNamePattern": r"^\d{4}-\d{2}-\d{2}-",
    "localResultsAllowedIn": ["reports", "research"],
    "enabled": list(CORE_CHECKS),
    "baseline": "tools/docs-warden/baseline.json",
    "pluginsDir": "tools/docs-warden/plugins",
}


class WardenError(Exception):
    """A problem with the setup or the environment, not with the documentation. Exit code 2."""


class SourceError(Exception):
    """A marker that cannot be evaluated; reported as a violation of the document."""


# --------------------------------------------------------------------------- git


def run_git(root: str, args: list, stdin: bytes = None, ok=(0,), env: dict = None) -> bytes:
    proc = subprocess.run(
        ["git", *args], cwd=root, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env
    )
    if proc.returncode not in ok:
        message = proc.stderr.decode("utf-8", "replace").strip()
        raise WardenError(f"git {' '.join(args[:3])}: {message}")
    return proc.stdout


def detached_environment(root: str) -> dict:
    """The environment without the variables that tie git to the project's repository.

    A hook gets GIT_DIR when the commit is made in a linked worktree. With it,
    `git init` in a scratch folder would open the project's repository instead
    and write core.bare = true to the settings that all its worktrees share.
    """
    local = set(text(run_git(root, ["rev-parse", "--local-env-vars"])).split())
    return {key: value for key, value in os.environ.items() if key not in local}


def text(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


def git_version(root: str) -> tuple:
    found = re.search(rb"(\d+)\.(\d+)", run_git(root, ["--version"]))
    return (int(found.group(1)), int(found.group(2))) if found else (0, 0)


def cat_file_batch(root: str, shas: list) -> dict:
    uniq = list(dict.fromkeys(shas))
    if not uniq:
        return {}
    out = run_git(root, ["cat-file", "--batch"], stdin=("\n".join(uniq) + "\n").encode())
    result, pos = {}, 0
    for sha in uniq:
        end = out.index(b"\n", pos)
        header = out[pos:end].split(b" ")
        pos = end + 1
        if len(header) < 3:
            raise WardenError(f"git cannot find object {sha}; the index may be damaged")
        size = int(header[2])
        result[sha] = out[pos:pos + size]
        pos += size + 1
    return result


def glob_to_regex(pattern: str):
    """Git `:(glob)` semantics: `*` and `?` stay inside one path component,
    `**/` matches any number of folders, a trailing `/**` everything inside."""
    out, i, n = [], 0, len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            out.append("(?:[^/]*/)*")
            i += 3
            continue
        if pattern.startswith("/**", i) and i + 3 == n:
            out.append("/.*")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        ch = pattern[i]
        if ch == "*":
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch == "[" and pattern.find("]", i + 2) > 0:
            end = pattern.find("]", i + 2)
            body = pattern[i + 1:end]
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append("[" + body.replace("\\", "\\\\") + "]")
            i = end
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile("^" + "".join(out) + "$")


class Snapshot:
    """One version of the repository: the staged index or the working tree.

    Every check reads files through this class, so documents, link targets,
    configuration and the baseline always come from the same version.
    """

    def __init__(self, root: str, staged: bool):
        self.root = root
        self.root_real = os.path.realpath(root)
        self.staged = staged
        self.entries = {}
        self._sha = {}
        self._cache = {}
        if staged:
            conflicts = set()
            for rec in run_git(root, ["ls-files", "--stage", "-z"]).split(b"\0"):
                if not rec:
                    continue
                meta, _, raw_path = rec.partition(b"\t")
                mode, sha, stage = meta.split(b" ")
                path = text(raw_path)
                if stage != b"0":
                    conflicts.add(path)
                    continue
                self.entries[path] = text(mode)
                self._sha[path] = text(sha)
            if conflicts:
                names = ", ".join(sorted(conflicts)[:10])
                raise WardenError(f"unresolved merge conflict in {names}; resolve it before checking")
        else:
            listed = run_git(root, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
            for raw_path in listed.split(b"\0"):
                if not raw_path:
                    continue
                path = text(raw_path).rstrip("/")
                full = os.path.join(root, path)
                if os.path.islink(full):
                    mode = SYMLINK
                elif os.path.isfile(full):
                    mode = "100644"
                elif os.path.isdir(full):
                    mode = GITLINK
                else:
                    continue  # deleted in the working tree
                self.entries[path] = mode
        self.dirs = set()
        for path in self.entries:
            parts = path.split("/")
            for i in range(1, len(parts)):
                self.dirs.add("/".join(parts[:i]))
        head = run_git(root, ["ls-tree", "--name-only", "-z", "HEAD"], ok=(0, 128))
        # Top-level names of this version and of HEAD: a path into a folder that this
        # commit deletes is still recognised as a path.
        self.roots = {p.split("/", 1)[0] for p in self.entries} | {text(n) for n in head.split(b"\0") if n}
        self._by_name = None
        self.read_many([p for p, m in self.entries.items() if m == SYMLINK])

    def is_file(self, path: str) -> bool:
        return self.entries.get(path) in FILE_MODES

    def files(self):
        return sorted(p for p, m in self.entries.items() if m in FILE_MODES)

    def by_name(self, name: str) -> list:
        if self._by_name is None:
            self._by_name = defaultdict(list)
            for path in self.files():
                self._by_name[posixpath.basename(path)].append(path)
        return self._by_name.get(name, [])

    def read_many(self, paths) -> None:
        need = [p for p in dict.fromkeys(paths) if p and p not in self._cache and p in self.entries]
        if not need:
            return
        if self.staged:
            data = cat_file_batch(self.root, [self._sha[p] for p in need])
            for path in need:
                self._cache[path] = data[self._sha[path]]
            return
        for path in need:
            full = os.path.join(self.root, path)
            try:
                if self.entries[path] == SYMLINK:
                    self._cache[path] = os.fsencode(os.readlink(full))
                else:
                    with open(full, "rb") as fh:
                        self._cache[path] = fh.read()
            except OSError as exc:
                raise WardenError(f"cannot read {path}: {exc.strerror}; if another process changed it, run again")

    def read_bytes(self, path: str) -> bytes:
        self.read_many([path])
        return self._cache.get(path, b"")

    def read_text(self, path: str) -> str:
        return self.read_bytes(path).decode("utf-8", "replace").lstrip("\ufeff")

    def inside(self, absolute: str):
        """The repository path of an absolute path inside this repository, or None."""
        for base in (self.root, self.root_real):
            base = base.rstrip("/") + "/"
            if absolute.startswith(base):
                return absolute[len(base):]
        return None

    def follow(self, path: str, trail: list = None):
        """`path` with every symbolic link on the way replaced by its target.

        Components are resolved one by one, so `..` after a link goes up from the
        link's target, as the file system does. The result need not exist.
        Returns "" for the repository root and None when the path leaves the
        repository. Links passed go into `trail`.
        """
        if path.startswith("/"):
            return None
        pending = [c for c in path.split("/") if c not in ("", ".")]
        done = []
        hops = 0
        while pending:
            part = pending.pop(0)
            if part == "..":
                if not done:
                    return None
                done.pop()
                continue
            done.append(part)
            prefix = "/".join(done)
            if self.entries.get(prefix) == SYMLINK:
                hops += 1
                if hops > 40:
                    return None
                if trail is not None:
                    trail.append(prefix)
                target = text(self.read_bytes(prefix))
                done.pop()
                if target.startswith("/"):
                    inner = self.inside(target)
                    if inner is None:
                        return None
                    done = []
                    target = inner
                pending = [c for c in target.split("/") if c not in ("", ".")] + pending
        return "/".join(done)

    def resolve(self, path: str, trail: list = None):
        """The real path of `path` in this snapshot, or None if it does not exist."""
        real = self.follow(path, trail)
        if real is None:
            return None
        if real == "" or real in self.entries or real in self.dirs:
            return real
        return None

    def in_submodule(self, path: str) -> bool:
        parts = path.split("/")
        return any(self.entries.get("/".join(parts[:i])) == GITLINK for i in range(1, len(parts)))

    def grep(self, args: list, pathspecs: list) -> list:
        """Run git grep with line numbers over this snapshot: (path, line, content)."""
        cmd = ["grep", "--no-color", "--no-column", "-I", "-z", "--full-name", "-n"]
        cmd += ["--cached"] if self.staged else ["--untracked"]
        out = run_git(self.root, cmd + args + ["--"] + pathspecs, ok=(0, 1))
        rows = []
        for line in out.split(b"\n"):
            if not line:
                continue
            parts = line.split(b"\0", 2)
            if len(parts) != 3 or not parts[1].isdigit():
                raise WardenError("unexpected output from git grep; check the grep settings in your git config")
            rows.append((text(parts[0]), int(parts[1]), text(parts[2])))
        return rows


class IgnoreRules:
    """Which paths the project's .gitignore files ignore, in the checked version only.

    git check-ignore reads the working tree and personal exclude files. To keep
    the result independent of both, the .gitignore files of the snapshot are
    copied into an empty scratch repository and asked there.
    """

    def __init__(self, snap: Snapshot):
        self.snap = snap
        self.cache = {}
        self.folder = None
        self.env = None

    def _prepare(self) -> None:
        self.env = detached_environment(self.snap.root)
        self.folder = tempfile.mkdtemp(prefix="docs-warden-ignore-")
        run_git(self.folder, ["-c", "init.templateDir=", "init", "-q"], env=self.env)
        sources = [p for p in self.snap.files() if posixpath.basename(p) == ".gitignore"]
        self.snap.read_many(sources)
        for path in sources:
            target = os.path.join(self.folder, path)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:
                fh.write(self.snap.read_bytes(path))

    def check(self, paths) -> None:
        need = [p for p in dict.fromkeys(paths) if p and p not in self.cache and not p.startswith("../")]
        if not need:
            return
        if self.folder is None:
            self._prepare()
        out = run_git(
            self.folder,
            ["-c", f"core.excludesFile={os.devnull}", "check-ignore", "-z", "--stdin", "--no-index"],
            stdin=("\0".join(need) + "\0").encode("utf-8", "surrogateescape"),
            ok=(0, 1),
            env=self.env,
        )
        hits = {text(p) for p in out.split(b"\0") if p}
        for path in need:
            self.cache[path] = path in hits

    def ignored(self, path: str) -> bool:
        self.check([path])
        return self.cache.get(path, False)

    def close(self) -> None:
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)


# --------------------------------------------------------------------- markdown

FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
FENCE_CLOSE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")
ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
BLOCKQUOTE = re.compile(r"^(?: {0,3}> ?)+")
LINK = re.compile(
    r"(!?)\[((?:[^\[\]\\]|\\.|\[(?:[^\[\]\\]|\\.)*\])*)\]"
    r"\(\s*(<[^<>\n]*>|(?:[^\s()\\]|\\.|\((?:[^\s()\\]|\\.)*\))*)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?\s*\)"
)
FULL_REF = re.compile(r"(!?)\[((?:[^\[\]\\]|\\.|\[(?:[^\[\]\\]|\\.)*\])*)\]\[((?:[^\[\]\\]|\\.)*)\]")
SHORT_REF = re.compile(r"(!?)\[((?:[^\[\]\\]|\\.)+)\](?![\[(:])")
REFDEF = re.compile(
    r"^ {0,3}\[(?!\^)((?:[^\[\]\\]|\\.)+)\]:[ \t]*(<[^<>\n]*>|\S+)"
    r"(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?[ \t]*$"
)
HTML_TAG = re.compile(r"<[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>")
HTML_ATTR = re.compile(r"""\b(href|src|name|id)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
MARKER = re.compile(r"^<!--\s*(/?)(lint:list|lint:value|generated:[\w.-]+)\s*(.*?)\s*-->$", re.S)
TICKS = re.compile(r"`+")
SPECIAL = re.compile(r"[\\`<]")
SECTION_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)\.?(?:\s|$)")
EXTERNAL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:|^//")
LINE_ANCHOR = re.compile(r"^L\d+(?:-L?\d+)?$")
ESCAPED = re.compile(r"\\([!-/:-@\[-`{-~])")
HEADING_IMAGE = re.compile(r"!\[(?:[^\[\]\\]|\\.)*\]\([^)]*\)")
HEADING_LINK = re.compile(r"\[((?:[^\[\]\\]|\\.)*)\]\([^)]*\)")
STAR_EMPHASIS = re.compile(r"(\*+)(?=\S)(.+?)(?<=\S)\1")
UNDERSCORE_EMPHASIS = re.compile(r"(?<![^\W_])(_+)(?=\S)(.+?)(?<=\S)\1(?![^\W_])")


def scan_inline(line: str, in_comment: bool):
    """Split one line into what a reader sees and what is code or comment.

    Scans left to right, as Markdown does: a backtick run opens a code span only
    if a run of the same length closes it; `<!--` opens a comment that may end on
    a later line. Returns (visible text with code and comments blanked, code spans
    as (start, end, content), closed comments as (start, end), still in comment).
    """
    n = len(line)
    chars = list(line)
    spans, comments = [], []

    def blank(start, end):
        for k in range(start, end):
            chars[k] = " "

    i = 0
    if in_comment:
        end = line.find("-->")
        if end < 0:
            return " " * n, spans, comments, True
        blank(0, end + 3)
        i = end + 3
    while i < n:
        special = SPECIAL.search(line, i)
        if not special:
            break
        i = special.start()
        ch = line[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            length = j - i
            close = None
            for run in TICKS.finditer(line, j):
                if run.end() - run.start() == length:
                    close = run
                    break
            if close is None:
                i = j
                continue
            spans.append((i, close.end(), line[j:close.start()]))
            blank(i, close.end())
            i = close.end()
            continue
        if line.startswith("<!--", i):
            end = line.find("-->", i + 4)
            if end < 0:
                blank(i, n)
                return "".join(chars), spans, comments, True
            comments.append((i, end + 3))
            blank(i, end + 3)
            i = end + 3
            continue
        i += 1
    return "".join(chars), spans, comments, False


def heading_text(raw: str) -> str:
    """Approximately the text GitHub renders for a heading."""
    raw = HEADING_IMAGE.sub("", raw)
    raw = HEADING_LINK.sub(lambda m: m.group(1), raw)
    _visible, spans, _comments, _open = scan_inline(raw, False)
    parts, last = [], 0
    for start, end, content in spans:
        parts.append((False, raw[last:start]))
        parts.append((True, content))
        last = end
    parts.append((False, raw[last:]))
    out = []
    for is_code, chunk in parts:
        if not is_code:
            protected = []

            def keep(match):
                protected.append(match.group(1))
                return f"\ue000{len(protected) - 1}\ue001"

            chunk = ESCAPED.sub(keep, chunk)
            chunk = re.sub(r"<[^>]+>", "", chunk)
            for _ in range(3):
                chunk = STAR_EMPHASIS.sub(r"\2", chunk)
                chunk = UNDERSCORE_EMPHASIS.sub(r"\2", chunk)
            chunk = re.sub("\ue000(\\d+)\ue001", lambda m: protected[int(m.group(1))], chunk)
            chunk = html.unescape(chunk)
        out.append(chunk)
    return "".join(out).strip()


def ere_escape(value: str) -> str:
    return re.sub(r"([.\[\]()*+?{}|^$\\])", r"\\\1", value)


def github_slug(raw: str) -> str:
    """Heading anchor as GitHub builds it: lower case, punctuation removed,
    each space turned into a hyphen, letters and digits of any script kept."""
    out = []
    for ch in heading_text(raw).lower():
        if ch in " -":
            out.append("-")
            continue
        cat = unicodedata.category(ch)
        if cat[0] in "LM" or cat in ("Nd", "Nl", "Pc"):
            out.append(ch)
    return "".join(out)


def unescape_target(target: str) -> str:
    target = target.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1]
    return ESCAPED.sub(r"\1", target)


def label_key(label: str) -> str:
    return " ".join(ESCAPED.sub(r"\1", label).split()).lower()


@dataclass
class Ref:
    line: int
    target: str
    kind: str  # link, image, html, reference (a use of a definition), definition
    target_pos: tuple = None  # line and column of the literal target, absent for reference uses


@dataclass
class Heading:
    line: int
    level: int
    raw: str
    slug: str


@dataclass
class Marker:
    line: int
    end: int
    closing: bool
    kind: str
    attrs: str


class MdDoc:
    """The parts of a Markdown file the checks need. Code blocks, inline code and
    HTML comments never contain links; markers are read from comments."""

    def __init__(self, path: str, source: str):
        self.path = path
        self.lines = source.replace("\r\n", "\n").split("\n")
        self.refs = []
        self.headings = []
        self.code = []
        self.markers = []
        self.anchors = set()
        self.sections = {}
        self.definitions = {}
        self._occurrences = {}
        self._visible = []
        self._heading_lines = set()
        self._parse_lines()
        self._parse_links()

    def _slug(self, raw: str) -> str:
        base = github_slug(raw)
        slug = base
        while slug in self._occurrences:
            self._occurrences[base] += 1
            slug = f"{base}-{self._occurrences[base]}"
        self._occurrences[slug] = 0
        return slug

    def _parse_lines(self) -> None:
        fence = None
        in_comment = False
        for number, raw in enumerate(self.lines, 1):
            if not in_comment:
                if fence:
                    closing = FENCE_CLOSE.match(raw)
                    if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
                        fence = None
                    self._visible.append("")
                    continue
                opening = FENCE.match(raw)
                if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
                    fence = opening.group(1)
                    self._visible.append("")
                    continue
            visible, spans, comments, in_comment = scan_inline(raw, in_comment)
            self._visible.append(visible)
            for start, end, content in spans:
                ticks = (end - start - len(content)) // 2
                self.code.append((number, start + ticks, content))
            for start, end in comments:
                marker = MARKER.match(raw[start:end])
                if marker:
                    self.markers.append(Marker(number, end, bool(marker.group(1)), marker.group(2), marker.group(3)))
            for tag in HTML_TAG.finditer(visible):
                for attr in HTML_ATTR.finditer(tag.group(0)):
                    value = attr.group(2) if attr.group(2) is not None else (attr.group(3) or "")
                    if attr.group(1).lower() in ("name", "id"):
                        self.anchors.add(value.lower())
                    else:
                        col = tag.start() + attr.start(2 if attr.group(2) is not None else 3)
                        self.refs.append(Ref(number, value, "html", (number, col)))
            quote = BLOCKQUOTE.match(visible)
            cut = quote.end() if quote else 0
            heading = ATX.match(visible[cut:])
            if heading:
                with_code = list(raw)
                for start, end in comments:
                    for k in range(start, end):
                        with_code[k] = " "
                original = ATX.match("".join(with_code)[cut:])
                raw_text = ((original.group(2) if original else heading.group(2)) or "").strip()
                slug = self._slug(raw_text)
                self.anchors.add(slug)
                self.headings.append(Heading(number, len(heading.group(1)), raw_text, slug))
                self._heading_lines.add(number)
                numbered = SECTION_NUMBER.match(heading_text(raw_text))
                if numbered:
                    self.sections.setdefault(numbered.group(1), number)
            definition = REFDEF.match(visible)
            if definition:
                key = label_key(definition.group(1))
                target = definition.group(2)
                self.definitions.setdefault(key, target)
                self.refs.append(Ref(number, target, "definition", (number, definition.start(2))))

    def _blocks(self):
        """Paragraph-like runs of visible lines: (first line number, text)."""
        block, first = [], None
        for number, visible in enumerate(self._visible, 1):
            if not visible.strip() or number in self._heading_lines:
                if block:
                    yield first, "\n".join(block)
                    block, first = [], None
                if number in self._heading_lines:
                    yield number, visible
                continue
            if REFDEF.match(visible):
                if block:
                    block.append("")  # keep line numbers in sync with the source
                continue
            if first is None:
                first = number
            block.append(visible)
        if block:
            yield first, "\n".join(block)

    def _parse_links(self) -> None:
        for first, block in self._blocks():
            used = list(block)

            def add_inline(source, offset):
                for match in LINK.finditer(source):
                    if match.start() > 0 and source[match.start() - 1] == "\\":
                        continue
                    line = first + block.count("\n", 0, offset + match.start())
                    kind = "image" if match.group(1) else "link"
                    start = offset + match.start(3)
                    pos = (first + block.count("\n", 0, start), start - block.rfind("\n", 0, start) - 1)
                    self.refs.append(Ref(line, match.group(3), kind, pos))
                    add_inline(match.group(2), offset + match.start(2))
                    if not offset:
                        for k in range(match.start(), match.end()):
                            if used[k] != "\n":
                                used[k] = " "

            add_inline(block, 0)
            rest = "".join(used)
            for match in FULL_REF.finditer(rest):
                label = match.group(3) or match.group(2)
                target = self.definitions.get(label_key(label))
                if target is not None:
                    line = first + rest.count("\n", 0, match.start())
                    self.refs.append(Ref(line, target, "reference"))
            rest = FULL_REF.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), rest)
            for match in SHORT_REF.finditer(rest):
                label = match.group(2)
                if label.startswith("^"):
                    continue
                target = self.definitions.get(label_key(label))
                if target is not None:
                    line = first + rest.count("\n", 0, match.start())
                    self.refs.append(Ref(line, target, "reference"))

    def section_ranges(self, titles, level: int = 2) -> list:
        """Line ranges (first, last) of level-`level` sections whose heading is in `titles`."""
        ranges = []
        wanted = {t.strip().lower() for t in titles}
        for i, heading in enumerate(self.headings):
            if heading.level != level or heading_text(heading.raw).lower() not in wanted:
                continue
            last = len(self.lines)
            for other in self.headings[i + 1:]:
                if other.level <= heading.level:
                    last = other.line - 1
                    break
            ranges.append((heading.line, last))
        return ranges


# --------------------------------------------------------------------- settings


def repo_path(value, key: str) -> str:
    if not isinstance(value, str):
        raise WardenError(f"{SETTINGS_FILE}: {key} must be a string")
    cleaned = value.strip().strip("/")
    norm = posixpath.normpath(cleaned) if cleaned else ""
    if value.strip().startswith("/") or norm in ("", ".", "..") or norm.startswith("../"):
        raise WardenError(f"{SETTINGS_FILE}: {key} must be a path inside the repository: {value!r}")
    return norm


def string_list(value, key: str) -> list:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise WardenError(f"{SETTINGS_FILE}: {key} must be a list of strings")
    return list(value)


class Settings:
    def __init__(self, data):
        if not isinstance(data, dict):
            raise WardenError(f"{SETTINGS_FILE}: the settings must be a JSON object")
        unknown = sorted(set(data) - set(DEFAULTS))
        if unknown:
            raise WardenError(f"{SETTINGS_FILE}: unknown settings {', '.join(unknown)}")
        merged = dict(DEFAULTS)
        merged.update(data)
        self.docs = repo_path(merged["docs"], "docs")
        self.index = repo_path(merged["index"], "index") if merged["index"] is not None else f"{self.docs}/README.md"
        self.genres = string_list(merged["genres"], "genres")
        self.extra = string_list(merged["extraFolders"], "extraFolders")
        folders = merged["assetFolders"]
        if folders is None:
            folders = [f"{self.docs}/assets"]
        self.asset_folders = [repo_path(f, "assetFolders") for f in string_list(folders, "assetFolders")]
        owners = merged["assetOwners"]
        if not isinstance(owners, dict) or not all(isinstance(v, str) for v in owners.values()):
            raise WardenError(f"{SETTINGS_FILE}: assetOwners must map folders to files")
        self.asset_owners = {repo_path(k, "assetOwners"): repo_path(v, "assetOwners") for k, v in owners.items()}
        self.code_roots = [repo_path(r, "codeRoots") for r in string_list(merged["codeRoots"], "codeRoots")]
        self.exclude = string_list(merged["exclude"], "exclude")
        self.exclude_rx = [glob_to_regex(g) for g in self.exclude]
        generated = string_list(merged["generatedPatterns"], "generatedPatterns")
        self.generated_rx = [glob_to_regex(g) for g in generated]
        self.external_repos = set(string_list(merged["externalRepos"], "externalRepos"))
        for key in ("resolveBareNames", "sectionRefs"):
            if not isinstance(merged[key], bool):
                raise WardenError(f"{SETTINGS_FILE}: {key} must be true or false")
        self.resolve_bare_names = merged["resolveBareNames"]
        self.section_refs = merged["sectionRefs"]
        if not isinstance(merged["reportNamePattern"], str):
            raise WardenError(f"{SETTINGS_FILE}: reportNamePattern must be a string")
        try:
            forbidden = string_list(merged["specHeadingForbidden"], "specHeadingForbidden")
            self.heading_forbidden = [re.compile(p) for p in forbidden]
            self.report_name = re.compile(merged["reportNamePattern"])
        except re.error as exc:
            raise WardenError(f"{SETTINGS_FILE}: bad regular expression: {exc}")
        self.related_headings = string_list(merged["relatedPlansHeadings"], "relatedPlansHeadings")
        self.local_allowed = set(string_list(merged["localResultsAllowedIn"], "localResultsAllowedIn"))
        self.enabled = set(string_list(merged["enabled"], "enabled"))
        unknown_checks = self.enabled - set(CORE_CHECKS)
        if unknown_checks:
            raise WardenError(f"{SETTINGS_FILE}: unknown checks in enabled: {', '.join(sorted(unknown_checks))}")
        self.baseline = repo_path(merged["baseline"], "baseline")
        self.plugins_dir = repo_path(merged["pluginsDir"], "pluginsDir")


# ------------------------------------------------------------------------ checks


@dataclass
class Violation:
    check: str
    file: str
    line: int
    message: str
    hint: str = ""
    key: str = ""

    def ident(self) -> tuple:
        return (self.check, self.file, self.key or self.message)


@dataclass
class Resolved:
    ref: Ref
    joined: str
    real: object
    anchor: str
    trail: list = field(default_factory=list)


ATTR_KEYS = re.compile(r"(?:^|(?<=\s))(src|in|re|json|where|source)=")
LINE_REF = re.compile(
    r"^(?P<path>[^\s:`]+\.[A-Za-z0-9]+):(?P<lines>\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*)"
    r"(?:\s*(?:→|->)\s*(?P<sym>[A-Za-z_][\w.]*))?$"
)
ROOT_PATH = re.compile(r"^[^\s*?<>{}$|\\'\":…]+$")
NUMBER_SPACES = re.compile(r"[\s\u00a0\u2009\u202f]")
PATH_TOKEN = re.compile(r"[^\s\"'`()<>\[\]{},;|*=]+")
QUOTED = re.compile(r"\"([^\"\n]+)\"|'([^'\n]+)'|`([^`\n]+)`|<([^<>\n]+)>|\(([^()\n]+)\)")


def parse_attrs(raw: str) -> dict:
    found = list(ATTR_KEYS.finditer(raw))
    attrs = {}
    for i, match in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(raw)
        attrs[match.group(1)] = raw[match.end():end].strip()
    return attrs


def json_select(data, path: str, where: str = None) -> list:
    tokens = re.findall(r"\[\*\]|\[\d+\]|[^.\[\]]+", path)

    def walk(nodes, toks):
        for tok in toks:
            nxt = []
            for node in nodes:
                if tok == "[*]":
                    if isinstance(node, list):
                        nxt.extend(node)
                elif tok.startswith("["):
                    idx = int(tok[1:-1])
                    if isinstance(node, list) and idx < len(node):
                        nxt.append(node[idx])
                elif isinstance(node, dict) and tok in node:
                    nxt.append(node[tok])
            nodes = nxt
        return nodes

    if not where:
        return walk([data], tokens)
    stars = [i for i, tok in enumerate(tokens) if tok == "[*]"]
    if not stars:
        raise SourceError("where= needs a [*] in the json path")
    match = re.match(r"^([\w.]+)\s*(==|!=)\s*(.+)$", where)
    if not match:
        raise SourceError(f"cannot read where={where}; write field==value or field!=value")
    field_path, op, literal = match.groups()
    try:
        value = json.loads(literal, parse_float=Decimal)
    except ValueError:
        value = literal
    elements = walk([data], tokens[:stars[-1] + 1])
    kept = []
    for element in elements:
        got = walk([element], field_path.split("."))
        actual = got[0] if got else None
        if (actual == value) == (op == "=="):
            kept.append(element)
    return walk(kept, tokens[stars[-1] + 1:])


def as_decimal(value: str):
    cleaned = NUMBER_SPACES.sub("", value)
    if cleaned.count(",") == 1 and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None


def same_value(shown: str, got) -> bool:
    plain = shown.strip().strip("*`_").strip()
    if isinstance(got, bool) or got is None:
        return plain.lower() == json.dumps(got)
    if not isinstance(got, (str, int, float, Decimal)):
        return plain == json.dumps(got, ensure_ascii=False)
    a, b = as_decimal(plain), as_decimal(str(got))
    if a is not None and b is not None:
        return a == b
    return plain == str(got).strip()


def normalise_block(block: str) -> str:
    lines = [line.rstrip() for line in block.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def fingerprint(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8", "surrogateescape")).hexdigest()[:12]


class PluginContext:
    """What a project plugin may use. Reads go through the same snapshot as the checks."""

    def __init__(self, warden: "Warden"):
        self._w = warden
        self.root = warden.root
        self.staged = warden.snap.staged
        self.settings = warden.cfg

    def read_text(self, path: str) -> str:
        return self._w.snap.read_text(self._w.real_file(path))

    def read_json(self, path: str):
        return json.loads(self.read_text(path), parse_float=Decimal)

    def exists(self, path: str) -> bool:
        return self._w.snap.resolve(path) is not None

    def files(self, prefix: str = "") -> list:
        return [p for p in self._w.snap.files() if p.startswith(prefix)]

    def add(self, check: str, file: str, line: int, message: str, hint: str = "", key: str = "") -> None:
        self._w.add(check, file, line, message, hint, key)


class Warden:
    PRODUCERS = (
        ("links", ("links", "local-results", "docs-to-code")),
        ("code-to-docs", ("code-to-docs", "genre")),
        ("docs-to-code", ("docs-to-code",)),
        ("values", ("values",)),
        ("genre", ("genre",)),
        ("reachability", ("reachability",)),
        ("assets", ("assets",)),
    )

    def __init__(self, root: str, staged: bool, settings_path: str = None, plugins: bool = True):
        self.root = root
        self.snap = Snapshot(root, staged)
        self.cfg = Settings(self._load_settings(settings_path))
        self.ignore = IgnoreRules(self.snap)
        self.violations = []
        self.stats = Counter()
        self.unchecked = defaultdict(list)
        self.local_results = []
        self._docs = {}
        self.links = {}
        self._code_hits = None
        self._mentions = None
        self.sources, self.generators, self.plugin_checks = {}, {}, {}
        if plugins:
            self._load_plugins()
        self.ctx = PluginContext(self)

    def close(self) -> None:
        self.ignore.close()

    # ------------------------------------------------------------ setup

    def _load_settings(self, settings_path: str):
        try:
            if settings_path:
                with open(settings_path, encoding="utf-8") as fh:
                    return json.load(fh)
            if SETTINGS_FILE in self.snap.entries:
                return json.loads(self.snap.read_text(SETTINGS_FILE))
        except OSError as exc:
            raise WardenError(f"cannot read settings {settings_path}: {exc.strerror}")
        except ValueError as exc:
            raise WardenError(f"{SETTINGS_FILE}: not valid JSON: {exc}")
        return {}

    def _load_plugins(self) -> None:
        folder = os.path.join(self.root, self.cfg.plugins_dir)
        if not os.path.isdir(folder):
            return
        real = os.path.realpath(folder)
        if not real.startswith(self.snap.root_real + os.sep):
            raise WardenError(f"pluginsDir {self.cfg.plugins_dir} leads outside the repository")
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".py") or name.startswith("_"):
                continue
            module_name = "docs_warden_plugin_" + re.sub(r"[^A-Za-z0-9_]", "_", name[:-3])
            spec = importlib.util.spec_from_file_location(module_name, os.path.join(folder, name))
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            try:
                spec.loader.exec_module(module)
            except Exception as exc:
                raise WardenError(f"plugin {name} failed to load: {exc!r}")
            self.sources.update(getattr(module, "SOURCES", {}))
            self.generators.update(getattr(module, "GENERATORS", {}))
            checks = getattr(module, "CHECKS", {})
            if not isinstance(checks, dict):
                raise WardenError(f"plugin {name}: CHECKS must map check names to functions")
            for check_name in checks:
                if check_name in CORE_CHECKS or check_name == "baseline":
                    raise WardenError(f"plugin {name}: check name {check_name} is taken by the core")
            self.plugin_checks.update(checks)

    # ------------------------------------------------------------ helpers

    def add(self, check, file, line, message, hint="", key="") -> None:
        self.violations.append(Violation(check, file, line, message, hint, key))

    @staticmethod
    def inside(path: str, folder: str) -> bool:
        return bool(folder) and (path == folder or path.startswith(folder + "/"))

    def genre(self, path: str):
        """None outside docs/, "" for documents not yet in a genre folder."""
        if not self.inside(path, self.cfg.docs):
            return None
        rest = path[len(self.cfg.docs) + 1:]
        if "/" not in rest:
            return ""
        first = rest.split("/", 1)[0]
        return first if first in self.cfg.genres or first in self.cfg.extra else ""

    def in_attic(self, path: str) -> bool:
        return self.inside(path, f"{self.cfg.docs}/attic")

    def in_assets(self, path: str) -> bool:
        return any(self.inside(path, folder) for folder in self.cfg.asset_folders)

    def excluded(self, path: str) -> bool:
        return any(rx.match(path) for rx in self.cfg.exclude_rx)

    def code_contracts(self, path: str) -> bool:
        """Documents whose references into code must hold."""
        return self.genre(path) not in NO_CODE_CONTRACT and not self.in_attic(path)

    def md_files(self) -> list:
        return [p for p in self.snap.files() if p.endswith(".md") and not self.excluded(p)]

    def doc(self, path: str) -> MdDoc:
        if path not in self._docs:
            self._docs[path] = MdDoc(path, self.snap.read_text(path))
        return self._docs[path]

    def real_file(self, path: str) -> str:
        real = self.snap.resolve(path)
        if real is None or not self.snap.is_file(real):
            raise SourceError(f"source file does not exist: {path}")
        return real

    def own_excludes(self) -> list:
        """Files that describe the checks rather than being checked: the linter itself,
        its settings and its baseline, and whatever the settings exclude."""
        specs = [f":(exclude){SETTINGS_FILE}", f":(exclude){self.cfg.baseline}"]
        own = os.path.relpath(os.path.realpath(__file__), self.snap.root_real)
        if not own.startswith(".."):
            specs.append(f":(exclude){own.replace(os.sep, '/')}")
        return specs + [f":(glob,exclude){glob}" for glob in self.cfg.exclude]

    def suggest(self, path: str) -> str:
        same = self.snap.by_name(posixpath.basename(path))
        if same:
            return "a file with this name exists: " + ", ".join(same[:3])
        return ""

    def anchor_hint(self, doc: MdDoc, anchor: str) -> str:
        number = re.match(r"^(\d+(?:-\d+)*)-", anchor)
        if number:
            same = sorted(a for a in doc.anchors if a.startswith(number.group(0)))
            if len(same) == 1:
                return f"did you mean #{same[0]}?"
        close = difflib.get_close_matches(anchor, sorted(doc.anchors), n=1, cutoff=0.5)
        return f"did you mean #{close[0]}?" if close else f"no such heading in {doc.path}"

    # ------------------------------------------------------------ link pass

    def collect_links(self) -> None:
        """Resolve every link of every Markdown file once; several checks use the result."""
        files = [p for p in self.md_files() if not self.in_attic(p)]
        self.snap.read_many(files)
        for path in files:
            resolved = []
            for ref in self.doc(path).refs:
                target = unescape_target(ref.target)
                if not target or EXTERNAL.match(target):
                    continue
                raw_path, _, anchor = target.partition("#")
                raw_path = unquote(raw_path.split("?", 1)[0])
                anchor = unquote(anchor)
                if not raw_path:
                    resolved.append(Resolved(ref, path, path, anchor))
                    continue
                base = "" if raw_path.startswith("/") else posixpath.dirname(path)
                joined = posixpath.join(base, raw_path.lstrip("/"))
                trail = []
                real = self.snap.resolve(joined, trail)
                if real is None:
                    joined = self.snap.follow(joined) or posixpath.normpath(joined)
                resolved.append(Resolved(ref, joined, real, anchor, trail))
            self.links[path] = resolved

    # ------------------------------------------------------------ links

    def check_links(self) -> None:
        self.ignore.check(r.joined for links in self.links.values() for r in links if r.real is None)
        for path, resolved in self.links.items():
            for item in resolved:
                self.stats["links"] += 1
                shown = item.ref.target
                line = item.ref.line
                if item.real is None:
                    if self.snap.in_submodule(item.joined):
                        self.unchecked["links into submodules"].append(f"{path}:{line}")
                    elif self.ignore.ignored(item.joined):
                        if self.genre(path) in self.cfg.local_allowed:
                            self.local_results.append(f"{path}:{line} → {shown}")
                        else:
                            allowed = ", ".join(sorted(self.cfg.local_allowed)) or "no"
                            self.add("local-results", path, line,
                                     f"link to a local file that git does not keep: {shown}",
                                     f"local results may be linked only from {allowed} documents", shown)
                    elif not self.code_contracts(path) and not self.inside(item.joined, self.cfg.docs):
                        self.unchecked["code links in reports, research and plans"].append(f"{path}:{line}")
                    else:
                        self.add("links", path, line, f"broken link: {shown}", self.suggest(item.joined), shown)
                    continue
                if not item.anchor or item.real == "" or item.real in self.snap.dirs:
                    continue
                if item.real.endswith(".md") and self.snap.is_file(item.real):
                    target = self.doc(item.real)
                    if item.anchor.lower() not in target.anchors:
                        self.add("links", path, line, f"no heading #{item.anchor} in {item.real}",
                                 self.anchor_hint(target, item.anchor.lower()), shown)
                elif LINE_ANCHOR.match(item.anchor) and self.code_contracts(path):
                    self.add("docs-to-code", path, line, f"line link without a symbol: {shown}",
                             "write `path:line → Symbol` so the reference can be checked", shown)

    # ------------------------------------------------------------ code-to-docs

    def code_ref_hits(self) -> list:
        pathspecs = (self.cfg.code_roots or ["."]) + [f":(exclude){self.cfg.docs}", ":(exclude)*.md"]
        pathspecs += self.own_excludes()
        pattern = re.escape(self.cfg.docs) + r"/[^[:space:]]*\.md"
        return self.snap.grep(["-E", "-e", pattern], pathspecs)

    def code_ref_pattern(self):
        docs = re.escape(self.cfg.docs)
        stop = r"\s\"'`()<>\[\]{},;|*"
        return re.compile(
            rf"(?<![\w./-])(?:\.\./|/)*({docs}/(?:[^{stop}/]+/)*[^{stop}/]+\.md)(?![\w-]|\.\w)"
            rf"(#[^{stop}]*)?(?:\s*,?\s*§\s*(\d+(?:\.\d+)*))?"
        )

    def check_code_to_docs(self) -> None:
        finder = self.code_ref_pattern()
        hits = self._code_hits.result() if self._code_hits else self.code_ref_hits()
        for file, line, content in hits:
            for match in finder.finditer(content):
                self.stats["references from code"] += 1
                doc_path, anchor, section = match.group(1), match.group(2), match.group(3)
                shown = match.group(0).lstrip("./")
                real = self.snap.resolve(doc_path)
                if real is None or not self.snap.is_file(real):
                    self.add("code-to-docs", file, line, f"reference to a missing document: {doc_path}",
                             self.suggest(doc_path), shown)
                    continue
                if self.in_attic(real):
                    self.add("genre", file, line, f"code refers to a document in the attic: {doc_path}",
                             "the attic is not maintained; refer to a current document", shown)
                target = self.doc(real)
                if anchor:
                    name = unquote(anchor[1:]).rstrip(".:").lower()
                    if name and name not in target.anchors:
                        self.add("code-to-docs", file, line, f"no heading #{name} in {doc_path}",
                                 self.anchor_hint(target, name), shown)
                if section:
                    if not self.cfg.section_refs:
                        self.add("code-to-docs", file, line, f"section number reference: {shown}",
                                 "refer to a heading anchor instead: the document path, then #heading", shown)
                    elif section not in target.sections:
                        self.add("code-to-docs", file, line, f"no section {section} in {doc_path}",
                                 "the section was renumbered or removed", shown)

    # ------------------------------------------------------------ docs-to-code

    def check_docs_to_code(self) -> None:
        line_refs, paths = [], []
        for path in self.md_files():
            if not self.code_contracts(path):
                continue
            for line, _col, content in self.doc(path).code:
                content = content.strip()
                if content.startswith("./"):
                    content = content[2:]
                match = LINE_REF.match(content)
                if match:
                    line_refs.append((path, line, content, match))
                elif self.is_root_path(content):
                    paths.append((path, line, content))
        targets = []
        for _p, _l, _c, match in line_refs:
            real = self.snap.resolve(match.group("path"))
            if real:
                targets.append(real)
        self.snap.read_many(targets)
        for path, line, content, match in line_refs:
            self.check_line_ref(path, line, content, match)
        self.ignore.check(self.snap.follow(c.partition("#")[0].rstrip("/")) or c for _p, _l, c in paths)
        for path, line, content in paths:
            self.check_root_path(path, line, content)

    def is_root_path(self, content: str) -> bool:
        if "://" in content or "/" not in content or not ROOT_PATH.match(content):
            return False
        return content.split("/", 1)[0] in self.snap.roots

    def check_root_path(self, path: str, line: int, content: str) -> None:
        target, _, anchor = content.partition("#")
        target = target.rstrip("/")
        self.stats["paths in documents"] += 1
        real = self.snap.resolve(target)
        if real is None:
            followed = self.snap.follow(target) or target
            if self.snap.in_submodule(followed) or self.ignore.ignored(followed):
                self.unchecked["paths to local or submodule files"].append(f"{path}:{line} {content}")
            else:
                self.add("docs-to-code", path, line, f"path does not exist: {content}", self.suggest(target), content)
            return
        if anchor and real.endswith(".md") and self.snap.is_file(real):
            doc = self.doc(real)
            if anchor.lower() not in doc.anchors:
                self.add("docs-to-code", path, line, f"no heading #{anchor} in {real}",
                         self.anchor_hint(doc, anchor.lower()), content)

    def check_line_ref(self, path: str, line: int, content: str, match) -> None:
        file_path, ranges, symbol = match.group("path"), match.group("lines"), match.group("sym")
        first = file_path.split("/", 1)[0]
        if first in self.cfg.external_repos:
            self.unchecked["references to other repositories"].append(f"{path}:{line} {content}")
            return
        if "/" in file_path:
            real = self.snap.resolve(file_path)
        elif self.cfg.resolve_bare_names:
            found = self.snap.by_name(file_path)
            if len(found) > 1:
                self.add("docs-to-code", path, line, f"ambiguous file name in {content}",
                         "several files have this name: " + ", ".join(found[:4]), content)
                return
            if not found and not symbol:
                return  # a host:port or a version, not a file
            real = found[0] if found else None
        else:
            return
        self.stats["line references"] += 1
        if real is None or not self.snap.is_file(real):
            self.add("docs-to-code", path, line, f"line reference to a missing file: {content}",
                     self.suggest(file_path), content)
            return
        if not symbol:
            self.add("docs-to-code", path, line, f"line reference without a symbol: {content}",
                     "write `path:line → Symbol`; line numbers drift silently", content)
            return
        source = self.snap.read_text(real).split("\n")
        if source and source[-1] == "":
            source.pop()
        word = re.compile(r"(?<![\w])" + re.escape(symbol) + r"(?![\w])")
        for piece in ranges.split(","):
            low_text, _, high_text = piece.partition("-")
            low, high = int(low_text), int(high_text or low_text)
            if low < 1 or high < low or high > len(source):
                self.add("docs-to-code", path, line, f"line {piece} does not exist in {real} ({len(source)} lines)",
                         "fix the line numbers", content)
                continue
            window = source[max(0, low - 4):high + 3]
            if any(word.search(text_line) for text_line in window):
                continue
            now = [str(i) for i, text_line in enumerate(source, 1) if word.search(text_line)]
            hint = f"{symbol} now stands at line {', '.join(now[:5])}" if now else f"{symbol} is not in {real} any more"
            self.add("docs-to-code", path, line, f"line {piece} of {real} no longer holds {symbol}", hint, content)

    # ------------------------------------------------------------ values

    def check_values(self) -> None:
        for path in self.md_files():
            if self.in_attic(path):
                continue
            doc = self.doc(path)
            for marker in doc.markers:
                if marker.closing:
                    continue
                self.stats["value markers"] += 1
                try:
                    if marker.kind == "lint:list":
                        self.check_list(doc, marker)
                    elif marker.kind == "lint:value":
                        self.check_value(doc, marker)
                    else:
                        self.check_generated(doc, marker)
                except SourceError as exc:
                    self.add("values", doc.path, marker.line, str(exc), "", f"{marker.kind} {marker.attrs} | {exc}")

    def source(self, attrs: dict):
        if "source" in attrs:
            name = attrs["source"]
            if name not in self.sources:
                raise SourceError(f"no source named {name} in the project plugins")
            try:
                return self.sources[name](self.ctx)
            except SourceError:
                raise
            except Exception as exc:
                raise WardenError(f"plugin source {name} failed: {exc!r}")
        if "json" in attrs:
            file_path, _, json_path = attrs["json"].partition(":")
            real = self.real_file(file_path)
            try:
                data = json.loads(self.snap.read_text(real), parse_float=Decimal)
            except ValueError as exc:
                raise SourceError(f"{file_path} is not valid JSON: {exc}")
            return json_select(data, json_path, attrs.get("where"))
        if "src" in attrs and "re" in attrs:
            real = self.real_file(attrs["src"])
            try:
                rx = re.compile(attrs["re"], re.M)
            except re.error as exc:
                raise SourceError(f"re= does not compile: {exc}")
            if rx.groups != 1:
                raise SourceError("re= must have exactly one group")
            body = self.snap.read_text(real)
            if attrs.get("in"):
                try:
                    region = re.compile(attrs["in"], re.S | re.M)
                except re.error as exc:
                    raise SourceError(f"in= does not compile: {exc}")
                found = region.search(body)
                if not found:
                    raise SourceError(f"in= matches nothing in {attrs['src']}")
                body = found.group(1 if region.groups else 0)
            return rx.findall(body)
        raise SourceError("marker needs src= and re=, json=, or source=")

    def check_list(self, doc: MdDoc, marker: Marker) -> None:
        expected = self.source(parse_attrs(marker.attrs))
        if not isinstance(expected, (list, tuple)):
            raise SourceError("the source of a list must return a list; add [*] to a json path")
        expected = [str(v) for v in expected]
        if not expected:
            raise SourceError("the source returned no names")
        names = []
        for raw in doc.lines[marker.line:]:
            if not raw.strip():
                break
            _visible, spans, _comments, _open = scan_inline(raw, False)
            for _s, _e, content in spans:
                token = re.split(r"[\s(]", content.strip(), maxsplit=1)[0]
                if token:
                    names.append(token)
        if not names:
            raise SourceError("no names in backticks under the marker")
        in_doc, in_source = Counter(names), Counter(expected)
        missing = sorted(set(in_source) - set(in_doc))
        extra = sorted(set(in_doc) - set(in_source))
        doubled = sorted(n for n, c in in_doc.items() if c > 1)
        source_doubled = sorted(n for n, c in in_source.items() if c > 1)
        if missing or extra or doubled or source_doubled:
            details = []
            if missing:
                details.append("missing in the document: " + ", ".join(missing))
            if extra:
                details.append("not in the source: " + ", ".join(extra))
            if doubled:
                details.append("listed twice: " + ", ".join(doubled))
            if source_doubled:
                details.append("twice in the source: " + ", ".join(source_doubled))
            self.add("values", doc.path, marker.line, "list differs from its source", "; ".join(details),
                     f"lint:list {marker.attrs} | " + "; ".join(details))

    def check_value(self, doc: MdDoc, marker: Marker) -> None:
        raw = doc.lines[marker.line - 1]
        closing = re.search(r"<!--\s*/lint:value\s*-->", raw[marker.end:])
        if not closing:
            raise SourceError("lint:value needs <!-- /lint:value --> after the value on the same line")
        shown = raw[marker.end:marker.end + closing.start()].strip()
        got = self.source(parse_attrs(marker.attrs))
        if isinstance(got, (list, tuple)):
            if len(got) != 1:
                raise SourceError(f"the source of a value returned {len(got)} values")
            got = got[0]
        if not same_value(shown, got):
            shown_got = json.dumps(got) if isinstance(got, bool) or got is None else str(got)
            self.add("values", doc.path, marker.line, f"value {shown} differs from its source: {shown_got}",
                     "update the value or the source", f"lint:value {marker.attrs} | {shown} != {shown_got}")

    def block_end(self, doc: MdDoc, marker: Marker) -> int:
        for other in doc.markers:
            if other.line > marker.line and other.closing and other.kind == marker.kind:
                return other.line
        raise SourceError(f"<!-- {marker.kind} --> has no closing <!-- /{marker.kind} -->")

    def render(self, name: str) -> str:
        if name not in self.generators:
            raise SourceError(f"no generator named {name} in the project plugins")
        try:
            rendered = self.generators[name](self.ctx)
        except SourceError:
            raise
        except Exception as exc:
            raise WardenError(f"plugin generator {name} failed: {exc!r}")
        if not isinstance(rendered, str):
            raise WardenError(f"plugin generator {name} must return text")
        return rendered

    def check_generated(self, doc: MdDoc, marker: Marker) -> None:
        end = self.block_end(doc, marker)
        name = marker.kind.split(":", 1)[1]
        current = normalise_block("\n".join(doc.lines[marker.line:end - 1]))
        if current != normalise_block(self.render(name)):
            self.add("values", doc.path, marker.line, f"generated block {name} is out of date",
                     "run warden.py generate", f"{marker.kind} | {fingerprint(current)}")

    # ------------------------------------------------------------ genre

    def check_genre(self) -> None:
        known = set(self.cfg.genres) | set(self.cfg.extra)
        for path in self.md_files():
            genre = self.genre(path)
            if genre == "" and "/" in path[len(self.cfg.docs) + 1:] and not self.in_assets(path):
                folder = path[len(self.cfg.docs) + 1:].split("/", 1)[0]
                if folder not in known:
                    self.add("genre", path, 1, f"folder {folder}/ is not a genre",
                             "move the document into a genre folder, or add the folder to extraFolders", folder)
            if genre == "spec":
                for heading in self.doc(path).headings:
                    shown = heading_text(heading.raw)
                    for rx in self.cfg.heading_forbidden:
                        if rx.search(shown):
                            self.add("genre", path, heading.line, f"spec heading names an event: {shown}",
                                     "name the subject; dates and milestones belong to reports", shown)
                            break
            if genre == "reports":
                name = posixpath.basename(path)
                if name != "README.md" and not self.cfg.report_name.search(name):
                    self.add("genre", path, 1, f"report name does not start with a date: {name}",
                             "name reports YYYY-MM-DD-topic.md", name)
            if path not in self.links:
                continue
            related = self.doc(path).section_ranges(self.cfg.related_headings) if genre == "spec" else []
            for item in self.links[path]:
                if item.ref.kind == "definition" or item.real is None or item.real == "":
                    continue
                if self.in_attic(item.real):
                    self.add("genre", path, item.ref.line, f"link into the attic: {item.ref.target}",
                             "the attic is not maintained; nothing outside it links to it", item.ref.target)
                elif genre == "spec" and self.genre(item.real) == "plans":
                    if not any(first <= item.ref.line <= last for first, last in related):
                        titles = " or ".join(f"## {t}" for t in self.cfg.related_headings)
                        self.add("genre", path, item.ref.line, f"spec links to a plan: {item.ref.target}",
                                 f"a rule must not rest on unbuilt work; list plans under {titles}",
                                 item.ref.target)

    # ------------------------------------------------------------ reachability

    def check_reachability(self) -> None:
        index = self.cfg.index
        documents = {
            p for p in self.md_files()
            if self.inside(p, self.cfg.docs) and not self.in_attic(p) and not self.in_assets(p)
        }
        if not self.snap.is_file(index):
            self.add("reachability", index, 1, "the documentation index does not exist", "create it", index)
            return
        seen, queue = {index}, [index]
        while queue:
            current = queue.pop()
            for item in self.links.get(current, []):
                if item.ref.kind == "definition" or not item.real:
                    continue
                real = item.real
                if real in self.snap.dirs and self.snap.is_file(f"{real}/README.md"):
                    real = f"{real}/README.md"
                if real.endswith(".md") and real not in seen and self.snap.is_file(real):
                    seen.add(real)
                    if posixpath.basename(real) == "README.md":
                        queue.append(real)
        for path in sorted(documents - seen):
            folder = posixpath.dirname(path)
            if posixpath.basename(path) == "README.md":
                folder = posixpath.dirname(folder)
            while folder and folder != self.cfg.docs and not self.snap.is_file(f"{folder}/README.md"):
                folder = posixpath.dirname(folder)
            parent = f"{folder}/README.md" if folder and folder != self.cfg.docs else index
            self.add("reachability", path, 1, "not reachable from the index",
                     f"list it in {parent}, and make sure that index is linked from above", path)

    # ------------------------------------------------------------ assets

    def asset_entries(self) -> set:
        return {
            p for p, mode in self.snap.entries.items()
            if mode != GITLINK and self.in_assets(p) and not p.endswith(".md") and not self.excluded(p)
        }

    def used_assets(self, assets: set) -> set:
        used, queue = set(), []

        def mark(path):
            if path in assets and path not in used:
                used.add(path)
                queue.append(path)

        def mark_dir(folder):
            for asset in assets:
                if self.inside(asset, folder):
                    mark(asset)

        for folder, owner in sorted(self.cfg.asset_owners.items()):
            if self.snap.resolve(owner) is None:
                self.add("assets", folder, 1, f"owner {owner} of {folder} does not exist",
                         "delete the folder or declare its new owner", owner)
            else:
                mark_dir(folder)
        for path, resolved in self.links.items():
            for item in resolved:
                if item.ref.kind == "definition":
                    continue
                for link in item.trail:
                    mark(link)
                if item.real in assets:
                    mark(item.real)
                elif item.real and item.real in self.snap.dirs and self.in_assets(item.real) \
                        and item.real not in self.cfg.asset_folders:
                    mark_dir(item.real)
        targets = {}
        for path, mode in self.snap.entries.items():
            if mode == SYMLINK and not self.in_attic(path):
                trail = []
                real = self.snap.resolve(path, trail)
                targets[path] = (real, trail)
        for path, (real, trail) in targets.items():
            if path not in assets:
                for link in trail[1:]:
                    mark(link)
                if real in assets:
                    mark(real)
                elif real and real in self.snap.dirs:
                    mark_dir(real)
        mentions = self._mentions.result() if self._mentions else self.asset_mentions(assets)
        for referrer, found in mentions.items():
            if referrer not in assets:
                for asset in found:
                    mark(asset)
        # A used asset makes used whatever it points to or mentions in turn.
        while queue:
            current = queue.pop()
            if current in targets:
                real, trail = targets[current]
                for link in trail[1:]:
                    mark(link)
                if real in assets:
                    mark(real)
                elif real and real in self.snap.dirs:
                    mark_dir(real)
            for asset in mentions.get(current, ()):
                mark(asset)
        return used

    def asset_mentions(self, assets: set) -> dict:
        """Which file mentions which asset by path. Referrers in the attic do not count.

        One `git grep` for fixed strings picks the lines that mention an asset
        extension, an extensionless asset name or an asset folder. Path-like tokens
        and quoted strings on those lines are then matched: the last two path
        components name an asset or a folder anywhere, a bare file name counts only
        from a file in the same folder. Folder mentions count only from code,
        scripts and configuration, not from documents.
        """
        by_suffix, by_name, folder_suffix = defaultdict(set), defaultdict(set), defaultdict(set)
        under = defaultdict(list)
        extensions, bare_names = set(), set()
        for asset in assets:
            parts = asset.split("/")
            name = parts[-1]
            by_name[name].add(asset)
            stem, dot, ext = name.rpartition(".")
            if dot and stem:
                extensions.add(ext)
            else:
                bare_names.add(name)
            if len(parts) >= 2:
                by_suffix["/".join(parts[-2:])].add(asset)
            for i in range(2, len(parts)):
                folder = "/".join(parts[:i])
                if self.in_assets(folder) and folder not in self.cfg.asset_folders:
                    suffix = "/".join(parts[i - 2:i])
                    folder_suffix[suffix].add(folder)
                    under[folder].append(asset)
        mentions = defaultdict(set)
        if not assets:
            return mentions
        # One short extended regular expression: git grep slows down sharply with many
        # patterns, above all on the index. It selects lines that mention an asset
        # extension, an extensionless asset name or an asset folder; Python does the rest.
        alternatives = []
        if extensions:
            alternatives.append(r"\.(" + "|".join(sorted(ere_escape(e) for e in extensions)) + r")([^A-Za-z0-9_]|$)")
        alternatives += [ere_escape(n) for n in sorted(bare_names)]
        alternatives += sorted({ere_escape(posixpath.basename(f)) + "/" for f in self.cfg.asset_folders})
        pathspecs = [".", f":(exclude){self.cfg.docs}/attic"] + self.own_excludes()
        hits = self.snap.grep(["-E", "-e", "|".join(alternatives)], pathspecs)
        for referrer, _line, content in hits:
            folder_of_referrer = posixpath.dirname(referrer)
            is_document = referrer.endswith(".md")
            candidates = PATH_TOKEN.findall(content)
            for quoted in QUOTED.finditer(content):
                candidates.append(next(g for g in quoted.groups() if g is not None))
            for candidate in candidates:
                candidate = unquote(candidate.split("#", 1)[0].split("?", 1)[0]).strip().rstrip(".,:;")
                comps = [c for c in candidate.split("/") if c not in ("", ".")]
                if not comps:
                    continue
                found = set()
                if len(comps) >= 2:
                    suffix = comps[-2] + "/" + comps[-1]
                    found |= by_suffix.get(suffix, set())
                    if not is_document:
                        for folder in folder_suffix.get(suffix, ()):
                            found.update(under[folder])
                for asset in by_name.get(comps[-1], ()):
                    if posixpath.dirname(asset) == folder_of_referrer:
                        found.add(asset)
                found.discard(referrer)
                if found:
                    mentions[referrer] |= found
        return mentions

    def unused_assets(self) -> list:
        assets = self.asset_entries()
        self.stats["assets"] += len(assets)
        if not assets:
            return []
        return sorted(assets - self.used_assets(assets))

    def check_assets(self) -> None:
        for asset in self.unused_assets():
            self.add("assets", asset, 1, "asset is not used by any document, code or owner",
                     "delete it (warden.py assets --delete), link it, or move it to the attic with its document",
                     asset)

    # ------------------------------------------------------------ run

    def run(self, checks) -> None:
        """Run what the requested checks need, then keep only their violations."""
        checks = set(checks)
        needed = {name for name, out in self.PRODUCERS if checks & set(out)}
        table = {
            "links": self.check_links,
            "code-to-docs": self.check_code_to_docs,
            "docs-to-code": self.check_docs_to_code,
            "values": self.check_values,
            "genre": self.check_genre,
            "reachability": self.check_reachability,
            "assets": self.check_assets,
        }
        with ThreadPoolExecutor(max_workers=2) as pool:
            # The two git greps are the slow part; they run while Markdown is parsed.
            if "code-to-docs" in needed:
                self._code_hits = pool.submit(self.code_ref_hits)
            if "assets" in needed:
                self._mentions = pool.submit(self.asset_mentions, self.asset_entries())
            self.collect_links()
            for name, _out in self.PRODUCERS:
                if name in needed:
                    table[name]()
        for name, plugin_check in sorted(self.plugin_checks.items()):
            try:
                plugin_check(self.ctx)
            except Exception as exc:
                raise WardenError(f"plugin check {name} failed: {exc!r}")
        self.stats["documents"] = len([p for p in self.md_files() if self.inside(p, self.cfg.docs)])
        allowed = checks | set(self.plugin_checks)
        self.violations = [v for v in self.violations if v.check in allowed]


# ---------------------------------------------------------------------- baseline


def baseline_counts(raw: str, where: str) -> Counter:
    counts = Counter()
    if not raw.strip():
        return counts
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise WardenError(f"{where} is not valid JSON: {exc}")
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise WardenError(f"{where}: expected an object with a list of entries")
    for entry in entries:
        if not isinstance(entry, dict) or not all(isinstance(entry.get(k), str) for k in ("check", "file", "key")):
            raise WardenError(f"{where}: every entry needs check, file and key")
        count = entry.get("count", 1)
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            raise WardenError(f"{where}: count must be a positive whole number")
        counts[(entry["check"], entry["file"], entry["key"])] += count
    return counts


def baseline_text(counts: Counter) -> str:
    entries = [
        {"check": c, "file": f, "key": k, "count": n}
        for (c, f, k), n in sorted(counts.items())
        if n > 0
    ]
    data = {"version": 1, "entries": entries}
    rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    try:
        rendered.encode("utf-8")
    except UnicodeEncodeError:
        rendered = json.dumps(data, ensure_ascii=True, indent=2) + "\n"  # paths that are not UTF-8
    return rendered


def tree_baseline(root: str, rev: str, path: str) -> Counter:
    raw = run_git(root, ["show", f"{rev}:{path}"], ok=(0, 128))
    return baseline_counts(text(raw), f"{rev}:{path}") if raw else Counter()


def apply_baseline(warden: Warden, checks: set) -> list:
    """Violations not covered by the baseline, plus stale and grown baseline entries."""
    path = warden.cfg.baseline
    base = baseline_counts(warden.snap.read_text(path), path) if warden.snap.is_file(path) else Counter()
    known = set(checks) | set(warden.plugin_checks)
    remaining = Counter({k: n for k, n in base.items() if k[0] in known})
    errors = []
    for violation in warden.violations:
        ident = violation.ident()
        if remaining[ident] > 0:
            remaining[ident] -= 1
        else:
            errors.append(violation)
    for (check, file, key), count in sorted(remaining.items()):
        if count > 0:
            errors.append(Violation(
                "baseline", path, 1, f"baseline entry no longer matches: [{check}] {file}: {key}",
                "the violation is gone; run warden.py --accept-baseline to record the improvement",
                f"{check}\t{file}\t{key}"))
    if warden.snap.staged and os.environ.get(ADOPTING_ENV) != "1":
        allowed = tree_baseline(warden.root, "HEAD", path)
        merging = run_git(warden.root, ["rev-parse", "-q", "--verify", "MERGE_HEAD"], ok=(0, 1)).strip()
        if merging:
            for ident, count in tree_baseline(warden.root, "MERGE_HEAD", path).items():
                allowed[ident] = max(allowed[ident], count)
        for ident, count in sorted(base.items()):
            if count > allowed.get(ident, 0):
                check, file, key = ident
                errors.append(Violation(
                    "baseline", path, 1, f"baseline grew: [{check}] {file}: {key}",
                    f"the baseline may only shrink; while adopting the rules, commit with {ADOPTING_ENV}=1",
                    f"grew\t{check}\t{file}\t{key}"))
    return errors


# ------------------------------------------------------------------------ files


def safe_target(root: str, path: str) -> str:
    """The absolute path to write `path` to, refusing anything that leaves the repository."""
    full = os.path.join(root, path)
    real_root = os.path.realpath(root)
    real_parent = os.path.realpath(os.path.dirname(full))
    if not (real_parent == real_root or real_parent.startswith(real_root + os.sep)):
        raise WardenError(f"refusing to write {path}: it leads outside the repository")
    if os.path.islink(full):
        raise WardenError(f"refusing to write {path}: it is a symbolic link")
    return full


def write_atomic(root: str, path: str, data: bytes) -> None:
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
    full = safe_target(root, path)
    fd, temp = tempfile.mkstemp(dir=os.path.dirname(full) or ".", prefix=".docs-warden-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if os.path.exists(full):
            os.chmod(temp, os.stat(full).st_mode & 0o777)
        else:
            os.chmod(temp, 0o644)
        os.replace(temp, full)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


# -------------------------------------------------------------------- rename map


def map_path(value) -> str:
    if isinstance(value, str):
        path = value.rstrip("/")
        if ("\0" not in path and "\\" not in path and not re.match(r"^[A-Za-z]:", path)
                and all(part.lower() not in ("", ".", "..", ".git") for part in path.split("/"))):
            return path
    raise WardenError(f"rename-map: expected a path inside the repository, got {value!r}")


def map_anchor(value) -> tuple:
    if isinstance(value, str):
        path, _, name = value.partition("#")
        if path.endswith(".md") and name and "#" not in name:
            return map_path(path), name
    raise WardenError(f"rename-map: expected path.md#anchor, got {value!r}")


class RenameMap:
    """Plan all moves and edits against the original working tree before changing it."""

    def __init__(self, warden: Warden, filename: str):
        self.warden = warden
        self.snap = warden.snap
        self.root = warden.root
        self.generated = set()
        self.moves = {}
        self.paths = {}  # includes directories for links to a folder
        self.anchors = {}
        self.edits = {}
        self.keys = {}  # literal targets used as baseline keys, relative to their original file
        self.tracked = {text(p) for p in run_git(self.root, ["ls-files", "-z"]).split(b"\0") if p}
        if run_git(self.root, ["ls-files", "--unmerged", "-z"]):
            raise WardenError("rename-map: resolve merge conflicts first")
        if not os.path.exists(filename):
            filename = os.path.join(self.root, filename)
        self.map_file = self.snap.inside(os.path.realpath(filename))
        try:
            with open(filename, encoding="utf-8-sig") as fh:
                data = json.load(fh)
        except (ValueError, OSError) as exc:
            raise WardenError(f"cannot read rename map {filename}: {exc}")
        if not isinstance(data, dict) or not isinstance(data.get("anchors", {}), dict):
            raise WardenError("rename-map: the map and its anchors must be JSON objects")
        for old, new in data.pop("anchors", {}).items():
            path, anchor = map_anchor(old)
            self.anchors[path, anchor.lower()] = map_anchor(new)
        rules = {map_path(old): map_path(new) for old, new in data.items()}
        for old in rules:
            if old not in self.snap.entries and old not in self.snap.dirs:
                raise WardenError(f"rename-map: source does not exist: {old}")
        for path, mode in sorted(self.snap.entries.items()):
            if self.skip(path):
                continue
            prefix = path
            while prefix and prefix not in rules:
                prefix = posixpath.dirname(prefix)
            if not prefix:
                continue
            dest = rules[prefix] + path[len(prefix):]
            if path == dest or self.is_generated(path):
                continue
            if mode == GITLINK:
                raise WardenError(f"rename-map: cannot move submodule {path}")
            self.moves[path] = dest
            self.paths[path] = dest
            while path != prefix:
                path, dest = posixpath.dirname(path), posixpath.dirname(dest)
                self.paths[path] = dest
        self.validate_moves()

    def skip(self, path: str) -> bool:
        return self.warden.excluded(path) or self.warden.in_attic(path)

    def is_generated(self, path: str) -> bool:
        if any(rx.match(path) for rx in self.warden.cfg.generated_rx):
            self.generated.add(path)
            return True
        return False

    def validate_moves(self) -> None:
        destinations = set(self.moves.values())
        if len(destinations) != len(self.moves):
            raise WardenError("rename-map: multiple sources have the same destination")
        for old, new in self.moves.items():
            if new in self.tracked or os.path.lexists(os.path.join(self.root, new)):
                raise WardenError(f"rename-map: destination already exists: {new}")
            self.validate_parents(old, destinations)
            self.validate_parents(new, destinations)

    def validate_parents(self, name: str, destinations=()) -> None:
        parent = posixpath.dirname(name)
        while parent:
            full = os.path.join(self.root, parent)
            if (parent in destinations or parent in self.tracked or os.path.islink(full)
                    or (os.path.lexists(full) and not os.path.isdir(full))):
                raise WardenError(f"rename-map: unsafe parent {parent} for {name}")
            parent = posixpath.dirname(parent)

    def target(self, path: str, fragment: str) -> tuple:
        if fragment:
            moved = self.anchors.get((path, unquote(fragment[1:]).lower()))
            if moved:
                return moved[0], "#" + moved[1]
        return self.paths.get(path, path), fragment

    def local_path(self, base: str, path: str) -> str:
        joined = posixpath.join(base, path) if not path.startswith("/") else path.lstrip("/")
        # Follow directory links before interpreting "..", but keep a reference
        # to a symlink itself. Its own target is updated separately.
        parent, name = posixpath.split(joined.rstrip("/"))
        resolved = self.snap.follow(parent)
        return posixpath.normpath(posixpath.join(parent if resolved is None else resolved, name))

    def link(self, source: str, shown: str) -> str:
        target = unescape_target(shown)
        if not target or EXTERNAL.match(target):
            return shown
        url, hash_mark, anchor = target.partition("#")
        raw, question, query = url.partition("?")
        path = unquote(raw)
        base = posixpath.dirname(source)
        absolute = path.startswith("/")
        old = self.local_path(base, path) if path else source
        new, fragment = self.target(old, hash_mark + anchor)
        new_source = self.paths.get(source, source)
        new_base = posixpath.dirname(new_source)
        if new == old and fragment == hash_mark + anchor and (not path or absolute or base == new_base):
            return shown
        if not path and new == new_source:
            relative = ""
        elif absolute:
            relative = "/" + new
        else:
            relative = posixpath.relpath(new, new_base or ".")
        if path.endswith("/") and not relative.endswith("/"):
            relative += "/"
        if relative == path and fragment == hash_mark + anchor:
            return shown
        encoded = quote(relative, safe="/-._~")
        result = encoded + question + query + fragment
        return "<" + result + ">" if shown.startswith("<") else result

    def inline(self, content: str) -> str:
        value = content.strip()
        prefix = "./" if value.startswith("./") else ""
        name = value[len(prefix):]
        match = LINE_REF.match(name)
        if match:
            path = match.group("path")
            replacement = self.paths.get(path, path) + name[len(path):]
        elif ROOT_PATH.match(name):
            path, mark, anchor = name.partition("#")
            bare = path.rstrip("/")
            new, fragment = self.target(bare, mark + anchor)
            replacement = new + path[len(bare):] + fragment
        else:
            return content
        return content.replace(value, prefix + replacement, 1)

    def markdown(self, path: str, source: str) -> str:
        bom = "\ufeff" if source.startswith("\ufeff") else ""
        lines = source[len(bom):].split("\n")
        doc = MdDoc(path, source[len(bom):])
        edits = []
        for ref in doc.refs:
            if ref.target_pos:
                edits.append((*ref.target_pos, ref.target, self.link(path, ref.target)))
        for number, col, content in doc.code:
            edits.append((number, col, content, self.inline(content)))
        for number, col, old, new in sorted(edits, reverse=True):
            if old == new:
                continue
            line = lines[number - 1]
            if line[col:col + len(old)] != old:
                raise WardenError(f"rename-map: ambiguous target at {path}:{number}")
            lines[number - 1] = line[:col] + new + line[col + len(old):]
            self.keys[path, old.strip().removeprefix("./")] = new.strip().removeprefix("./")
            self.keys[path, old] = new
        return bom + "\n".join(lines)

    def code(self, file: str, match) -> str:
        path = match.group(1)
        fragment = (match.group(2) or "").rstrip(".:")
        new, anchor = self.target(path, fragment)
        start = match.start(1) - match.start()
        value = match.group()
        changed = value[:start] + new + anchor + value[start + len(path) + len(fragment):]
        if changed != value:
            self.keys[file, value.lstrip("./")] = changed.lstrip("./")
        return changed

    def symlink(self, path: str) -> str:
        raw = text(self.snap.read_bytes(path))
        if raw.startswith("/"):
            target = self.snap.inside(raw)
            if target is None:
                # Git may have resolved a symbolic link above the repository root.
                target = self.snap.inside(os.path.realpath(raw))
            if target is None:
                return raw
            new = self.paths.get(posixpath.normpath(target))
            if not new:
                return raw
            return raw[:-len(target)] + new if raw.endswith("/" + target) else os.path.join(self.root, new)
        base = posixpath.dirname(path)
        target = self.local_path(base, raw)
        new_base = posixpath.dirname(self.paths.get(path, path))
        if base == new_base and target not in self.paths:
            return raw
        return posixpath.relpath(self.paths.get(target, target), new_base or ".")

    def baseline(self, path: str) -> None:
        counts = baseline_counts(self.snap.read_text(path), path)
        updated = Counter()
        replacements = dict(self.paths)
        for (file, anchor), (new, name) in self.anchors.items():
            replacements[file + "#" + anchor] = new + "#" + name
        names = "|".join(re.escape(p) for p in sorted(replacements, key=len, reverse=True))
        embedded = re.compile(r"(?<![\w./-])(?:" + names + r")(?![\w/-]|\.\w)")
        for (check, file, key), count in counts.items():
            new_key = self.keys.get((file, key))
            if new_key is None:
                new_key = embedded.sub(lambda m: replacements[m.group()], key) if names else key
            updated[check, self.paths.get(file, file), new_key] += count
        if updated != counts:
            self.edits[path] = baseline_text(updated).encode("utf-8")

    def plan_edits(self) -> None:
        baseline = self.warden.cfg.baseline
        finder = self.warden.code_ref_pattern()
        code_files = {file for file, _, _ in self.warden.code_ref_hits()}
        for path in sorted(set(self.warden.md_files()) | code_files):
            if self.skip(path) or path in (baseline, self.map_file) or not self.snap.is_file(path):
                continue
            source = text(self.snap.read_bytes(path))
            if path.endswith(".md"):
                changed = self.markdown(path, source)
            else:
                changed = "\n".join(finder.sub(lambda m: self.code(path, m), line) for line in source.split("\n"))
            if changed != source and not self.is_generated(path):
                self.edits[path] = changed.encode("utf-8", "surrogateescape")
        for path, mode in self.snap.entries.items():
            if mode == SYMLINK and not self.skip(path):
                new = self.symlink(path)
                if new != text(self.snap.read_bytes(path)) and not self.is_generated(path):
                    self.edits[path] = os.fsencode(new)
        if self.snap.is_file(baseline) and not self.skip(baseline) and not self.is_generated(baseline):
            self.baseline(baseline)
        for path in self.edits:
            self.validate_parents(path)

    def apply(self, dry_run: bool, stream) -> None:
        for old, new in self.moves.items():
            print(f"move {old} -> {new}", file=stream)
            if dry_run:
                continue
            dest = os.path.join(self.root, new)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.lexists(dest):
                raise WardenError(f"rename-map: destination already exists: {new}")
            if old in self.tracked:
                run_git(self.root, ["--literal-pathspecs", "mv", "--", old, new])
            else:
                os.rename(os.path.join(self.root, old), dest)
        if not dry_run:
            for folder in sorted(self.paths.keys() - self.moves.keys(), reverse=True):
                try:
                    os.rmdir(os.path.join(self.root, folder))
                except OSError:
                    pass  # ignored or excluded files can still be there
        for path, data in sorted(self.edits.items()):
            new = self.paths.get(path, path)
            print(f"update {new}", file=stream)
            if dry_run:
                continue
            if self.snap.entries[path] == SYMLINK:
                full = os.path.join(self.root, new)
                with tempfile.TemporaryDirectory(dir=os.path.dirname(full)) as temp:
                    link = os.path.join(temp, "link")
                    os.symlink(os.fsdecode(data), link)
                    os.replace(link, full)
            else:
                write_atomic(self.root, new, data)
        for path in sorted(self.generated):
            print(f"generated file unchanged, regenerate: {path}", file=stream)


def command_rename_map(args, root: str) -> int:
    warden = Warden(root, False, args.config, plugins=False)
    try:
        plan = RenameMap(warden, args.map_file)
        plan.plan_edits()
        plan.apply(args.dry_run, sys.stderr if args.print_map else sys.stdout)
        if args.print_map:
            print(json.dumps(plan.moves, indent=2, sort_keys=True))
        return 0
    except OSError as exc:
        raise WardenError(f"rename-map: {exc}")
    finally:
        warden.close()


# ------------------------------------------------------------------------ output


def print_violations(violations: list) -> None:
    for v in sorted(violations, key=lambda v: (v.file, v.line, v.check, v.message)):
        print(f"{v.file}:{v.line}  [{v.check}] {v.message}")
        if v.hint:
            print(f"      {v.hint}")


def print_summary(warden: Warden, errors: int) -> None:
    stats = ", ".join(f"{n} {k}" for k, n in sorted(warden.stats.items()))
    print(f"docs-warden {VERSION}: {errors} error(s). Checked: {stats}.")
    if warden.local_results:
        items = warden.local_results
        print(f"  local results, not in git ({len(items)}): " + "; ".join(items[:5]) + (" …" if len(items) > 5 else ""))
    for kind, items in sorted(warden.unchecked.items()):
        print(f"  not checked, {kind} ({len(items)}): " + "; ".join(items[:5]) + (" …" if len(items) > 5 else ""))


# ---------------------------------------------------------------------- commands


def find_root(start: str) -> str:
    return text(run_git(start, ["rev-parse", "--show-toplevel"])).strip()


def command_check(args, root: str) -> int:
    warden = Warden(root, args.staged, args.config, not args.no_plugins)
    try:
        if args.report:
            warden.run(set(CORE_CHECKS))
            by_check = defaultdict(list)
            for v in warden.violations:
                by_check[v.check].append(v)
            for check in sorted(by_check):
                print(f"== {check}: {len(by_check[check])}")
                print_violations(by_check[check])
            print_summary(warden, len(warden.violations))
            return 0
        checks = set(warden.cfg.enabled)
        warden.run(checks)
        if args.accept_baseline:
            return accept_until_stable(warden, args, root, checks)
        errors = apply_baseline(warden, checks)
        if errors:
            print_violations(errors)
        if not args.quiet or errors:
            print_summary(warden, len(errors))
        return 1 if errors else 0
    finally:
        warden.close()


def accept_until_stable(warden: Warden, args, root: str, checks: set) -> int:
    """Record the baseline, then check again: writing it can change what is found,
    for example when a document names the baseline file before it exists."""
    code = accept_baseline(warden, args.adopting)
    for _ in range(3):
        if code != 0:
            return code
        again = Warden(root, args.staged, args.config, not args.no_plugins)
        try:
            again.run(checks)
            path = again.cfg.baseline
            written = baseline_counts(again.snap.read_text(path), path) if again.snap.is_file(path) else Counter()
            if Counter(v.ident() for v in again.violations) == written:
                return 0
            code = accept_baseline(again, args.adopting)
        finally:
            again.close()
    return code


def accept_baseline(warden: Warden, adopting: bool) -> int:
    path = warden.cfg.baseline
    old = baseline_counts(warden.snap.read_text(path), path) if warden.snap.is_file(path) else Counter()
    new = Counter(v.ident() for v in warden.violations)
    grown = {k for k, n in new.items() if n > old.get(k, 0)}
    if grown and not adopting:
        print("New violations, not recorded. Fix them; use --adopting only while adopting the rules:")
        print_violations([v for v in warden.violations if v.ident() in grown])
        return 1
    data = baseline_text(new).encode("utf-8")
    write_atomic(warden.root, path, data)
    if warden.snap.staged:
        sha = text(run_git(warden.root, ["hash-object", "-w", "--stdin"], stdin=data)).strip()
        run_git(warden.root, ["update-index", "--add", "--cacheinfo", f"100644,{sha},{path}"])
    where = "the index and " if warden.snap.staged else ""
    print(f"baseline: {sum(new.values())} violation(s) recorded in {where}{path}")
    return 0


def command_generate(args, root: str) -> int:
    warden = Warden(root, False, args.config, not args.no_plugins)
    try:
        changed = 0
        for path in warden.md_files():
            if warden.in_attic(path):
                continue
            doc = warden.doc(path)
            blocks = [m for m in doc.markers if not m.closing and m.kind.startswith("generated:")]
            if not blocks:
                continue
            raw = warden.snap.read_bytes(path)
            try:
                decoded = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise WardenError(f"{path} is not valid UTF-8; convert it before generating")
            bom = decoded.startswith("\ufeff")
            newline = "\r\n" if "\r\n" in decoded else "\n"
            lines = list(doc.lines)
            try:
                for marker in reversed(blocks):
                    end = warden.block_end(doc, marker)
                    rendered = normalise_block(warden.render(marker.kind.split(":", 1)[1]))
                    lines[marker.line:end - 1] = rendered.split("\n") if rendered else []
            except SourceError as exc:
                raise WardenError(f"{path}: {exc}")
            new = ("\ufeff" if bom else "") + newline.join(lines)
            if new != decoded:
                write_atomic(root, path, new.encode("utf-8"))
                print(f"updated {path}")
                changed += 1
        print(f"{changed} document(s) updated")
        return 0
    finally:
        warden.close()


def command_assets(args, root: str) -> int:
    warden = Warden(root, False, args.config, not args.no_plugins)
    try:
        warden.collect_links()
        unused = warden.unused_assets()
    finally:
        warden.close()
    for path in unused:
        print(path)
    if not unused:
        print("no unused assets")
        return 0
    if args.delete:
        tracked = {text(p) for p in run_git(root, ["ls-files", "-z"]).split(b"\0") if p}
        to_remove = [p for p in unused if p in tracked]
        for start in range(0, len(to_remove), 200):
            run_git(root, ["--literal-pathspecs", "rm", "-q", "--"] + to_remove[start:start + 200])
        for path in unused:
            if path not in tracked:
                full = safe_target(root, path)
                if os.path.lexists(full):
                    os.remove(full)
        print(f"removed {len(unused)} unused asset(s)")
    return 0


SHIM = """#!/bin/sh
{mark}: checks the documentation in what is being committed.
# Installed by `warden.py install-hooks`; see the linter spec of docs-warden.
dir=$(dirname "$0")
if [ -x "$dir/{name}.local" ]; then "$dir/{name}.local" "$@" || exit $?; fi
root=$(git rev-parse --show-toplevel) || exit 1
script="$root"/{script}
# A branch from before the linter was added has no copy of it: nothing to check.
[ -f "$script" ] || exit 0
exec python3 "$script" --staged --quiet
"""


def command_install_hooks(args, root: str) -> int:
    if git_version(root) < MIN_GIT:
        raise WardenError("install-hooks needs git %d.%d or later" % MIN_GIT)
    hooks = text(run_git(root, ["rev-parse", "--git-path", "hooks"])).strip()
    hooks = hooks if os.path.isabs(hooks) else os.path.join(root, hooks)
    common = text(run_git(root, ["rev-parse", "--git-common-dir"])).strip()
    common = common if os.path.isabs(common) else os.path.join(root, common)
    real_hooks = os.path.realpath(hooks)
    owned = [os.path.realpath(root), os.path.realpath(common)]
    if not any(real_hooks == base or real_hooks.startswith(base + os.sep) for base in owned):
        raise WardenError(
            f"the hooks folder {hooks} is outside this repository (core.hooksPath) and may be shared by "
            "other repositories; call the linter from your hook manager instead: "
            "python3 tools/docs-warden/warden.py --staged --quiet")
    script = os.path.relpath(os.path.realpath(__file__), os.path.realpath(root))
    if script.startswith(".."):
        raise WardenError("warden.py must live inside the repository it checks")
    script = script.replace(os.sep, "/")
    plan = []
    for name in HOOK_NAMES:
        path = os.path.join(hooks, name)
        local = path + ".local"
        ours = False
        if os.path.isfile(path) and not os.path.islink(path):
            with open(path, encoding="utf-8", errors="replace") as fh:
                ours = HOOK_MARK in fh.read()
        if os.path.lexists(path) and not ours and os.path.lexists(local):
            raise WardenError(f"both {path} and {local} exist; merge them by hand")
        plan.append((name, path, local, ours))
    os.makedirs(hooks, exist_ok=True)
    for name, path, local, ours in plan:
        if os.path.lexists(path):
            if ours:
                os.unlink(path)
            else:
                os.rename(path, local)
                print(f"kept the existing {name} hook as {name}.local; the shim runs it first")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(SHIM.format(mark=HOOK_MARK, name=name, script=shlex.quote(script)))
        os.chmod(path, 0o755)
        print(f"installed {path}")
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except AttributeError:
            pass
    parser = argparse.ArgumentParser(
        prog="warden.py",
        description="docs-warden: checks that documentation stays findable and true to the code.",
    )
    parser.add_argument("command", nargs="?", default="check",
                        choices=["check", "generate", "assets", "rename-map", "install-hooks"])
    parser.add_argument("map_file", nargs="?", help="with rename-map: JSON file of old and new paths")
    parser.add_argument("--dry-run", action="store_true", help="with rename-map: only show planned changes")
    parser.add_argument("--print-map", action="store_true", help="with rename-map: print file pairs as JSON")
    parser.add_argument("--staged", action="store_true", help="check the staged version (for the hook)")
    parser.add_argument("--quiet", action="store_true", help="print nothing when there are no errors")
    parser.add_argument("--report", action="store_true", help="print every violation of every check")
    parser.add_argument("--accept-baseline", action="store_true", help="record the current violations")
    parser.add_argument("--adopting", action="store_true", help="allow --accept-baseline to add violations")
    parser.add_argument("--delete", action="store_true", help="with assets: remove unused assets")
    parser.add_argument("--no-plugins", action="store_true", help="do not load the project's plugins")
    parser.add_argument("--root", help="repository to check (default: the one containing the current directory)")
    parser.add_argument("--config", help=f"settings file to use instead of {SETTINGS_FILE}")
    parser.add_argument("--version", action="version", version=f"docs-warden {VERSION}")
    args = parser.parse_intermixed_args(argv)
    if args.command == "rename-map":
        if not args.map_file or args.staged:
            parser.error("rename-map needs a map file and works only on the working tree")
    elif args.map_file or args.dry_run or args.print_map:
        parser.error("map_file, --dry-run and --print-map require rename-map")
    try:
        root = find_root(args.root or os.getcwd())
        commands = {
            "check": command_check,
            "generate": command_generate,
            "assets": command_assets,
            "rename-map": command_rename_map,
            "install-hooks": command_install_hooks,
        }
        return commands[args.command](args, root)
    except WardenError as exc:
        print(f"docs-warden: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print("docs-warden: internal error; please report it with the trace below", file=sys.stderr)
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())

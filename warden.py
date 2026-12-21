#!/usr/bin/env python3
"""docs-warden: keeps project documentation findable and true to the code.

Rules:              https://github.com/Agasper/docs-warden/blob/main/docs/spec/rules.md
How this file works: https://github.com/Agasper/docs-warden/blob/main/docs/spec/linter.md

Copy this file into a project as tools/docs-warden/warden.py. It needs Python 3.9 or
later and git, nothing else.

    warden.py                          check the working tree
    warden.py --staged --quiet         check what is being committed (used by the hook)
    warden.py --report                 list every violation of every check, never fail
    warden.py --accept-baseline        drop baseline entries that no longer match
    warden.py --accept-baseline --adopting
                                       record all current violations (only while adopting)
    warden.py generate                 rewrite generated blocks from their sources
    warden.py assets [--delete]        list unused assets, or remove them with git rm
    warden.py install-hooks            install the pre-commit and pre-merge-commit shims
"""

from __future__ import annotations

import argparse
import difflib
import fnmatch
import importlib.util
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from urllib.parse import unquote

VERSION = "0.1.0"
SETTINGS_FILE = "docs-warden.json"
HOOK_MARK = "# docs-warden shim"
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
# Genres whose documents describe the past: their links into code are not checked,
# because the code they talk about may be long gone (rules §4, §5).
FROZEN_GENRES = ("reports", "research")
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
    """A problem with the setup, not with the documentation. Exit code 2."""


# --------------------------------------------------------------------------- git


def run_git(root: str, args: list, stdin: bytes = None, ok=(0,)) -> bytes:
    proc = subprocess.run(
        ["git", *args], cwd=root, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    if proc.returncode not in ok:
        message = proc.stderr.decode("utf-8", "replace").strip()
        raise WardenError(f"git {' '.join(args[:3])}: {message}")
    return proc.stdout


def text(raw: bytes) -> str:
    return raw.decode("utf-8", "surrogateescape")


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
            continue
        size = int(header[2])
        result[sha] = out[pos:pos + size]
        pos += size + 1
    return result


class Snapshot:
    """One version of the repository: the staged index or the working tree.

    Every check reads files through this class, so documents, link targets,
    configuration and the baseline always come from the same version.
    """

    def __init__(self, root: str, staged: bool):
        self.root = root
        self.staged = staged
        self.entries = {}
        self._sha = {}
        self._cache = {}
        if staged:
            for rec in run_git(root, ["ls-files", "--stage", "-z"]).split(b"\0"):
                if not rec:
                    continue
                meta, _, raw_path = rec.partition(b"\t")
                mode, sha, _stage = meta.split(b" ")
                path = text(raw_path)
                self.entries[path] = text(mode)
                self._sha[path] = text(sha)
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
        self.top_level = {path.split("/", 1)[0] for path in self.entries}
        self._by_name = None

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
        need = [p for p in paths if p not in self._cache and p in self.entries]
        if not need:
            return
        if self.staged:
            data = cat_file_batch(self.root, [self._sha[p] for p in need])
            for path in need:
                self._cache[path] = data.get(self._sha[path], b"")
            return
        for path in need:
            full = os.path.join(self.root, path)
            try:
                if self.entries[path] == SYMLINK:
                    self._cache[path] = os.fsencode(os.readlink(full))
                else:
                    with open(full, "rb") as fh:
                        self._cache[path] = fh.read()
            except OSError:
                self._cache[path] = b""

    def read_bytes(self, path: str) -> bytes:
        self.read_many([path])
        return self._cache.get(path, b"")

    def read_text(self, path: str) -> str:
        return self.read_bytes(path).decode("utf-8", "replace").lstrip("﻿")

    def follow(self, path: str, trail: list = None, _seen=None):
        """`path` with every symbolic link on the way replaced by its target.

        The result need not exist. Returns "" for the repository root and None
        when the path leaves the repository. Links passed go into `trail`.
        """
        norm = posixpath.normpath(path) if path else "."
        if norm == ".":
            return ""
        if norm == ".." or norm.startswith("../") or norm.startswith("/"):
            return None
        parts = norm.split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            if self.entries.get(prefix) == SYMLINK:
                seen = _seen or set()
                if prefix in seen:
                    return None
                seen.add(prefix)
                if trail is not None:
                    trail.append(prefix)
                target = text(self.read_bytes(prefix))
                if target.startswith("/"):
                    return None
                joined = posixpath.join(posixpath.dirname(prefix), target, *parts[i:])
                return self.follow(joined, trail, seen)
        return norm

    def resolve(self, path: str, trail: list = None):
        """The real path of `path` in this snapshot, or None if it does not exist."""
        real = self.follow(path, trail)
        if real is None:
            return None
        if real == "" or real in self.entries or real in self.dirs:
            return real
        return None

    def grep(self, args: list, pathspecs: list) -> list:
        """Run git grep over this snapshot. Returns raw output lines split on NUL."""
        cmd = ["grep", "-I", "-z", "--full-name"]
        cmd += ["--cached"] if self.staged else ["--untracked"]
        out = run_git(self.root, cmd + args + ["--"] + pathspecs, ok=(0, 1))
        return [line.split(b"\0") for line in out.split(b"\n") if line]


# --------------------------------------------------------------------- markdown

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
LINK = re.compile(
    r"(!?)\[((?:[^\[\]\\]|\\.|\[[^\[\]]*\])*)\]"
    r"\(\s*(<[^<>\n]*>|(?:[^\s()\\]|\\.|\((?:[^\s()\\]|\\.)*\))*)"
    r"(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?\s*\)"
)
REFDEF = re.compile(r"^ {0,3}\[(?!\^)((?:[^\]\\]|\\.)+)\]:\s*(<[^<>\n]*>|\S+)")
HTML_ATTR = re.compile(r"""\b(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
HTML_ANCHOR = re.compile(r"""<a\s[^>]*\b(?:name|id)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
MARKER = re.compile(r"<!--\s*(/?)(lint:list|lint:value|generated:[\w.-]+)\s*(.*?)\s*-->")
COMMENT = re.compile(r"<!--.*?-->")
TICKS = re.compile(r"`+")
SECTION_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)\.?(?:\s|$)")
EXTERNAL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:|^//")
LINE_ANCHOR = re.compile(r"^L\d+(?:-L?\d+)?$")
LINK_IN_HEADING = re.compile(r"!\[[^\]]*\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)")
TAG = re.compile(r"<[^>]+>")


def code_spans(line: str) -> list:
    """Inline code spans of one line: (start, end, content)."""
    runs = [(m.start(), m.end()) for m in TICKS.finditer(line)]
    spans, i = [], 0
    while i < len(runs):
        start, end = runs[i]
        length = end - start
        if start > 0 and line[start - 1] == "\\":
            i += 1
            continue
        for j in range(i + 1, len(runs)):
            if runs[j][1] - runs[j][0] == length:
                spans.append((start, runs[j][1], line[end:runs[j][0]]))
                i = j + 1
                break
        else:
            i += 1
    return spans


def heading_text(raw: str) -> str:
    """Approximately the text GitHub renders for a heading."""
    parts, last = [], 0
    for start, end, content in code_spans(raw):
        parts.append((False, raw[last:start]))
        parts.append((True, content))
        last = end
    parts.append((False, raw[last:]))
    out = []
    for is_code, chunk in parts:
        if not is_code:
            chunk = LINK_IN_HEADING.sub(lambda m: m.group(1) or "", chunk)
            chunk = TAG.sub("", chunk)
            chunk = re.sub(r"\\(.)", r"\1", chunk)
            chunk = chunk.replace("*", "")
            chunk = re.sub(r"(?<!\w)_+|_+(?!\w)", "", chunk)
        out.append(chunk)
    return "".join(out).strip()


def github_slug(raw: str) -> str:
    """Heading anchor as GitHub builds it: lower case, punctuation removed,
    each space turned into a hyphen, letters of any script kept."""
    out = []
    for ch in heading_text(raw).lower():
        if ch in " -":
            out.append("-")
            continue
        cat = unicodedata.category(ch)
        if cat[0] in "LMN" or cat == "Pc":
            out.append(ch)
    return "".join(out)


@dataclass
class Ref:
    line: int
    target: str
    kind: str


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
    """The parts of a Markdown file the checks need. Fenced code blocks, inline
    code and HTML comments never contain links; markers are read from comments."""

    def __init__(self, path: str, source: str):
        self.path = path
        self.lines = source.replace("\r\n", "\n").split("\n")
        self.refs = []
        self.headings = []
        self.code = []
        self.markers = []
        self.anchors = set()
        self.sections = {}
        self._parse()

    def _parse(self) -> None:
        fence = None
        in_comment = False
        slug_count = Counter()
        for number, raw in enumerate(self.lines, 1):
            if fence:
                match = re.match(r"^ {0,3}(`{3,}|~{3,})\s*$", raw)
                if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                    fence = None
                continue
            opening = FENCE.match(raw)
            if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
                fence = opening.group(1)
                continue
            visible = raw
            for start_col, end_col, _content in reversed(code_spans(raw)):
                visible = visible[:start_col] + " " * (end_col - start_col) + visible[end_col:]
            for match in MARKER.finditer(visible):
                self.markers.append(
                    Marker(number, match.end(), bool(match.group(1)), match.group(2), match.group(3))
                )
            line = raw
            if in_comment:
                end = line.find("-->")
                if end < 0:
                    continue
                line = " " * (end + 3) + line[end + 3:]
                in_comment = False
            line = COMMENT.sub(lambda m: " " * len(m.group(0)), line)
            start = line.find("<!--")
            if start >= 0:
                line = line[:start]
                in_comment = True
            for match in HTML_ANCHOR.finditer(line):
                self.anchors.add((match.group(1) or match.group(2) or "").lower())
            spans = code_spans(line)
            for start_col, end_col, content in spans:
                self.code.append((number, content))
            clean = line
            for start_col, end_col, _content in reversed(spans):
                clean = clean[:start_col] + " " * (end_col - start_col) + clean[end_col:]
            heading = ATX.match(clean)
            if heading:
                raw_text = (heading.group(2) or "").strip()
                # the heading text keeps its code spans for the anchor
                original = ATX.match(line)
                raw_text = (original.group(2) or "").strip() if original else raw_text
                base = github_slug(raw_text)
                slug = base if slug_count[base] == 0 else f"{base}-{slug_count[base]}"
                slug_count[base] += 1
                self.anchors.add(slug)
                self.headings.append(Heading(number, len(heading.group(1)), raw_text, slug))
                numbered = SECTION_NUMBER.match(heading_text(raw_text))
                if numbered:
                    self.sections.setdefault(numbered.group(1), number)
            for match in LINK.finditer(clean):
                if match.start() > 0 and clean[match.start() - 1] == "\\":
                    continue
                kind = "image" if match.group(1) else "link"
                self.refs.append(Ref(number, match.group(3), kind))
            definition = REFDEF.match(clean)
            if definition:
                self.refs.append(Ref(number, definition.group(2), "definition"))
            for match in HTML_ATTR.finditer(clean):
                self.refs.append(Ref(number, match.group(1) or match.group(2) or "", "html"))

    def section_ranges(self, titles) -> list:
        """Line ranges (first, last) of sections whose heading text is in `titles`."""
        ranges = []
        wanted = {t.strip().lower() for t in titles}
        for i, heading in enumerate(self.headings):
            if heading_text(heading.raw).lower() not in wanted:
                continue
            last = len(self.lines)
            for other in self.headings[i + 1:]:
                if other.level <= heading.level:
                    last = other.line - 1
                    break
            ranges.append((heading.line, last))
        return ranges


# --------------------------------------------------------------------- settings


class Settings:
    def __init__(self, data: dict):
        unknown = sorted(set(data) - set(DEFAULTS))
        if unknown:
            raise WardenError(f"{SETTINGS_FILE}: unknown settings {', '.join(unknown)}")
        merged = dict(DEFAULTS)
        merged.update(data)
        self.docs = merged["docs"].strip("/")
        self.index = merged["index"] or f"{self.docs}/README.md"
        self.genres = list(merged["genres"])
        self.extra = list(merged["extraFolders"])
        folders = merged["assetFolders"]
        if folders is None:
            folders = [f"{self.docs}/assets"]
        self.asset_folders = [f.strip("/") for f in folders]
        self.asset_owners = {k.strip("/"): v for k, v in merged["assetOwners"].items()}
        self.code_roots = [r.strip("/") for r in merged["codeRoots"]]
        self.exclude = list(merged["exclude"])
        self.external_repos = set(merged["externalRepos"])
        self.resolve_bare_names = bool(merged["resolveBareNames"])
        self.section_refs = bool(merged["sectionRefs"])
        try:
            self.heading_forbidden = [re.compile(p) for p in merged["specHeadingForbidden"]]
            self.report_name = re.compile(merged["reportNamePattern"])
        except re.error as exc:
            raise WardenError(f"{SETTINGS_FILE}: bad regular expression: {exc}")
        self.related_headings = list(merged["relatedPlansHeadings"])
        self.local_allowed = set(merged["localResultsAllowedIn"])
        self.enabled = set(merged["enabled"])
        self.baseline = merged["baseline"]
        self.plugins_dir = merged["pluginsDir"]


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


class SourceError(Exception):
    pass


ATTR_KEYS = re.compile(r"(?:^|(?<=\s))(src|in|re|json|where|source)=")
LINE_REF = re.compile(
    r"^(?P<path>[^\s:`]+\.[A-Za-z0-9]+):(?P<lines>\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*)"
    r"(?:\s*(?:→|->)\s*(?P<sym>[A-Za-z_][\w.]*))?$"
)
ROOT_PATH = re.compile(r"^[^\s*?<>{}$|\\'\":…]+$")
NUMBER_SPACES = re.compile(r"[\s   ]")
PATH_TOKEN = re.compile(r"[^\s\"'`()<>\[\]{},;|*=]+")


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
        value = json.loads(literal)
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


def normalise_value(value: str):
    cleaned = NUMBER_SPACES.sub("", str(value)).strip("*`_ ")
    try:
        return float(cleaned.replace(",", "."))
    except ValueError:
        return str(value).strip().strip("*`_").strip()


def normalise_block(block: str) -> str:
    lines = [line.rstrip() for line in block.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


class PluginContext:
    """What a project plugin may use. Reads go through the same snapshot as the checks."""

    def __init__(self, warden: "Warden"):
        self._w = warden
        self.root = warden.root
        self.staged = warden.snap.staged
        self.settings = warden.cfg

    def read_text(self, path: str) -> str:
        return self._w.snap.read_text(path)

    def read_json(self, path: str):
        return json.loads(self.read_text(path))

    def exists(self, path: str) -> bool:
        return self._w.snap.resolve(path) is not None

    def files(self, prefix: str = "") -> list:
        return [p for p in self._w.snap.files() if p.startswith(prefix)]

    def add(self, check: str, file: str, line: int, message: str, hint: str = "", key: str = "") -> None:
        self._w.add(check, file, line, message, hint, key)


class Warden:
    def __init__(self, root: str, staged: bool, settings_path: str = None):
        self.root = root
        self.snap = Snapshot(root, staged)
        self.cfg = Settings(self._load_settings(settings_path))
        self.violations = []
        self.stats = Counter()
        self.unchecked = defaultdict(list)
        self.local_results = []
        self._docs = {}
        self._ignored = {}
        self.links = {}
        self._code_hits = None
        self._mentions = None
        self.sources, self.generators, self.plugin_checks = {}, {}, []
        self._load_plugins()
        self.ctx = PluginContext(self)

    # ------------------------------------------------------------ setup

    def _load_settings(self, settings_path: str) -> dict:
        if settings_path:
            with open(settings_path, encoding="utf-8") as fh:
                return json.load(fh)
        if SETTINGS_FILE in self.snap.entries:
            try:
                return json.loads(self.snap.read_text(SETTINGS_FILE))
            except ValueError as exc:
                raise WardenError(f"{SETTINGS_FILE}: {exc}")
        return {}

    def _load_plugins(self) -> None:
        folder = os.path.join(self.root, self.cfg.plugins_dir)
        if not os.path.isdir(folder):
            return
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".py") or name.startswith("_"):
                continue
            spec = importlib.util.spec_from_file_location(f"warden_plugin_{name[:-3]}", os.path.join(folder, name))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.sources.update(getattr(module, "SOURCES", {}))
            self.generators.update(getattr(module, "GENERATORS", {}))
            self.plugin_checks.extend(getattr(module, "CHECKS", []))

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
        return any(fnmatch.fnmatchcase(path, glob) for glob in self.cfg.exclude)

    def md_files(self) -> list:
        return [p for p in self.snap.files() if p.endswith(".md") and not self.excluded(p)]

    def doc(self, path: str) -> MdDoc:
        if path not in self._docs:
            self._docs[path] = MdDoc(path, self.snap.read_text(path))
        return self._docs[path]

    def ignored(self, paths) -> None:
        need = [p for p in dict.fromkeys(paths)
                if p and p not in self._ignored and not p.startswith("../")
                and self.snap.follow(p) == posixpath.normpath(p)]
        if not need:
            return
        out = run_git(
            self.root,
            ["check-ignore", "-z", "--stdin", "--no-index"],
            stdin=("\0".join(need) + "\0").encode("utf-8", "surrogateescape"),
            ok=(0, 1),
        )
        hits = {text(p) for p in out.split(b"\0") if p}
        for path in need:
            self._ignored[path] = path in hits

    def is_ignored(self, path: str) -> bool:
        self.ignored([path])
        return self._ignored.get(path, False)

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

    def own_files(self) -> list:
        """The linter does not check its own source."""
        own = os.path.relpath(os.path.realpath(__file__), os.path.realpath(self.root))
        return [] if own.startswith("..") else [f":(exclude){own.replace(os.sep, '/')}"]

    def current(self, path: str) -> bool:
        """Documents that describe the present: everything except reports, research and attic."""
        return self.genre(path) not in FROZEN_GENRES and not self.in_attic(path)

    # ------------------------------------------------------------ link pass

    def collect_links(self) -> None:
        """Resolve every link of every Markdown file once; several checks use the result."""
        files = self.md_files()
        self.snap.read_many(files)
        for path in files:
            if self.in_attic(path):
                continue
            resolved = []
            for ref in self.doc(path).refs:
                target = ref.target.strip()
                if target.startswith("<") and target.endswith(">"):
                    target = target[1:-1]
                if not target or EXTERNAL.match(target):
                    continue
                raw_path, _, anchor = target.partition("#")
                raw_path = unquote(raw_path.split("?", 1)[0])
                anchor = unquote(anchor)
                if not raw_path:
                    resolved.append(Resolved(ref, path, path, anchor))
                    continue
                base = "" if raw_path.startswith("/") else posixpath.dirname(path)
                joined = posixpath.normpath(posixpath.join(base, raw_path.lstrip("/")))
                trail = []
                real = self.snap.resolve(joined, trail)
                if real is None:
                    joined = self.snap.follow(joined) or joined
                resolved.append(Resolved(ref, joined, real, anchor, trail))
            self.links[path] = resolved
        self.ignored(r.joined for links in self.links.values() for r in links if r.real is None)

    def report_missing(self, check: str, path: str, line: int, shown: str, joined: str) -> None:
        if self.is_ignored(joined):
            genre = self.genre(path)
            if genre in self.cfg.local_allowed:
                self.local_results.append(f"{path}:{line} → {shown}")
            else:
                allowed = ", ".join(sorted(self.cfg.local_allowed)) or "no"
                self.add("local-results", path, line, f"link to a local file that git does not keep: {shown}",
                         f"local results may be linked only from {allowed} documents", shown)
            return
        if not self.current(path) and not self.inside(joined, self.cfg.docs):
            self.unchecked["code links in reports and research"].append(f"{path}:{line}")
            return
        self.add(check, path, line, f"broken link: {shown}", self.suggest(joined), shown)

    # ------------------------------------------------------------ check 1

    def check_links(self) -> None:
        for path, resolved in self.links.items():
            for item in resolved:
                self.stats["links"] += 1
                shown = item.ref.target
                if item.real is None:
                    self.report_missing("links", path, item.ref.line, shown, item.joined)
                    continue
                if not item.anchor or item.real in self.snap.dirs or item.real == "":
                    continue
                if item.real.endswith(".md") and self.snap.is_file(item.real):
                    target = self.doc(item.real)
                    if item.anchor.lower() not in target.anchors:
                        self.add("links", path, item.ref.line, f"no heading #{item.anchor} in {item.real}",
                                 self.anchor_hint(target, item.anchor.lower()), shown)
                elif LINE_ANCHOR.match(item.anchor) and self.current(path):
                    self.add("docs-to-code", path, item.ref.line, f"line link without a symbol: {shown}",
                             "write `path:line → Symbol` so the reference can be checked", shown)

    # ------------------------------------------------------------ check 2

    def code_ref_hits(self) -> list:
        pathspecs = (self.cfg.code_roots or ["."]) + self.own_files() + [
            f":(exclude){self.cfg.docs}",
            ":(exclude)*.md",
            f":(exclude){self.cfg.baseline}",
            f":(exclude){SETTINGS_FILE}",
        ] + [f":(glob,exclude){glob}" for glob in self.cfg.exclude]
        pattern = re.escape(self.cfg.docs) + r"/[^[:space:]]*\.md"
        return self.snap.grep(["-n", "-E", "-e", pattern], pathspecs)

    def check_code_to_docs(self) -> None:
        docs = re.escape(self.cfg.docs)
        stop = r"\s\"'`()<>\[\]{},;|*"
        finder = re.compile(
            rf"(?<![\w./-])(?:\.\./|/)*({docs}/(?:[^{stop}]+/)*[^{stop}/]+\.md)"
            rf"(#[^{stop}]*)?(?:\s*,?\s*§\s*(\d+(?:\.\d+)*))?"
        )
        for parts in (self._code_hits.result() if self._code_hits else self.code_ref_hits()):
            if len(parts) < 3:
                continue
            file, line, content = text(parts[0]), int(parts[1]), text(parts[2])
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

    # ------------------------------------------------------------ check 3

    def check_docs_to_code(self) -> None:
        paths = []
        for path in self.md_files():
            if not self.current(path) or self.genre(path) == "plans":
                continue
            for line, content in self.doc(path).code:
                content = content.strip()
                if content.startswith("./"):
                    content = content[2:]
                match = LINE_REF.match(content)
                if match:
                    self.check_line_ref(path, line, content, match)
                elif self.is_root_path(content):
                    paths.append((path, line, content))
        self.ignored(self.snap.follow(c.partition("#")[0].rstrip("/")) for _p, _l, c in paths)
        for path, line, content in paths:
            self.check_root_path(path, line, content)

    def is_root_path(self, content: str) -> bool:
        if "://" in content or "/" not in content or not ROOT_PATH.match(content):
            return False
        return content.split("/", 1)[0] in self.snap.top_level

    def check_root_path(self, path: str, line: int, content: str) -> None:
        target, _, anchor = content.partition("#")
        target = target.rstrip("/")
        self.stats["paths in documents"] += 1
        real = self.snap.resolve(target)
        if real is None:
            followed = self.snap.follow(target) or target
            if self.is_ignored(followed):
                self.report_missing("docs-to-code", path, line, content, followed)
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
        if "/" in file_path and first in self.snap.top_level:
            real = self.snap.resolve(file_path)
        elif self.cfg.resolve_bare_names and "/" not in file_path:
            found = self.snap.by_name(file_path)
            if len(found) > 1:
                self.add("docs-to-code", path, line, f"ambiguous file name in {content}",
                         "several files have this name: " + ", ".join(found[:4]), content)
                return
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
        word = re.compile(r"(?<![\w])" + re.escape(symbol) + r"(?![\w])")
        for piece in ranges.split(","):
            low, _, high = piece.partition("-")
            low, high = int(low), int(high or low)
            window = source[max(0, low - 4):high + 3]
            if any(word.search(l) for l in window):
                continue
            now = [str(i) for i, l in enumerate(source, 1) if word.search(l)]
            hint = f"{symbol} now stands at line {', '.join(now[:5])}" if now else f"{symbol} is not in {real} any more"
            self.add("docs-to-code", path, line, f"line {piece} of {real} no longer holds {symbol}", hint, content)

    # ------------------------------------------------------------ check 4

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
                    self.add("values", doc.path, marker.line, str(exc), "", marker.attrs or marker.kind)

    def source(self, attrs: dict):
        if "source" in attrs:
            name = attrs["source"]
            if name not in self.sources:
                raise SourceError(f"no source named {name} in the project plugins")
            return self.sources[name](self.ctx)
        if "json" in attrs:
            file_path, _, json_path = attrs["json"].partition(":")
            if not self.snap.is_file(file_path):
                raise SourceError(f"source file does not exist: {file_path}")
            try:
                data = json.loads(self.snap.read_text(file_path))
            except ValueError as exc:
                raise SourceError(f"{file_path} is not valid JSON: {exc}")
            return json_select(data, json_path, attrs.get("where"))
        if "src" in attrs and "re" in attrs:
            file_path = attrs["src"]
            if not self.snap.is_file(file_path):
                raise SourceError(f"source file does not exist: {file_path}")
            try:
                rx = re.compile(attrs["re"], re.M)
            except re.error as exc:
                raise SourceError(f"re= does not compile: {exc}")
            if rx.groups != 1:
                raise SourceError("re= must have exactly one group")
            body = self.snap.read_text(file_path)
            if attrs.get("in"):
                try:
                    region = re.compile(attrs["in"], re.S | re.M)
                except re.error as exc:
                    raise SourceError(f"in= does not compile: {exc}")
                found = region.search(body)
                if not found:
                    raise SourceError(f"in= matches nothing in {file_path}")
                body = found.group(1 if region.groups else 0)
            return rx.findall(body)
        raise SourceError("marker needs src= and re=, json=, or source=")

    def check_list(self, doc: MdDoc, marker: Marker) -> None:
        expected = self.source(parse_attrs(marker.attrs))
        if not isinstance(expected, (list, tuple)):
            raise SourceError("the source of a list must return a list")
        expected = [str(v) for v in expected]
        if not expected:
            raise SourceError("the source returned no names")
        names = []
        for raw in doc.lines[marker.line:]:
            if not raw.strip():
                break
            for _s, _e, content in code_spans(raw):
                token = re.split(r"[\s(]", content.strip(), 1)[0]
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
            self.add("values", doc.path, marker.line, "list differs from its source", "; ".join(details), marker.attrs)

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
        if normalise_value(shown) != normalise_value(got):
            self.add("values", doc.path, marker.line, f"value {shown} differs from its source: {got}",
                     "update the value or the source", marker.attrs)

    def block_end(self, doc: MdDoc, marker: Marker) -> int:
        for other in doc.markers:
            if other.line > marker.line and other.closing and other.kind == marker.kind:
                return other.line
        raise SourceError(f"<!-- {marker.kind} --> has no closing <!-- /{marker.kind} -->")

    def render(self, name: str) -> str:
        if name not in self.generators:
            raise SourceError(f"no generator named {name} in the project plugins")
        return self.generators[name](self.ctx)

    def check_generated(self, doc: MdDoc, marker: Marker) -> None:
        end = self.block_end(doc, marker)
        name = marker.kind.split(":", 1)[1]
        current = "\n".join(doc.lines[marker.line:end - 1])
        if normalise_block(current) != normalise_block(self.render(name)):
            self.add("values", doc.path, marker.line, f"generated block {name} is out of date",
                     "run warden.py generate", marker.kind)

    # ------------------------------------------------------------ check 5

    def check_genre(self) -> None:
        for path in self.md_files():
            genre = self.genre(path)
            if genre == "spec":
                doc = self.doc(path)
                for heading in doc.headings:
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
                if item.real is None or item.real == "":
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

    # ------------------------------------------------------------ check 6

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
                real = item.real
                if real and real.endswith(".md") and real not in seen and self.snap.is_file(real):
                    seen.add(real)
                    if posixpath.basename(real) == "README.md":
                        queue.append(real)
        for path in sorted(documents - seen):
            folder = posixpath.dirname(path)
            while folder and not self.snap.is_file(f"{folder}/README.md"):
                folder = posixpath.dirname(folder)
            parent = f"{folder}/README.md" if folder else index
            self.add("reachability", path, 1, "not reachable from the index",
                     f"list it in {parent}, and make sure that index is linked from above", path)

    # ------------------------------------------------------------ check 7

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
                for link in item.trail:
                    mark(link)
                if item.real in assets:
                    mark(item.real)
                elif item.real and item.real in self.snap.dirs and self.in_assets(item.real):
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
        name or an asset folder; path-like tokens on those lines are then matched:
        the last two path components name an asset or a folder anywhere, a bare
        file name counts only from a file in the same folder. Folder mentions
        count only from code, scripts and configuration, not from documents.
        """
        by_suffix, by_name, folder_suffix = defaultdict(set), defaultdict(set), defaultdict(set)
        under = defaultdict(list)
        for asset in assets:
            parts = asset.split("/")
            by_name[parts[-1]].add(asset)
            if len(parts) >= 2:
                by_suffix["/".join(parts[-2:])].add(asset)
            for i in range(2, len(parts)):
                folder = "/".join(parts[:i])
                if self.in_assets(folder) and folder not in self.cfg.asset_folders:
                    folder_suffix["/".join(parts[i - 2:i])].add(folder)
                    under[folder].append(asset)
        patterns = sorted(set(by_name) | set(folder_suffix))
        mentions = defaultdict(set)
        if not patterns:
            return mentions
        excludes = [f":(exclude){self.cfg.docs}/attic", f":(exclude){self.cfg.baseline}"]
        excludes += [f":(glob,exclude){glob}" for glob in self.cfg.exclude]
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as fh:
            fh.write("\n".join(patterns) + "\n")
            name = fh.name
        try:
            hits = self.snap.grep(["-n", "-F", "-f", name], ["."] + excludes)
        finally:
            os.unlink(name)
        for parts in hits:
            if len(parts) < 3:
                continue
            referrer, content = text(parts[0]), text(parts[2])
            folder_of_referrer = posixpath.dirname(referrer)
            is_document = referrer.endswith(".md")
            for token in PATH_TOKEN.findall(content):
                token = token.split("#", 1)[0].split("?", 1)[0].rstrip(".,:;")
                comps = [c for c in token.split("/") if c not in ("", ".")]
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

    def check_assets(self) -> None:
        assets = self.asset_entries()
        self.stats["assets"] += len(assets)
        if not assets:
            return
        used = self.used_assets(assets)
        for asset in sorted(assets - used):
            self.add("assets", asset, 1, "asset is not used by any document, code or owner",
                     "delete it (warden.py assets --delete), link it, or move it to the attic with its document",
                     asset)

    # ------------------------------------------------------------ run

    def run(self, checks) -> None:
        with ThreadPoolExecutor(max_workers=2) as pool:
            # The two git greps are the slow part; they run while Markdown is parsed.
            if "code-to-docs" in checks:
                self._code_hits = pool.submit(self.code_ref_hits)
            if "assets" in checks:
                self._mentions = pool.submit(self.asset_mentions, self.asset_entries())
            self._run(checks)

    def _run(self, checks) -> None:
        self.collect_links()
        table = {
            "links": self.check_links,
            "code-to-docs": self.check_code_to_docs,
            "docs-to-code": self.check_docs_to_code,
            "values": self.check_values,
            "genre": self.check_genre,
            "reachability": self.check_reachability,
            "assets": self.check_assets,
        }
        for name in CORE_CHECKS:
            if name in table and name in checks:
                table[name]()
        for plugin_check in self.plugin_checks:
            plugin_check(self.ctx)
        self.stats["documents"] = len([p for p in self.md_files() if self.inside(p, self.cfg.docs)])
        # Checks produce violations of neighbouring kinds (a line link found while
        # checking links). Keep only kinds that were asked for.
        allowed = set(checks) | {v.check for v in self.violations if v.check not in CORE_CHECKS}
        self.violations = [v for v in self.violations if v.check in allowed]


# ---------------------------------------------------------------------- baseline


def baseline_counts(raw: str) -> Counter:
    counts = Counter()
    if not raw.strip():
        return counts
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise WardenError(f"baseline is not valid JSON: {exc}")
    for entry in data.get("entries", []):
        counts[(entry["check"], entry["file"], entry["key"])] += int(entry.get("count", 1))
    return counts


def baseline_text(counts: Counter) -> str:
    entries = [
        {"check": c, "file": f, "key": k, "count": n}
        for (c, f, k), n in sorted(counts.items())
        if n > 0
    ]
    return json.dumps({"version": 1, "entries": entries}, ensure_ascii=False, indent=2) + "\n"


def apply_baseline(warden: Warden, checks: set) -> list:
    """Violations not covered by the baseline, plus stale and grown baseline entries."""
    path = warden.cfg.baseline
    base = baseline_counts(warden.snap.read_text(path)) if warden.snap.is_file(path) else Counter()
    known = set(checks) | {v.check for v in warden.violations}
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
        head = run_git(warden.root, ["show", f"HEAD:{path}"], ok=(0, 128))
        head_counts = baseline_counts(text(head)) if head else Counter()
        for ident, count in sorted(base.items()):
            if count > head_counts.get(ident, 0):
                check, file, key = ident
                errors.append(Violation(
                    "baseline", path, 1, f"baseline grew: [{check}] {file}: {key}",
                    f"the baseline may only shrink; while adopting the rules, commit with {ADOPTING_ENV}=1",
                    f"grew\t{check}\t{file}\t{key}"))
    return errors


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
        print(f"  local results, not in git ({len(warden.local_results)}): " + "; ".join(warden.local_results[:5])
              + (" …" if len(warden.local_results) > 5 else ""))
    for kind, items in sorted(warden.unchecked.items()):
        print(f"  not checked, {kind} ({len(items)}): " + "; ".join(items[:5]) + (" …" if len(items) > 5 else ""))


# ---------------------------------------------------------------------- commands


def find_root(start: str) -> str:
    out = run_git(start, ["rev-parse", "--show-toplevel"])
    return text(out).strip()


def command_check(args, root: str) -> int:
    warden = Warden(root, args.staged, args.config)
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
    unknown = checks - set(CORE_CHECKS)
    if unknown:
        raise WardenError(f"{SETTINGS_FILE}: unknown checks in enabled: {', '.join(sorted(unknown))}")
    warden.run(checks)
    if args.accept_baseline:
        if warden.snap.staged:
            raise WardenError("--accept-baseline works on the working tree, not with --staged")
        path = os.path.join(root, warden.cfg.baseline)
        old = Counter()
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                old = baseline_counts(fh.read())
        new = Counter(v.ident() for v in warden.violations)
        grown = [k for k, n in new.items() if n > old.get(k, 0)]
        if grown and not args.adopting:
            print("New violations, not recorded. Fix them; use --adopting only while adopting the rules:")
            print_violations([v for v in warden.violations if v.ident() in set(grown)])
            return 1
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(baseline_text(new))
        print(f"baseline: {sum(new.values())} violation(s) recorded in {warden.cfg.baseline}")
        return 0
    errors = apply_baseline(warden, checks)
    if errors:
        print_violations(errors)
    if not args.quiet or errors:
        print_summary(warden, len(errors))
    return 1 if errors else 0


def command_generate(args, root: str) -> int:
    warden = Warden(root, False, args.config)
    changed = 0
    for path in warden.md_files():
        if warden.in_attic(path):
            continue
        doc = warden.doc(path)
        blocks = [m for m in doc.markers if not m.closing and m.kind.startswith("generated:")]
        if not blocks:
            continue
        lines = list(doc.lines)
        for marker in reversed(blocks):
            end = warden.block_end(doc, marker)
            rendered = normalise_block(warden.render(marker.kind.split(":", 1)[1]))
            lines[marker.line:end - 1] = rendered.split("\n") if rendered else []
        new = "\n".join(lines)
        if new != "\n".join(doc.lines):
            with open(os.path.join(root, path), "w", encoding="utf-8") as fh:
                fh.write(new)
            print(f"updated {path}")
            changed += 1
    print(f"{changed} document(s) updated")
    return 0


def command_assets(args, root: str) -> int:
    warden = Warden(root, False, args.config)
    warden.collect_links()
    assets = warden.asset_entries()
    unused = sorted(assets - warden.used_assets(assets))
    for path in unused:
        print(path)
    if args.delete and unused:
        run_git(root, ["rm", "-q", "--"] + unused)
        print(f"removed {len(unused)} unused asset(s) with git rm")
    elif not unused:
        print("no unused assets")
    return 0


SHIM = """#!/bin/sh
{mark}: checks the documentation in what is being committed.
# Installed by `warden.py install-hooks`. The logic lives in {script}.
dir=$(dirname "$0")
if [ -x "$dir/{name}.local" ]; then "$dir/{name}.local" "$@" || exit $?; fi
root=$(git rev-parse --show-toplevel) || exit 1
exec python3 "$root/{script}" --staged --quiet
"""


def command_install_hooks(args, root: str) -> int:
    hooks = text(run_git(root, ["rev-parse", "--git-path", "hooks"])).strip()
    hooks = hooks if os.path.isabs(hooks) else os.path.join(root, hooks)
    script = os.path.relpath(os.path.realpath(__file__), os.path.realpath(root))
    if script.startswith(".."):
        raise WardenError("warden.py must live inside the repository it checks")
    os.makedirs(hooks, exist_ok=True)
    for name in ("pre-commit", "pre-merge-commit"):
        path = os.path.join(hooks, name)
        local = path + ".local"
        if os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as fh:
                existing = fh.read()
            if HOOK_MARK not in existing:
                if os.path.exists(local):
                    raise WardenError(f"both {path} and {local} exist; merge them by hand")
                os.rename(path, local)
                print(f"kept the existing {name} hook as {name}.local; the shim runs it first")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(SHIM.format(mark=HOOK_MARK, script=script.replace(os.sep, "/"), name=name))
        os.chmod(path, 0o755)
        print(f"installed {path}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="warden.py",
        description="docs-warden: checks that documentation stays findable and true to the code.",
    )
    parser.add_argument("command", nargs="?", default="check",
                        choices=["check", "generate", "assets", "install-hooks"])
    parser.add_argument("--staged", action="store_true", help="check the staged version (for the hook)")
    parser.add_argument("--quiet", action="store_true", help="print nothing when there are no errors")
    parser.add_argument("--report", action="store_true", help="print every violation of every check; never fail")
    parser.add_argument("--accept-baseline", action="store_true", help="record the current violations")
    parser.add_argument("--adopting", action="store_true", help="allow --accept-baseline to add violations")
    parser.add_argument("--delete", action="store_true", help="with assets: remove unused assets with git rm")
    parser.add_argument("--root", help="repository to check (default: the one containing the current directory)")
    parser.add_argument("--config", help=f"settings file to use instead of {SETTINGS_FILE}")
    parser.add_argument("--version", action="version", version=f"docs-warden {VERSION}")
    args = parser.parse_args(argv)
    try:
        root = find_root(args.root or os.getcwd())
        commands = {
            "check": command_check,
            "generate": command_generate,
            "assets": command_assets,
            "install-hooks": command_install_hooks,
        }
        return commands[args.command](args, root)
    except WardenError as exc:
        print(f"docs-warden: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

"""Codebase index + ranked shortlist (R-024, plan G2d) — stdlib only.

The wisdom stage should not read the repo blind. This module builds a
small, inspectable index of the codebase and ranks files for a query:

  * per file: path, LOC, content hash (sha256), last-touched commit
    (via an injectable `git log` seam — never a hard subprocess dependency),
  * an **import graph from `ast`** for Python files (stdlib parser, no
    third-party anything), resolved to in-repo paths,
  * a **keyword inverted index** over tokenized identifiers and comments.

Staleness is hash-based: `load_or_build` recomputes the tree hash (sha256
over sorted `path:filehash` pairs) and rebuilds only when it differs —
the wisdom stage pays the walk, not the re-tokenization, on an unchanged
tree.

**What this is NOT:** embeddings or vector memory. Stdlib-only means
keyword + AST retrieval; the quality ceiling is named here so nobody
oversells it — this is a *shortlist ranker*, not semantic search. The
`rank_fn` seam (injectable ranking function) is the documented upgrade
path: when a real agent or an embedding model is wired, it slots in
without the callers moving. Org memory beyond the repo (Slack/Jira/Notion)
is org-scale and out of scope (§7).

Determinism is a contract: same tree + same query -> same order, always
(ties break on path). Provenance: the ranking the wisdom stage used is
recorded by the runner (tree hash + selected paths) — a shortlist that
cannot be traced is a shortlist nobody can audit.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Callable

INDEX_VERSION = 1
INDEX_DIR = os.path.join("factory", ".index")
INDEX_NAME = "index.json"

#: Directories never indexed: VCS, caches, dependency trees, build output,
#: generated evidence (run artifacts are prose history, not codebase), and
#: the index's own home.
DEFAULT_SKIP_DIRS = frozenset({
    ".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".tox", "dist", "build", ".next",
    ".nuxt", "target", "out", "coverage", ".factory", ".index", "evidence",
})

#: Skip anything bigger (binary-ish, or a data dump — not source).
MAX_FILE_BYTES = 1024 * 1024

#: Shortlist defaults.
DEFAULT_LIMIT = 8
#: How many top keyword hits seed the import-adjacency bonus.
ADJACENCY_SEEDS = 5
ADJACENCY_BONUS = 0.5
ADJACENCY_CAP = 2.0

_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*|[0-9][A-Za-z0-9_]*")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_STOPWORDS = frozenset({
    "the", "and", "for", "not", "with", "from", "this", "that", "are",
    "was", "has", "have", "will", "can", "you", "all", "out", "its",
    "into", "over", "than", "then", "but", "our", "how", "why", "what",
    "when", "does", "done", "one", "two", "any", "each", "some", "they",
    "them", "their", "there", "these", "those", "import", "return",
})


class IndexError_(ValueError):
    """The index cannot be built or read (named, never silent)."""


def tokenize(text: str) -> list[str]:
    """Deterministic keyword extraction: identifiers, comments, prose.

    Lowercased, snake_case and camelCase split, >=3 chars, stopwords out.
    Order follows first appearance; duplicates are kept (the caller counts
    document frequency, not in-file frequency).
    """
    out: list[str] = []
    for match in _TOKEN_RE.findall(text):
        for part in _CAMEL_RE.split(match):
            for word in part.split("_"):
                word = word.lower()
                if len(word) >= 3 and word not in _STOPWORDS:
                    out.append(word)
    return out


def _iter_files(root: str, skip_dirs: frozenset[str]):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for name in sorted(filenames):
            yield os.path.join(dirpath, name)


def _file_sha(path: str) -> str | None:
    """sha256 of the file's bytes, or None when unreadable/too large."""
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def default_last_commit(root: str) -> Callable[[str], tuple[str, str] | None]:
    """The real `git log` seam: path -> (sha, iso-date) or None.

    One subprocess per file, best-effort: a repo without git (or a file
    never committed) yields None — the index records the gap, it does not
    invent recency. Tests inject their own callable.
    """
    def last_commit(rel_path: str) -> tuple[str, str] | None:
        try:
            proc = subprocess.run(
                ["git", "-C", root, "log", "-1", "--format=%H\t%cI",
                 "--", rel_path],
                capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        line = (proc.stdout or "").strip()
        if not line:
            return None
        parts = line.split("\t")
        return (parts[0], parts[1] if len(parts) > 1 else "")
    return last_commit


def _extract_imports(rel_path: str, source: str) -> list[str]:
    """Absolute + relative Python imports from `ast` (stdlib parser).

    Returns raw module names (dots); resolution to in-repo paths happens
    in `build_index` once the file set is known. A file that does not
    parse still gets tokenized — the index degrades, it does not die.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    names: list[str] = []
    pkg_dir = os.path.dirname(rel_path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative: resolve against the file's package
                base_parts = pkg_dir.replace(os.sep, "/").split("/")
                keep = len(base_parts) - (node.level - 1)
                base = ".".join(p for p in base_parts[:max(keep, 0)] if p)
                module = f"{base}.{node.module}" if (base and node.module) \
                    else (node.module or base)
                names.append(module)
                names.extend(f"{module}.{alias.name}" for alias in node.names
                             if alias.name and not alias.name.startswith("_"))
            elif node.module:
                names.append(node.module)
                # `from pkg import rollup` imports the SUBMODULE, not just
                # the package — both resolutions are candidates.
                names.extend(f"{node.module}.{alias.name}"
                             for alias in node.names
                             if alias.name and not alias.name.startswith("_"))
    return names


def _resolve(module: str, known: set[str]) -> str | None:
    """Map a module name to an in-repo file path, when one exists."""
    stem = module.replace(".", "/")
    for candidate in (stem + ".py", stem + "/__init__.py"):
        if candidate in known:
            return candidate
    return None


def build_index(root: str,
                last_commit: Callable[[str], tuple[str, str] | None] | None = None,
                skip_dirs: frozenset[str] = DEFAULT_SKIP_DIRS,
                now: str = "") -> dict:
    """Scan + tokenize `root` into the index document.

    `last_commit` (path -> (sha, date) | None) is injectable; None means
    commits are recorded as unknown rather than guessed. The tree hash
    covers CONTENT only — a new commit that changes nothing leaves the
    index valid (staleness is about the code the agent will read).
    """
    last_commit = last_commit or (lambda path: None)
    files: dict[str, dict] = {}
    texts: dict[str, str] = {}
    for abs_path in _iter_files(root, skip_dirs):
        rel = os.path.relpath(abs_path, root).replace(os.sep, "/")
        sha = _file_sha(abs_path)
        if sha is None:
            continue
        try:
            with open(abs_path, "rb") as fh:
                raw = fh.read()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            files[rel] = {"sha": sha, "loc": 0, "lang": "binary",
                          "commit": None, "imports": []}
            continue
        texts[rel] = text
        files[rel] = {
            "sha": sha,
            "loc": text.count("\n") + (1 if text and not text.endswith("\n") else 0),
            "lang": "python" if rel.endswith(".py") else os.path.splitext(rel)[1].lstrip(".") or "text",
            "commit": None,
            "imports": [],
        }
    known = set(files)
    for rel, text in texts.items():
        if files[rel]["lang"] == "python":
            modules = _extract_imports(rel, text)
            resolved = sorted({r for m in modules
                               if (r := _resolve(m, known))})
            files[rel]["imports"] = resolved
        commit = last_commit(rel)
        if commit:
            files[rel]["commit"] = list(commit)
    keywords: dict[str, list[str]] = {}
    for rel, text in sorted(texts.items()):
        # identifiers + comments AND the path segments themselves: a query
        # for "rollup" should surface pkg/rollup.py without the word ever
        # appearing in its contents.
        for token in set(tokenize(text)) | set(tokenize(rel)):
            keywords.setdefault(token, []).append(rel)
    for paths in keywords.values():
        paths.sort()
    tree = tree_hash(files)
    return {
        "version": INDEX_VERSION,
        "built_at": now,
        "tree_hash": tree,
        "root": os.path.abspath(root),
        "files": files,
        "keywords": keywords,
        "stats": {"files": len(files), "tokens": len(keywords)},
    }


def tree_hash(files: dict[str, dict]) -> str:
    """sha256 over sorted `path:filehash` lines — the staleness key."""
    payload = "\n".join(f"{path}:{info['sha']}"
                        for path, info in sorted(files.items()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def scan_tree(root: str, skip_dirs: frozenset[str] = DEFAULT_SKIP_DIRS
              ) -> tuple[str, dict[str, str]]:
    """(tree_hash, {path: sha}) without tokenizing — the cheap staleness check."""
    files: dict[str, str] = {}
    for abs_path in _iter_files(root, skip_dirs):
        rel = os.path.relpath(abs_path, root).replace(os.sep, "/")
        sha = _file_sha(abs_path)
        if sha is not None:
            files[rel] = sha
    return tree_hash({p: {"sha": s} for p, s in files.items()}), files


class IndexStore:
    """Load-or-build against `factory/.index/index.json`, hash-staleness."""

    def __init__(self, root: str = ".", path: str | None = None,
                 last_commit: Callable[[str], tuple[str, str] | None] | None = None,
                 skip_dirs: frozenset[str] = DEFAULT_SKIP_DIRS) -> None:
        self.root = root
        self.path = path or os.path.join(root, INDEX_DIR, INDEX_NAME)
        self.last_commit = last_commit
        self.skip_dirs = skip_dirs

    def load(self) -> dict | None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                doc = json.load(fh)
        except OSError:
            return None
        except json.JSONDecodeError:
            return None  # corrupt cache -> rebuild, never fail the run
        if not isinstance(doc, dict) or doc.get("version") != INDEX_VERSION:
            return None
        return doc

    def load_or_build(self, force: bool = False, now: str = "") -> tuple[dict, bool]:
        """(index, built). `built=True` means the tree changed and we re-walked."""
        if not force:
            current_hash, current_files = scan_tree(self.root, self.skip_dirs)
            cached = self.load()
            if (cached and cached.get("tree_hash") == current_hash
                    and set((cached.get("files") or {})) == set(current_files)):
                return cached, False
        index = build_index(self.root, last_commit=self.last_commit,
                            skip_dirs=self.skip_dirs, now=now)
        self.save(index)
        return index, True

    def save(self, index: dict) -> None:
        parent = os.path.dirname(self.path)
        os.makedirs(parent, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(index, fh, sort_keys=True)
        os.replace(tmp, self.path)


@dataclass(frozen=True)
class Match:
    path: str
    score: float
    why: tuple[str, ...]


def _reverse_edges(files: dict[str, dict]) -> dict[str, list[str]]:
    rev: dict[str, list[str]] = {}
    for path, info in files.items():
        for target in info.get("imports", []):
            rev.setdefault(target, []).append(path)
    return rev


def default_rank(index: dict, tokens: list[str],
                 limit: int = DEFAULT_LIMIT) -> list[Match]:
    """The documented ranking: keyword IDF + import-adjacency bonus.

    score(file) = Σ idf(token) over query tokens present in the file,
    idf(t) = ln(1 + N/df(t)) — rare tokens matter more. Then files
    adjacent (imports or imported-by) to the top-k keyword hits get a
    capped +0.5 bonus each. Ties break on path: same tree, same query,
    same order — always.
    """
    files = index.get("files") or {}
    keywords = index.get("keywords") or {}
    if not files or not tokens:
        return []
    total = len(files)
    scores: dict[str, float] = {}
    why: dict[str, list[str]] = {}

    def bump(path: str, delta: float, reason: str) -> None:
        scores[path] = scores.get(path, 0.0) + delta
        bucket = why.setdefault(path, [])
        if reason not in bucket:
            bucket.append(reason)

    for token in sorted(set(tokens)):
        hits = keywords.get(token)
        if not hits:
            continue
        idf = math.log(1.0 + total / len(hits))
        for path in hits:
            bump(path, idf, f"keyword:{token}")
    if not scores:
        return []
    # import adjacency around the strongest keyword hits
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    seeds = [p for p, _ in ranked[:ADJACENCY_SEEDS]]
    rev = _reverse_edges(files)
    bonus: dict[str, float] = {}
    for seed in seeds:
        neighbours = list(files.get(seed, {}).get("imports", [])) \
            + rev.get(seed, [])
        for nb in neighbours:
            if nb == seed or nb not in files:
                continue
            bonus[nb] = min(bonus.get(nb, 0.0) + ADJACENCY_BONUS, ADJACENCY_CAP)
    for path, amount in bonus.items():
        bump(path, amount, f"import-adjacent")
    ordered = sorted(scores.items(), key=lambda kv: (-round(kv[1], 6), kv[0]))
    return [Match(path=p, score=round(s, 6), why=tuple(why.get(p, ())))
            for p, s in ordered[:max(limit, 0)]]


def shortlist(index: dict, query: str, limit: int = DEFAULT_LIMIT,
              rank_fn: Callable[[dict, list[str], int], list[Match]] | None = None
              ) -> list[Match]:
    """Ranked files for a query. `rank_fn(index, tokens, limit) -> [Match]`
    is the injectable seam: swap in model-based ranking later without the
    callers moving (the documented upgrade path — see module docstring)."""
    tokens = tokenize(query or "")
    if not tokens or limit <= 0:
        return []
    ranker = rank_fn or default_rank
    return ranker(index, tokens, limit)


def render_shortlist(matches: list[Match]) -> str:
    """The prompt-facing rendering: paths + scores + why. No raw content."""
    if not matches:
        return "(no ranked matches — the query found nothing in the index)"
    return "\n".join(f"- {m.path} (score {m.score:.3f}; {', '.join(m.why)})"
                     for m in matches)

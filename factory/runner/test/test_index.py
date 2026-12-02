"""Codebase index tests (R-024, plan G2d) — offline, fixture repos only.

What is proven here: the import graph comes from `ast` and resolves to
in-repo paths (including `from pkg import submodule` and relative
imports); content hashes and the tree hash drive staleness (unchanged
tree -> no rebuild, changed file -> rebuild, corrupt cache -> rebuild);
shortlists are deterministic (same tree + query -> same order, always);
keyword relevance and the import-adjacency bonus behave; the `rank_fn`
seam is honoured; the `git log` seam is injectable and never raises.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from factory.runner.index import (
    DEFAULT_SKIP_DIRS,
    INDEX_NAME,
    Match,
    IndexStore,
    build_index,
    default_last_commit,
    default_rank,
    render_shortlist,
    scan_tree,
    shortlist,
    tokenize,
)


class TokenizeTests(unittest.TestCase):
    def test_snake_and_camel_split(self) -> None:
        tokens = tokenize("build_digest_idempotent buildDigestIdempotent")
        self.assertIn("digest", tokens)
        self.assertIn("idempotent", tokens)
        self.assertIn("build", tokens)
        self.assertNotIn("builddigest", tokens)

    def test_length_and_stopwords(self) -> None:
        tokens = tokenize("the and for x y ok digesting")
        self.assertNotIn("the", tokens)
        self.assertNotIn("ok", tokens)   # too short
        self.assertIn("digesting", tokens)

    def test_deterministic_order(self) -> None:
        text = "zz alpha mm alpha beta"
        self.assertEqual(tokenize(text), tokenize(text))


class BuildIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.write("pkg/__init__.py", "")
        self.write("pkg/digest.py",
                   "from pkg import rollup\n"
                   "from . import helper\n"
                   "import pkg.rollup\n"
                   "\n\n"
                   "def build_digest_idempotent(entries):\n"
                   "    # digest rollup idempotency\n"
                   "    return rollup.aggregate(helper.x) + helper.y\n")
        self.write("pkg/rollup.py",
                   "def aggregate(entries):\n"
                   "    # weekly aggregation counter\n"
                   "    return len(entries)\n")
        self.write("pkg/helper.py", "x = 1\ny = 2\n")
        self.write("docs/notes.md", "# Digest notes\n\nThe digest job.\n")

    def write(self, rel: str, text: str) -> str:
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    def test_per_file_entries(self) -> None:
        index = build_index(self.tmp, now="t0")
        files = index["files"]
        self.assertEqual(sorted(files), ["docs/notes.md", "pkg/__init__.py",
                                         "pkg/digest.py", "pkg/helper.py",
                                         "pkg/rollup.py"])
        digest = files["pkg/digest.py"]
        self.assertEqual(digest["lang"], "python")
        self.assertEqual(digest["loc"], 8)
        self.assertEqual(len(digest["sha"]), 64)
        self.assertIsNone(digest["commit"], "no git seam -> unknown, not guessed")
        self.assertEqual(files["docs/notes.md"]["lang"], "md")

    def test_import_graph_resolves_in_repo_modules(self) -> None:
        index = build_index(self.tmp)
        # `from pkg import rollup` is TWO honest edges: the package
        # (importing pkg runs its __init__) and the submodule.
        self.assertEqual(index["files"]["pkg/digest.py"]["imports"],
                         ["pkg/__init__.py", "pkg/helper.py",
                          "pkg/rollup.py"])
        self.assertEqual(index["files"]["pkg/rollup.py"]["imports"], [])

    def test_skip_dirs_and_binary(self) -> None:
        self.write("__pycache__/digest.cpython-313.py", "x = 1\n")
        self.write("evidence/runs/run-1/run-log.md", "old runs are not code\n")
        self.write("factory/.index/index.json", '{"stale": true}')
        with open(os.path.join(self.tmp, "blob.bin"), "wb") as fh:
            fh.write(b"\xff\xfe\x00binary")
        index = build_index(self.tmp)
        self.assertNotIn("__pycache__/digest.cpython-313.py", index["files"])
        self.assertNotIn("evidence/runs/run-1/run-log.md", index["files"])
        self.assertNotIn("factory/.index/index.json", index["files"])
        self.assertIn("blob.bin", index["files"])
        self.assertEqual(index["files"]["blob.bin"]["lang"], "binary")

    def test_unparsable_python_still_indexed(self) -> None:
        self.write("pkg/broken.py", "def ((( :\n")
        index = build_index(self.tmp)
        self.assertIn("pkg/broken.py", index["files"])
        self.assertEqual(index["files"]["pkg/broken.py"]["imports"], [])

    def test_injected_last_commit_is_recorded(self) -> None:
        commits = {"pkg/digest.py": ("cafe1234", "2026-12-01T10:00:00Z")}
        index = build_index(self.tmp,
                            last_commit=lambda p: commits.get(p))
        self.assertEqual(index["files"]["pkg/digest.py"]["commit"],
                         ["cafe1234", "2026-12-01T10:00:00Z"])
        self.assertIsNone(index["files"]["pkg/rollup.py"]["commit"])

    def test_keywords_include_identifiers_comments_and_paths(self) -> None:
        index = build_index(self.tmp)
        kw = index["keywords"]
        self.assertIn("digest", kw)          # identifier + comment + path
        self.assertIn("idempotency", kw)     # comment
        self.assertIn("aggregate", kw)       # docstring-free identifier
        self.assertIn("rollup", kw)          # path segment
        for paths in kw.values():
            self.assertEqual(paths, sorted(paths))

    @unittest.skipUnless(shutil.which("git"), "git not on PATH")
    def test_default_last_commit_against_a_real_repo(self) -> None:
        repo = os.path.join(self.tmp, "gitrepo")
        os.makedirs(repo)
        run = lambda *a: subprocess.run(["git", "-C", repo, *a],
                                        capture_output=True, text=True,
                                        check=True)
        run("init", "-q")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit",
            "--allow-empty", "-q", "-m", "seed")
        with open(os.path.join(repo, "f.py"), "w") as fh:
            fh.write("x = 1\n")
        run("add", "f.py")
        run("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
            "-m", "touch f")
        last = default_last_commit(repo)
        got = last("f.py")
        self.assertIsNotNone(got)
        sha, date = got
        self.assertEqual(len(sha), 40)
        self.assertTrue(date)
        self.assertIsNone(last("never-committed.py"))
        # a directory without git yields None, never raises
        self.assertIsNone(default_last_commit(self.tmp)("pkg/digest.py"))


class StalenessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = IndexStore(self.tmp)
        self.write("a.py", "alpha = 1\n")
        self.write("b.py", "beta = 2\n")

    def write(self, rel: str, text: str) -> None:
        with open(os.path.join(self.tmp, rel), "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_build_once_then_cached(self) -> None:
        index, built = self.store.load_or_build(now="t1")
        self.assertTrue(built)
        again, rebuilt = self.store.load_or_build(now="t2")
        self.assertFalse(rebuilt, "unchanged tree must not rebuild")
        self.assertEqual(again["tree_hash"], index["tree_hash"])
        self.assertTrue(os.path.exists(os.path.join(
            self.tmp, "factory", ".index", INDEX_NAME)))

    def test_content_change_forces_rebuild(self) -> None:
        before, _ = self.store.load_or_build()
        old_sha = before["files"]["a.py"]["sha"]
        self.write("a.py", "alpha = 2\n")   # same file list, new content
        index, built = self.store.load_or_build()
        self.assertTrue(built)
        self.assertNotEqual(index["files"]["a.py"]["sha"], old_sha)
        # the tree hash moved, and scan_tree agrees with the new index
        current, _files = scan_tree(self.tmp)
        self.assertEqual(current, index["tree_hash"])
        self.assertNotEqual(current, before["tree_hash"])

    def test_file_added_or_removed_forces_rebuild(self) -> None:
        self.store.load_or_build()
        self.write("c.py", "gamma = 3\n")
        _index, built = self.store.load_or_build()
        self.assertTrue(built)

    def test_corrupt_cache_rebuilds_instead_of_failing(self) -> None:
        self.store.load_or_build()
        with open(self.store.path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        index, built = self.store.load_or_build()
        self.assertTrue(built)
        self.assertTrue(index["files"])

    def test_wrong_version_rebuilds(self) -> None:
        self.store.load_or_build()
        with open(self.store.path, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["version"] = 999
        with open(self.store.path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        _index, built = self.store.load_or_build()
        self.assertTrue(built)

    def test_save_is_atomic_and_clean(self) -> None:
        self.store.load_or_build()
        leftovers = [p for p in os.listdir(os.path.dirname(self.store.path))
                     if p.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_explicit_path_overrides_default_location(self) -> None:
        store = IndexStore(self.tmp,
                           path=os.path.join(self.tmp, "custom", "idx.json"))
        store.load_or_build()
        self.assertTrue(os.path.exists(store.path))
        self.assertFalse(os.path.exists(
            os.path.join(self.tmp, "factory", ".index", INDEX_NAME)))


class ShortlistTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.write("pkg/__init__.py", "")
        self.write("pkg/digest.py",
                   "from pkg import rollup\n\n\n"
                   "def build_digest(entries):\n"
                   "    # digest idempotency\n"
                   "    return rollup.aggregate(entries)\n")
        self.write("pkg/rollup.py",
                   "def aggregate(entries):\n"
                   "    # weekly aggregation counter\n"
                   "    return len(entries)\n")
        self.write("docs/readme.md", "# Project\n\nGeneral notes.\n")
        self.index = build_index(self.tmp)

    def write(self, rel: str, text: str) -> None:
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_relevance_ranks_the_hit_first(self) -> None:
        matches = shortlist(self.index, "digest idempotency")
        self.assertEqual(matches[0].path, "pkg/digest.py")
        self.assertGreater(matches[0].score, 0)
        self.assertTrue(any(w.startswith("keyword:") for w in matches[0].why))

    def test_determinism_same_query_same_order(self) -> None:
        first = shortlist(self.index, "digest rollup aggregation entries")
        second = shortlist(self.index, "digest rollup aggregation entries")
        self.assertEqual([(m.path, m.score) for m in first],
                         [(m.path, m.score) for m in second])

    def test_import_adjacency_lifts_neighbours(self) -> None:
        # "aggregation" appears ONLY in rollup.py's comment; digest.py
        # imports rollup, so adjacency (not keywords) must surface it
        matches = shortlist(self.index, "aggregation")
        paths = [m.path for m in matches]
        self.assertEqual(paths[0], "pkg/rollup.py")
        self.assertIn("pkg/digest.py", paths)
        digest = next(m for m in matches if m.path == "pkg/digest.py")
        self.assertTrue(any("import-adjacent" in w for w in digest.why),
                        digest.why)
        self.assertFalse(any(w.startswith("keyword:") for w in digest.why),
                         "digest.py has no keyword hit — bonus only")

    def test_limit_and_empty_query(self) -> None:
        self.assertEqual(shortlist(self.index, "digest", limit=1),
                         shortlist(self.index, "digest", limit=1)[:1])
        self.assertEqual(shortlist(self.index, ""), [])
        self.assertEqual(shortlist(self.index, "digest", limit=0), [])
        self.assertEqual(shortlist(self.index, "xyzzy-not-present"), [])

    def test_rank_fn_seam_is_used(self) -> None:
        seen = {}

        def fake_rank(index, tokens, limit):
            seen["tokens"] = tokens
            seen["limit"] = limit
            return [Match(path="pkg/rollup.py", score=99.0,
                          why=("injected",))]

        matches = shortlist(self.index, "digest", limit=3,
                            rank_fn=fake_rank)
        self.assertEqual(matches[0].path, "pkg/rollup.py")
        self.assertEqual(seen["limit"], 3)
        self.assertIn("digest", seen["tokens"])

    def test_default_rank_on_empty_index(self) -> None:
        self.assertEqual(default_rank({"files": {}, "keywords": {}},
                                      ["digest"]), [])

    def test_render(self) -> None:
        matches = shortlist(self.index, "digest")
        text = render_shortlist(matches)
        self.assertIn("pkg/digest.py", text)
        self.assertIn("score", text)
        self.assertIn("(no ranked matches", render_shortlist([]))


if __name__ == "__main__":
    unittest.main()

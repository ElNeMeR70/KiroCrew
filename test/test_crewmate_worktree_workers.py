# SPDX-License-Identifier: Apache-2.0
"""An edition can give each Bot worker its own worktree, set it up, and tidy up after it.

``AgentRuntime.worker_worktree_subpath(repo)`` names where each worker's own
worktree goes, below ``worktrees/<slug>/workers/<worker>/``; ``prepare_worktree``
runs after each ``git worktree add`` the gateway makes and ``release_worktree``
after each ``git worktree remove``. A worker's own worktrees go when its session
is closed or its Bot is deleted, and only the ones that hold nothing a removal
would lose. What a close does while other work runs in the worker's folder is
covered in ``test_crewmate_worktree_close``, the shared per-Bot layout in
``test_crewmate_worktree``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import subprocess
from types import SimpleNamespace

import pytest
from crewmate_worktree_helpers import (  # noqa: F401 - fixtures
    _commit_in,
    _git,
    _init,
    edition_runtime_fixture,
    git_here_fixture,
    repo_fixture,
)
from test_crewmate_worktree import _scope_env

from kiro_crew import crewmate_worktree as cw
from kiro_crew.platform.defaults import DefaultAgentRuntime

#: Ceiling that only turns a hang into a named failure; every wait here is on a signal.
_HANG_SECS = 60.0


class _PerWorker(DefaultAgentRuntime):
    """A build that needs ``<workspace root>/src/<package>``, the root holding a marker file."""

    def __init__(self, subpath=None, fail_prepare: bool = False) -> None:
        self.subpath = subpath
        self.fail_prepare = fail_prepare
        self.prepared: list[tuple[str, str]] = []
        self.released: list[tuple[str, str]] = []

    def worker_worktree_subpath(self, repo: str):
        return self.subpath if self.subpath is not None else ("src", os.path.basename(repo))

    def prepare_worktree(self, repo: str, path: str) -> None:
        if self.fail_prepare:
            raise RuntimeError("no build workspace")
        self.prepared.append((repo, path))
        if cw.WORKERS_DIR in path.split(os.sep):
            root = os.path.dirname(os.path.dirname(path))
            with open(os.path.join(root, "packageInfo"), "w", encoding="utf-8") as fh:
                fh.write("workspace\n")

    def release_worktree(self, repo: str, path: str) -> None:
        self.released.append((repo, path))
        root = os.path.dirname(os.path.dirname(path))
        if cw.WORKERS_DIR in path.split(os.sep) and not os.listdir(os.path.dirname(path)):
            os.remove(os.path.join(root, "packageInfo"))


def test_each_worker_gets_its_own_worktree_and_branch_at_the_editions_layout(
    repo, tmp_path, edition_runtime
):
    runtime = _PerWorker()
    edition_runtime(runtime)
    ws = str(tmp_path / "ws-atlas")
    real = os.path.realpath(repo)

    first = cw.ensure("atlas", ws, os.path.join(repo, "docs"), worker="w1")
    second = cw.ensure("atlas", ws, repo, worker="w2")

    root = os.path.join(os.path.realpath(ws), "worktrees", "atlas", "workers")
    assert first.path == os.path.join(root, "w1", "src", "tasklog")
    assert first.branch == "crew/atlas/w1/tasklog"
    assert first.cwd == os.path.join(first.path, "docs")
    assert second.path == os.path.join(root, "w2", "src", "tasklog")
    assert second.branch == "crew/atlas/w2/tasklog"
    assert _git(first.path, "branch", "--show-current") == "crew/atlas/w1/tasklog"
    assert runtime.prepared == [(real, first.path), (real, second.path)]
    # Reused as the worker left it: no second add, so no second prepare.
    assert cw.ensure("atlas", ws, repo, worker="w1").path == first.path
    assert len(runtime.prepared) == 2
    # A caller that is no worker still gets the Bot's shared worktree.
    shared = cw.ensure("atlas", ws, repo)
    assert shared.path == cw.path_for(ws, "atlas", repo) and shared.branch == "crew/atlas/tasklog"
    # Both layouts map back to the checkout for the repository's AWS profile binding.
    assert cw.source_path(first.cwd) == os.path.join(real, "docs")
    assert cw.source_path(shared.path) == real


def test_the_public_build_keeps_one_shared_worktree_and_hooks_that_do_nothing(repo):
    runtime = DefaultAgentRuntime()
    assert runtime.worker_worktree_subpath(repo) is None
    assert runtime.prepare_worktree(repo, "/x") is None
    assert runtime.release_worktree(repo, "/x") is None


def test_a_workers_turn_moves_into_its_own_worktree(repo, tmp_path, monkeypatch, edition_runtime):
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    scope, config = _scope_env(monkeypatch, ws)
    monkeypatch.setattr(scope, "_worker_crewmate", lambda _c, _e: "Atlas")
    state = SimpleNamespace(sessions=SimpleNamespace(get_provider=lambda _k: None))
    slot = SimpleNamespace(project=repo, key="w1", _dirty=False)

    out = asyncio.run(scope.scope_worker_turn(state, slot, config, None, f"edit {repo}/docs"))

    expected = os.path.join(cw.worker_path_for(ws, "atlas", "w1", ("src", "tasklog")), "docs")
    assert out == expected and slot.project == expected
    assert _git(expected, "branch", "--show-current") == "crew/atlas/w1/tasklog"


@pytest.mark.parametrize(
    "answer", [(), ("..",), ("a/b",), ("a", "b", "c", "d"), "src", ("src", 3), ["x y"]]
)
def test_an_answer_that_is_not_a_layout_keeps_the_shared_worktree(
    repo, tmp_path, edition_runtime, answer, caplog
):
    edition_runtime(_PerWorker(subpath=answer))
    ws = str(tmp_path / "ws-atlas")
    with caplog.at_level(logging.WARNING, logger=cw.logger.name):
        found = cw.ensure("atlas", ws, repo, worker="w1")
    assert found.path == cw.path_for(ws, "atlas", repo)
    assert "is not a layout" in caplog.text


def test_an_edition_that_cannot_answer_keeps_the_shared_worktree(repo, tmp_path, edition_runtime):
    class _Raises(DefaultAgentRuntime):
        def worker_worktree_subpath(self, repo: str):
            raise RuntimeError("boom")

    class _Older:  # written before these methods existed
        def works_in_place(self, repo: str) -> bool:
            return False

    for slug, runtime in (("atlas", _Raises()), ("briar", _Older())):
        edition_runtime(runtime)
        ws = str(tmp_path / f"ws-{slug}")
        assert cw.ensure(slug, ws, repo, worker="w1").path == cw.path_for(ws, slug, repo)


def test_a_failed_prepare_undoes_the_add_and_a_later_turn_tries_again(
    repo, tmp_path, edition_runtime
):
    runtime = _PerWorker(fail_prepare=True)
    edition_runtime(runtime)
    ws = str(tmp_path / "ws-atlas")
    dest = cw.worker_path_for(ws, "atlas", "w1", ("src", "tasklog"))

    with pytest.raises(cw.WorktreeRefused, match="could not prepare"):
        cw.ensure("atlas", ws, repo, worker="w1")
    assert not os.path.exists(dest)
    assert _git(repo, "branch", "--list", "crew/*") == ""
    assert dest not in _git(repo, "worktree", "list")

    runtime.fail_prepare = False
    assert cw.ensure("atlas", ws, repo, worker="w1").path == dest
    assert runtime.prepared == [(os.path.realpath(repo), dest)]


def test_a_workers_close_removes_only_its_own_clean_worktrees(repo, tmp_path, edition_runtime):
    runtime = _PerWorker()
    edition_runtime(runtime)
    ws = str(tmp_path / "ws-atlas")
    other = _init(tmp_path / "shared" / "other")
    clean = cw.ensure("atlas", ws, repo, worker="w1")
    dirty = cw.ensure("atlas", ws, other, worker="w1")
    with open(os.path.join(dirty.path, "README.md"), "a", encoding="utf-8") as fh:
        fh.write("unsaved\n")
    sibling = cw.ensure("atlas", ws, repo, worker="w2")
    shared = cw.ensure("atlas", ws, repo)

    removed, kept = cw.remove_worker_worktrees(ws, "atlas", "w1")

    assert removed == [clean.path] and kept == [dirty.path]
    assert runtime.released == [(os.path.realpath(repo), clean.path)]
    assert not os.path.exists(clean.path)
    # The worker's folder stays only for the dirty worktree it still holds.
    assert os.path.exists(os.path.join(dirty.path, "README.md"))
    for path in (sibling.path, shared.path):
        assert os.path.isdir(path)
    assert _git(repo, "branch", "--list", "crew/atlas/w1/tasklog")  # branches stay

    os.remove(os.path.join(dirty.path, "README.md"))
    _git(dirty.path, "checkout", "--", "README.md")
    assert cw.remove_worker_worktrees(ws, "atlas", "w1") == ([dirty.path], [])
    assert not os.path.exists(os.path.dirname(os.path.dirname(dirty.path)))
    assert cw.remove_worker_worktrees(ws, "atlas", "nobody") == ([], [])


def _remove_workers_worktrees(ws: str, bot_deletion: bool) -> tuple[list[str], list[str]]:
    """Worker ``w1``'s worktrees removed by its close, or by deleting the Bot with no worker open."""
    if bot_deletion:
        return cw.remove_crewmate_worktrees(ws, "atlas", ())
    return cw.remove_worker_worktrees(ws, "atlas", "w1")


@pytest.mark.parametrize("bot_deletion", [False, True])
def test_removal_keeps_a_detached_worktree_whose_commit_is_on_no_branch(
    repo, tmp_path, edition_runtime, bot_deletion
):
    """``worktree remove`` drops the worktree's HEAD reflog, the commit's last reference."""
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    found = cw.ensure("atlas", ws, repo, worker="w1")
    _git(found.path, "checkout", "-q", "--detach")
    _commit_in(found.path, "orphan.txt", "a commit on no branch")
    orphan = _git(found.path, "rev-parse", "HEAD")
    assert _git(repo, "branch", "--contains", orphan) == ""
    assert _remove_workers_worktrees(ws, bot_deletion) == ([], [found.path])
    assert _git(found.path, "rev-parse", "HEAD") == orphan


@pytest.mark.parametrize("worker", ["", "w1"])
def test_bot_deletion_removes_a_clean_worktree_on_any_branch(
    repo, tmp_path, edition_runtime, worker
):
    """The Bot is gone, so no later worktree depends on the branch; the branch stays."""
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    found = cw.ensure("atlas", ws, repo, worker=worker)
    _git(found.path, "switch", "-q", "-c", "someone-elses")
    assert cw.remove_crewmate_worktrees(ws, "atlas", ()) == ([found.path], [])
    assert _git(repo, "branch", "--list", "someone-elses")


def test_removal_keeps_a_locked_worktree(repo, tmp_path, edition_runtime):
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    found = cw.ensure("atlas", ws, repo, worker="w1")
    _git(repo, "worktree", "lock", found.path)
    assert cw.remove_worker_worktrees(ws, "atlas", "w1") == ([], [found.path])
    _git(repo, "worktree", "unlock", found.path)
    assert cw.remove_worker_worktrees(ws, "atlas", "w1") == ([found.path], [])


@pytest.mark.parametrize("failure", ["exit", "timeout"])
@pytest.mark.parametrize("command", ["worktree", "status", "ls-files"])
def test_removal_keeps_a_worktree_when_a_git_read_fails(
    repo, tmp_path, monkeypatch, edition_runtime, command, failure
):
    """A check git could not answer proves nothing, so the clean worktree stays."""
    from kiro_crew.dashboard.handlers import worktree as wt

    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    found = cw.ensure("atlas", ws, repo, worker="w1")
    real_run_git = wt._run_git
    hits: list[str] = []

    def failing(args, cwd, **kw):
        if command in args and ("list" in args or command != "worktree"):
            hits.append(command)
            if failure == "timeout":
                raise subprocess.TimeoutExpired(["git", *args], 1)
            return subprocess.CompletedProcess(["git", *args], 128, "", "fatal: broken")
        return real_run_git(args, cwd, **kw)

    monkeypatch.setattr(wt, "_run_git", failing)
    assert cw.remove_worker_worktrees(ws, "atlas", "w1") == ([], [found.path])
    assert hits  # the failing read was the one asked
    assert os.path.exists(os.path.join(found.path, "README.md"))
    monkeypatch.setattr(wt, "_run_git", real_run_git)
    assert cw.remove_worker_worktrees(ws, "atlas", "w1") == ([found.path], [])


@pytest.mark.parametrize("bot_deletion", [False, True])
def test_removal_keeps_a_tracked_edit_core_ignore_stat_hides(
    repo, tmp_path, edition_runtime, bot_deletion
):
    """``core.ignoreStat=true`` hides the edit from ``worktree remove``'s own check too."""
    edition_runtime(_PerWorker())
    _git(repo, "config", "core.ignoreStat", "true")
    ws = str(tmp_path / "ws-atlas")
    found = cw.ensure("atlas", ws, repo, worker="w1")
    tracked = os.path.join(found.path, "docs", "a.md")
    with open(tracked, "w", encoding="utf-8") as fh:
        fh.write("unsaved work\n")
    assert _git(found.path, "status", "--porcelain") == ""  # the config hides the edit
    assert _remove_workers_worktrees(ws, bot_deletion) == ([], [found.path])
    with open(tracked, encoding="utf-8") as fh:
        assert fh.read() == "unsaved work\n"


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no executable bit")
@pytest.mark.parametrize("bot_deletion", [False, True])
def test_removal_keeps_an_executable_bit_core_file_mode_hides(
    repo, tmp_path, edition_runtime, bot_deletion
):
    """``core.fileMode=false`` hides a chmod from ``worktree remove``'s own check too."""
    edition_runtime(_PerWorker())
    _git(repo, "config", "core.fileMode", "false")
    ws = str(tmp_path / "ws-atlas")
    found = cw.ensure("atlas", ws, repo, worker="w1")
    tracked = os.path.join(found.path, "docs", "a.md")
    os.chmod(tracked, os.stat(tracked).st_mode | stat.S_IXUSR)
    assert _git(found.path, "status", "--porcelain") == ""  # the config hides the chmod
    assert _remove_workers_worktrees(ws, bot_deletion) == ([], [found.path])
    assert os.stat(tracked).st_mode & stat.S_IXUSR


@pytest.mark.parametrize("bot_deletion", [False, True])
def test_removal_keeps_an_untracked_file_a_status_config_hides(
    repo, tmp_path, edition_runtime, bot_deletion
):
    """``status.showUntrackedFiles=no`` hides the file from ``worktree remove``'s own check too."""
    edition_runtime(_PerWorker())
    _git(repo, "config", "status.showUntrackedFiles", "no")
    ws = str(tmp_path / "ws-atlas")
    found = cw.ensure("atlas", ws, repo, worker="w1")
    draft = os.path.join(found.path, "docs", "draft.md")
    with open(draft, "w", encoding="utf-8") as fh:
        fh.write("unsaved work\n")
    assert _git(found.path, "status", "--porcelain") == ""  # the config hides the file
    assert _remove_workers_worktrees(ws, bot_deletion) == ([], [found.path])
    with open(draft, encoding="utf-8") as fh:
        assert fh.read() == "unsaved work\n"


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
@pytest.mark.parametrize("bot_deletion", [False, True])
def test_removal_keeps_a_worktree_holding_an_edit_hidden_by_an_index_flag(
    repo, tmp_path, edition_runtime, flag, bot_deletion
):
    """``git status`` and ``worktree remove`` both skip a flagged file's edit."""
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    found = cw.ensure("atlas", ws, repo, worker="w1")
    tracked = os.path.join(found.path, "docs", "a.md")
    _git(found.path, "update-index", flag, "docs/a.md")
    with open(tracked, "w", encoding="utf-8") as fh:
        fh.write("unsaved work\n")
    assert _git(found.path, "status", "--porcelain") == ""  # the flag hides the edit
    assert _remove_workers_worktrees(ws, bot_deletion) == ([], [found.path])
    with open(tracked, encoding="utf-8") as fh:
        assert fh.read() == "unsaved work\n"


def test_a_failed_prepare_leaves_no_checkout_where_a_tree_walk_cannot_pin(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """Windows: the folder holds a checkout, so git removes it before the folder rollback."""
    from kiro_crew import pinned_fs

    monkeypatch.setattr(pinned_fs, "supports_pinned_tree_walk", lambda: False)
    runtime = _PerWorker(fail_prepare=True)
    edition_runtime(runtime)
    ws = str(tmp_path / "ws-atlas")
    dest = cw.worker_path_for(ws, "atlas", "w1", ("src", "tasklog"))

    with pytest.raises(cw.WorktreeRefused, match="could not prepare"):
        cw.ensure("atlas", ws, repo, worker="w1")
    assert not os.path.exists(dest)
    assert _git(repo, "branch", "--list", "crew/*") == ""
    assert dest not in _git(repo, "worktree", "list")

    runtime.fail_prepare = False
    assert cw.ensure("atlas", ws, repo, worker="w1").path == dest
    assert runtime.prepared == [(os.path.realpath(repo), dest)]


class _HalfPrepared(_PerWorker):
    """A prepare that sets up the build workspace beside the worktree, then fails."""

    def prepare_worktree(self, repo: str, path: str) -> None:
        super().prepare_worktree(repo, path)
        raise RuntimeError("the build workspace is half set up")


@pytest.mark.parametrize("remover", ["git", "folder rollback"])
def test_a_failed_prepare_releases_what_it_set_up_once_the_worktree_is_gone(
    repo, tmp_path, monkeypatch, edition_runtime, remover
):
    """Git removes the half-prepared worktree, or the folder rollback does when git cannot.

    Either way the folder is gone, so ``release_worktree`` runs as after any removal
    and the state the failed prepare left outside the folder goes too.
    """
    from kiro_crew.dashboard.handlers import worktree as wt

    if remover == "folder rollback":
        real_run_git = wt._run_git

        def no_forced_removal(args, cwd, **kw):
            if args[:3] == ["worktree", "remove", "--force"]:
                return subprocess.CompletedProcess(["git", *args], 128, "", "fatal: refused")
            return real_run_git(args, cwd, **kw)

        monkeypatch.setattr(wt, "_run_git", no_forced_removal)
    runtime = _HalfPrepared()
    edition_runtime(runtime)
    ws = str(tmp_path / "ws-atlas")
    dest = cw.worker_path_for(ws, "atlas", "w1", ("src", "tasklog"))
    marker = os.path.join(os.path.dirname(os.path.dirname(dest)), "packageInfo")

    with pytest.raises(cw.WorktreeRefused, match="could not prepare"):
        cw.ensure("atlas", ws, repo, worker="w1")

    assert not os.path.exists(dest)
    assert runtime.released == [(os.path.realpath(repo), dest)]
    assert not os.path.exists(marker)


def test_a_workers_close_keeps_a_worktree_it_moved_to_another_branch(
    repo, tmp_path, edition_runtime
):
    """A worktree made again starts on the worker's own branch, so this one is kept."""
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    own = cw.ensure("atlas", ws, repo, worker="w1")
    _git(own.path, "switch", "-q", "-c", "crew/atlas/w1/feature")
    _commit_in(own.path, "feature.txt", "feature work")

    removed, kept = cw.remove_worker_worktrees(ws, "atlas", "w1")

    assert removed == [] and kept == [own.path]
    assert os.path.exists(os.path.join(own.path, "feature.txt"))
    # Back on its own branch, the same worktree is removed as usual.
    _git(own.path, "switch", "-q", own.branch)
    assert cw.remove_worker_worktrees(ws, "atlas", "w1")[0] == [own.path]


def test_removing_the_bot_removes_its_workers_worktrees_too(repo, tmp_path, edition_runtime):
    runtime = _PerWorker()
    edition_runtime(runtime)
    ws = str(tmp_path / "ws-atlas")
    own = cw.ensure("atlas", ws, repo, worker="w1")
    shared = cw.ensure("atlas", ws, repo)

    removed, kept = cw.remove_crewmate_worktrees(ws, "atlas", ())

    assert sorted(removed) == sorted([own.path, shared.path]) and kept == []
    assert not os.path.exists(os.path.join(os.path.realpath(ws), "worktrees", "atlas"))
    assert len(runtime.released) == 2


@pytest.mark.parametrize("live", [("w1", "a stranger"), None], ids=["w1-open", "no-slot-map"])
def test_removing_the_bot_keeps_the_worktrees_a_worker_may_still_run_in(
    repo, tmp_path, edition_runtime, live
):
    """A clean worktree is no proof that nothing runs in it: an open worker keeps its own.

    With no slot map to ask (the CLI), no worker's own worktree is removed. The
    Bot's shared worktree and a worker whose session is closed go as before.
    """
    runtime = _PerWorker()
    edition_runtime(runtime)
    ws = str(tmp_path / "ws-atlas")
    open_one = cw.ensure("atlas", ws, repo, worker="w1")
    closed_one = cw.ensure("atlas", ws, repo, worker="w2")
    shared = cw.ensure("atlas", ws, repo)

    removed, kept = cw.remove_crewmate_worktrees(ws, "atlas", live)

    gone = [shared.path] if live is None else [closed_one.path, shared.path]
    assert sorted(removed) == sorted(gone)
    assert sorted(kept) == sorted({open_one.path, closed_one.path} - set(gone))
    assert os.path.exists(os.path.join(open_one.path, "README.md"))
    assert sorted(path for _repo, path in runtime.released) == sorted(gone)


@pytest.mark.asyncio
async def test_deleting_a_bot_names_the_open_workers_and_the_cli_names_none(monkeypatch):
    """The gateway's teardown reads its slot map just before the removal; the CLI has none."""
    from kiro_crew.config.loader import KiroCrewConfig
    from kiro_crew.dashboard.handlers import agents as agents_mod

    named: list[object] = []
    monkeypatch.setattr(agents_mod, "_member_slug_is_claimed", lambda _slug: False)
    monkeypatch.setattr(
        cw, "remove_for_member", lambda _name, _cfg, live: named.append(live) or ([], [])
    )
    state = SimpleNamespace(_slots={"w1": object()}, _worker_starts={"w3": set()})

    leftovers = agents_mod._remove_member_leftovers
    await leftovers("Atlas", KiroCrewConfig(), "", None, "dashboard", state=state)
    await leftovers("Atlas", KiroCrewConfig(), "", None, "cli")

    assert named == [frozenset({"w1", "w3"}), None]


def test_worker_folders_never_follow_a_link(repo, tmp_path, edition_runtime):
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    own = cw.ensure("atlas", ws, repo, worker="w1")
    outside = _init(tmp_path / "outside" / "victim")
    os.symlink(os.path.dirname(outside), os.path.join(os.path.dirname(own.path), "link"))

    removed, kept = cw.remove_worker_worktrees(ws, "atlas", "w1")

    assert removed == [own.path] and kept == []
    assert os.path.isdir(os.path.join(outside, ".git"))


def test_a_path_at_another_layout_is_not_mapped_to_the_checkout(repo, tmp_path, edition_runtime):
    runtime = _PerWorker()
    edition_runtime(runtime)
    ws = str(tmp_path / "ws-atlas")
    own = cw.ensure("atlas", ws, repo, worker="w1")
    runtime.subpath = ("pkg", "tasklog")  # the layout the edition gives now
    assert cw.source_path(own.path) == own.path


# A worker's worktree is removed on facts recorded at create time (its folder, slug,
# workspace and branch prefix), never by resolving its Bot name through the current
# config. So the removal works once the Bot has left the config -- a crew delete while
# the worker is live, or a reload that drops it -- where the name-to-config path finds
# no Bot and would keep the worktree. The scope's close path is covered in
# test_crewmate_worktree_close; these pin the recorded-facts keying.


class _MetaLog:
    """A conversation-log stand-in: metadata keyed by transcript key, as the real log keeps it.

    Carries the unconditional ``update_metadata`` the recorded-facts writer uses and
    the guarded ``update_metadata_if`` the project move uses, each kept per key.
    """

    def __init__(self) -> None:
        self.meta: dict[str, dict] = {}

    def update_metadata(self, key, fields) -> None:
        self.meta.setdefault(key, {}).update(fields)

    def update_metadata_if(self, key, fields, guard) -> bool:
        current = self.meta.setdefault(key, {})
        if not guard(dict(current)):
            return False
        current.update(fields)
        return True

    def get_metadata(self, key) -> dict:
        return dict(self.meta.get(key, {}))


def _close_reads(monkeypatch, config, name: str) -> None:
    """Patch what ``_release_worker`` reads: the loaded config, the execution record, the Bot name.

    *name* is what the member id resolves to in the current config: ``""`` stands for
    a Bot that has left it (a crew delete, or a reload that dropped the row).
    """
    from kiro_crew import execution_context
    from kiro_crew.config import loader
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    monkeypatch.setattr(loader.KiroCrewConfig, "load", classmethod(lambda _cls: config))
    monkeypatch.setattr(execution_context, "read_session_execution", lambda _k, **_kw: None)
    monkeypatch.setattr(scope, "_worker_crewmate", lambda _c, _e: name)


def test_a_worker_turn_records_its_worktree_facts(repo, tmp_path, monkeypatch, edition_runtime):
    """A worker's turn records the create-time facts its close keys removal on (lifecycle row 1)."""
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    _scope, config = _scope_env(monkeypatch, ws)
    monkeypatch.setattr(scope, "_worker_crewmate", lambda _c, _e: "Atlas")
    log = _MetaLog()
    state = SimpleNamespace(
        sessions=SimpleNamespace(get_provider=lambda _k: None), conversation_log=log
    )
    slot = SimpleNamespace(project=repo, key="w1", _dirty=False)

    asyncio.run(scope.scope_worker_turn(state, slot, config, None, f"edit {repo}/docs"))

    assert scope._recorded_worktree(log, scope._history_key(slot)) == {
        "slug": "atlas",
        "workspace": ws,
        "folder": cw.worker_folder_for("Atlas", config, "w1"),
        "prefix": cw.BRANCH_PREFIX,
    }


def test_a_worker_closing_after_its_bot_was_deleted_still_removes_its_worktree(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """A Bot deleted while its worker is live still has its worktree removed (lifecycle row 3).

    The turn records the create-time facts; the close keys removal on them, so it
    removes the worktree with no Bot left in the config.
    """
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    _scope, config = _scope_env(monkeypatch, ws)
    monkeypatch.setattr(scope, "_worker_crewmate", lambda _c, _e: "Atlas")
    log = _MetaLog()
    state = SimpleNamespace(
        sessions=SimpleNamespace(get_provider=lambda _k: None), conversation_log=log
    )
    slot = SimpleNamespace(project=repo, key="w1", _dirty=False)
    asyncio.run(scope.scope_worker_turn(state, slot, config, None, f"edit {repo}/docs"))
    worktree = cw.worker_path_for(ws, "atlas", "w1", ("src", "tasklog"))
    assert os.path.isdir(worktree)

    _close_reads(monkeypatch, config, name="")  # the Bot id maps to no name now
    result = scope._release_worker(
        log, "w1", "dashboard:w1", scope._history_key(slot), slot.project
    )

    assert result is None
    assert not os.path.exists(worktree)
    # Its own folder goes with the last worktree it held; no directory or git registration leaks.
    assert not os.path.exists(os.path.dirname(os.path.dirname(worktree)))


def test_recorded_facts_survive_a_reload_and_drive_cleanup(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """A reload that drops the Bot leaves the recorded facts intact (lifecycle rows 5, 9).

    They live in the worker's durable history metadata, not the config, so a close
    after the reload (or a restart) removes the worktree through them.
    """
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    _scope, config = _scope_env(monkeypatch, ws)
    worktree = cw.ensure("atlas", ws, repo, worker="w1").path
    log = _MetaLog()
    scope._record_worktree_facts(log, "dashboard:w1", config, "Atlas", "w1")
    recorded = scope._recorded_worktree(log, "dashboard:w1")
    assert recorded is not None

    reloaded = SimpleNamespace(
        agents={}, agent=SimpleNamespace(member_branch_prefix=cw.BRANCH_PREFIX)
    )
    _close_reads(monkeypatch, reloaded, name="")

    assert scope._recorded_worktree(log, "dashboard:w1") == recorded  # the reload left them intact
    assert os.path.isdir(worktree)
    assert scope._release_worker(log, "w1", "dashboard:w1", "dashboard:w1", worktree) is None
    assert not os.path.exists(worktree)


def test_closing_one_worker_keeps_a_second_workers_worktree(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """Folders are per-worker; closing one removes only its own worktree (lifecycle row 10)."""
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    _scope, config = _scope_env(monkeypatch, ws)
    first = cw.ensure("atlas", ws, repo, worker="w1").path
    second = cw.ensure("atlas", ws, repo, worker="w2").path
    log = _MetaLog()
    scope._record_worktree_facts(log, "dashboard:w1", config, "Atlas", "w1")
    scope._record_worktree_facts(log, "dashboard:w2", config, "Atlas", "w2")
    _close_reads(monkeypatch, config, name="")

    assert scope._release_worker(log, "w1", "dashboard:w1", "dashboard:w1", first) is None

    assert not os.path.exists(first)
    assert os.path.isdir(second)  # the second worker's worktree is untouched


def test_a_recorded_close_never_asks_the_name_to_config_resolver(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """With facts recorded, the close removes through them and never reaches ``remove_for_worker``.

    That resolver keys on name->config->slug, which needs the Bot in the config; the
    recorded path removes the worktree without it, so it must not fall through to it.
    """
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    _scope, config = _scope_env(monkeypatch, ws)
    worktree = cw.ensure("atlas", ws, repo, worker="w1").path
    log = _MetaLog()
    scope._record_worktree_facts(log, "dashboard:w1", config, "Atlas", "w1")
    _close_reads(monkeypatch, config, name="Atlas")  # the Bot is still present
    config_path: list = []
    monkeypatch.setattr(cw, "remove_for_worker", lambda *a: config_path.append(a) or ([], []))

    assert scope._release_worker(log, "w1", "dashboard:w1", "dashboard:w1", "") is None

    assert config_path == []  # the name->config resolver is never asked
    assert not os.path.exists(worktree)  # removed through the recorded facts


def test_a_rebound_bots_worker_close_removes_the_recorded_worktree(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """A Bot moved to another workspace still has its old worktree removed (lifecycle row 9).

    The worker ran in workspace A; the owner rebinds the Bot to B, then the worker
    closes with the Bot still in the config. Both the own-folder check and the
    removal key on the recorded A folder, not the empty B folder the reloaded config
    now maps the worker to, so the A worktree is removed and the saved project is
    moved to the checkout rather than stranded.
    """
    from kiro_crew.config import loader
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    edition_runtime(_PerWorker())
    ws_a = str(tmp_path / "ws-a")
    ws_b = str(tmp_path / "ws-b")
    _scope, config = _scope_env(monkeypatch, ws_a)
    current_ws = [ws_a]
    monkeypatch.setattr(loader, "workspace_dir_for", lambda _w: current_ws[0])
    own_tree = cw.ensure("atlas", ws_a, os.path.join(repo, "docs"), worker="w1")
    log = _MetaLog()
    log.update_metadata("dashboard:w1", {"project": own_tree.cwd})
    scope._record_worktree_facts(log, "dashboard:w1", config, "Atlas", "w1")

    current_ws[0] = ws_b  # the owner rebinds Atlas to another workspace
    _close_reads(monkeypatch, config, name="Atlas")  # the Bot is still in the config

    assert scope._worker_has_own_folder("w1", "dashboard:w1", log, "dashboard:w1")
    result = scope._release_worker(log, "w1", "dashboard:w1", "dashboard:w1", own_tree.cwd)
    assert result is not None  # the saved project was moved to the checkout from the A folder
    assert not os.path.exists(own_tree.path)  # the recorded-workspace worktree is removed


def test_a_rebind_resume_keeps_the_worktree_so_discovery_finds_the_repo(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """A resume after a rebind keeps the worker's worktree, so discovery still finds its
    repo from the saved path (lifecycle row 13).

    The worker runs in workspace A, the Bot is rebound to B, and the worker resumes
    without naming a repository path. Creating the B worktree is refused because the
    worker's branch is checked out in A, so the worker stays in A. Its worktree and
    saved path survive the turn, so repository discovery finds the repo rather than
    dropping the session to the default directory, and the recorded facts stay on A.
    """
    from kiro_crew.config import loader
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    edition_runtime(_PerWorker())
    ws_a = str(tmp_path / "ws-a")
    ws_b = str(tmp_path / "ws-b")
    _scope, config = _scope_env(monkeypatch, ws_a)
    current_ws = [ws_a]
    monkeypatch.setattr(loader, "workspace_dir_for", lambda _w: current_ws[0])
    monkeypatch.setattr(loader.KiroCrewConfig, "load", classmethod(lambda _cls: config))
    monkeypatch.setattr(scope, "_worker_crewmate", lambda _c, _e: "Atlas")
    log = _MetaLog()
    slot = SimpleNamespace(key="w1", project=repo, _dirty=False)
    state = SimpleNamespace(
        sessions=SimpleNamespace(get_provider=lambda _k: None),
        conversation_log=log,
        _slots={"w1": slot},
        _worker_starts={},
    )

    out_a = asyncio.run(scope.scope_worker_turn(state, slot, config, None, f"edit {repo}/docs"))
    worktree_a = cw.worker_path_for(ws_a, "atlas", "w1", ("src", "tasklog"))
    folder_a = cw.worker_folder_for("Atlas", config, "w1")  # current_ws still ws-a
    assert out_a == slot.project and os.path.isdir(worktree_a)
    assert scope._recorded_worktree(log, scope._history_key(slot))["folder"] == folder_a

    current_ws[0] = ws_b  # the owner rebinds Atlas, then the worker resumes
    asyncio.run(scope.scope_worker_turn(state, slot, config, None, "carry on"))

    assert os.path.isdir(worktree_a)  # the A worktree is not deleted under the resume
    assert cw.repo_root(slot.project) is not None  # the saved path still names the repo
    # No move happened (B refused), so the facts stay on A, not overwritten to B.
    assert scope._recorded_worktree(log, scope._history_key(slot))["folder"] == folder_a


def test_a_rebind_close_that_keeps_a_dirty_worktree_resumes_in_it_not_the_checkout(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """A dirty worktree kept across a rebind close resumes in it, not the person's checkout.

    The worker runs in workspace A and holds work its branch alone has, the owner
    rebinds the Bot to B, then the worker is closed and resumed. The close keeps the
    dirty A worktree, so the resume must land back in it. Moving the saved project to
    the checkout before keeping the worktree strands the rebind resume in the person's
    checkout, because the worker's branch cannot be rebuilt in B, losing its work (the
    dirty variant of lifecycle row 13).
    """
    from kiro_crew.config import loader
    from kiro_crew.dashboard import crewmate_worktree_scope as scope

    edition_runtime(_PerWorker())
    ws_a = str(tmp_path / "ws-a")
    ws_b = str(tmp_path / "ws-b")
    _scope, config = _scope_env(monkeypatch, ws_a)
    current_ws = [ws_a]
    monkeypatch.setattr(loader, "workspace_dir_for", lambda _w: current_ws[0])
    _close_reads(monkeypatch, config, name="Atlas")  # the Bot stays in the config
    log = _MetaLog()
    slot = SimpleNamespace(key="w1", project=repo, _dirty=False)
    state = SimpleNamespace(
        sessions=SimpleNamespace(get_provider=lambda _k: None),
        conversation_log=log,
        _slots={"w1": slot},
        _worker_starts={},
    )

    moved_in = asyncio.run(scope.scope_worker_turn(state, slot, config, None, f"edit {repo}/docs"))
    worktree_a = cw.worker_path_for(ws_a, "atlas", "w1", ("src", "tasklog"))
    assert moved_in == slot.project and os.path.isdir(worktree_a)
    edited = os.path.join(moved_in, "a.md")  # an uncommitted edit the removal would lose
    with open(edited, "a", encoding="utf-8") as fh:
        fh.write("work the worker has not committed\n")
    hk = scope._history_key(slot)
    log.update_metadata(hk, {"project": slot.project})  # the session's saved project

    current_ws[0] = ws_b  # the owner rebinds Atlas, then the worker is closed
    kept = scope._release_worker(log, "w1", hk, hk, slot.project)
    assert kept is None and os.path.isdir(worktree_a)  # the dirty A worktree is kept

    slot.project = log.get_metadata(hk)["project"]  # the slot reopens on the saved project
    asyncio.run(scope.scope_worker_turn(state, slot, config, None, "carry on"))

    assert slot.project == moved_in  # back in its own worktree, not the person's checkout
    assert "not committed" in open(edited, encoding="utf-8").read()  # its edit is reachable


@pytest.mark.skipif(os.name == "nt", reason="needs a symlink an unprivileged user can make")
def test_the_removal_walk_unlinks_a_link_and_never_walks_into_one(
    repo, tmp_path, monkeypatch, edition_runtime
):
    """A link in the worker folder is unlinked, its target untouched; a file there stays.

    So is a folder swapped for a link after the walk saw it as a folder and before it
    descends into it: the walk checks again at the descent and never lists the
    link's target, so an empty folder there is not removed.
    """
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    own = cw.ensure("atlas", ws, repo, worker="w1")
    base = os.path.dirname(os.path.dirname(own.path))
    outside = tmp_path / "outside"
    (outside / "empty").mkdir(parents=True)
    link, swap, note = (os.path.join(base, n) for n in ("link", "swap", "note.txt"))
    os.symlink(str(outside), link)
    os.mkdir(swap)
    with open(note, "w", encoding="utf-8") as fh:
        fh.write("someone's notes\n")
    check, swapped = cw.is_link_or_junction, []

    def swap_after_check(path) -> bool:
        answer = check(path)
        if os.fspath(path) == swap and not swapped:
            swapped.append(path)
            os.rmdir(swap)
            os.symlink(str(outside), swap)
        return answer

    monkeypatch.setattr(cw, "is_link_or_junction", swap_after_check)

    removed, kept = cw.remove_worker_worktrees(ws, "atlas", "w1")

    assert swapped and removed == [own.path] and kept == []
    assert os.path.isdir(outside / "empty")  # neither link's target was walked
    assert not os.path.lexists(link) and not os.path.lexists(swap)
    assert os.path.isfile(note)


@pytest.mark.parametrize("where", ["the worker folder", "a nested layout folder"])
def test_worker_removal_refuses_a_junction_not_only_a_symlink(
    repo, tmp_path, monkeypatch, edition_runtime, where
):
    """The removal walk rejects a Windows junction, which os.path.islink misses (lifecycle row 12).

    os.path.islink returns False for a directory junction, so the removal walk consults
    is_link_or_junction at every traversed component. A real folder is flagged as a
    junction here (POSIX cannot make one); the removal must keep the worktree rather
    than traverse the swapped-in folder and reach outside the worker-owned tree.
    """
    edition_runtime(_PerWorker())
    ws = str(tmp_path / "ws-atlas")
    own = cw.ensure("atlas", ws, repo, worker="w1")
    flagged = (
        os.path.dirname(os.path.dirname(own.path))  # the worker folder (the entry check)
        if where == "the worker folder"
        else os.path.dirname(own.path)  # a nested layout folder (the recursive walk)
    )
    real = os.path.realpath(flagged)
    monkeypatch.setattr(
        cw, "is_link_or_junction", lambda p: os.path.realpath(p) == real, raising=False
    )

    removed, kept = cw.remove_worker_worktrees(ws, "atlas", "w1")

    assert removed == []  # the junction was not traversed
    assert os.path.isdir(own.path)  # the worktree beyond it is kept

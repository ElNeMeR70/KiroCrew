"""The user's hooks directory (``~/.kiro/hooks``) is read-only to every agent.

kiro-cli loads its ``*.json`` hooks and Crew fires them on its permission path, so an
agent that could delete or rewrite one would turn the person's own ``PreToolUse`` gate
off. The agent's file tools are refused there and both launchers seal it read-only,
beside the agents tree; an absent directory is created so the seal has one to bind.
Reads stay open.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from kiro_crew import agent, sandbox, sandbox_plan, sandbox_seatbelt, security
from kiro_crew.config import config_path
from kiro_crew.sandbox_plan import (
    BACKEND_NAMESPACE,
    BACKEND_SEATBELT,
    SandboxRequest,
    plan_confinement,
)
from kiro_crew.security import is_sensitive_path, is_sensitive_write_path
from kiro_crew.security import paths as security_paths
from kiro_crew.subprocess_pool import SubprocessPoolTimeout

_POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX paths only")


@pytest.fixture
def hooks_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home with a data home and a ``~/.kiro``, read where the sandbox reads them."""
    home = tmp_path / "home"
    crew = home / ".kiro" / "crew"
    crew.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("KIRO_HOME", raising=False)
    monkeypatch.setattr(sandbox, "config_dir", lambda: crew)
    monkeypatch.setattr(sandbox, "kiro_agents_dir", lambda: home / ".kiro" / "agents")
    monkeypatch.setattr(agent, "_DEFAULT_KIRO_HOOKS_DIR", home / ".kiro" / "hooks")
    return home


@_POSIX_ONLY
@pytest.mark.parametrize("backend", [BACKEND_NAMESPACE, BACKEND_SEATBELT])
def test_the_hooks_directory_is_sealed_beside_the_agents_tree(
    hooks_home: Path, backend: str
) -> None:
    hooks = str(hooks_home / ".kiro" / "hooks")
    request = SandboxRequest(tier="standard", backend=backend)
    plan = plan_confinement(request, sandbox._live_plan_host(request))
    assert hooks in plan.readonly
    assert str(hooks_home / ".kiro" / "agents") in plan.readonly
    if backend == BACKEND_SEATBELT:
        profile = sandbox_seatbelt.render_seatbelt_profile(plan)
        assert f'(deny file-write* (subpath "{hooks}"))' in profile


@_POSIX_ONLY
def test_an_absent_hooks_directory_is_created_once_for_the_seal(hooks_home: Path) -> None:
    hooks = hooks_home / ".kiro" / "hooks"
    assert sandbox._materialize_kiro_hooks_dirs() == [str(hooks)]
    assert hooks.is_dir()
    assert (hooks.stat().st_mode & 0o777) == 0o700
    assert sandbox._materialize_kiro_hooks_dirs() == []


@_POSIX_ONLY
@pytest.mark.parametrize("suffix", ["", "/"], ids=["plain-link", "trailing-slash-link"])
def test_a_dangling_hooks_link_gets_its_referent_created_for_the_seal(
    hooks_home: Path, suffix: str
) -> None:
    hooks = hooks_home / ".kiro" / "hooks"
    (hooks_home / "dotfiles").mkdir()
    referent = hooks_home / "dotfiles" / "hooks"
    link_value = str(referent) + suffix
    os.symlink(link_value, hooks)  # a Path would drop the trailing slash
    assert sandbox._materialize_kiro_hooks_dirs() == [str(referent)]
    assert referent.is_dir() and not referent.is_symlink()
    assert (referent.stat().st_mode & 0o777) == 0o700
    assert hooks.is_symlink()
    assert os.readlink(hooks) == link_value
    assert str(referent) in sandbox._resolved_kiro_hooks_targets()
    assert sandbox._materialize_kiro_hooks_dirs() == []


def test_the_file_tools_may_read_but_not_write_a_hook() -> None:
    hook = str(Path.home() / ".kiro" / "hooks" / "guard.json")
    assert is_sensitive_write_path(hook)
    assert is_sensitive_write_path("~/.kiro/hooks/guard.json")
    assert not is_sensitive_path(hook)


def _configure_hooks_dir(value: str) -> None:
    """Write ``agent.kiro_hooks_dir`` where Crew's hooks readers read it."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"agent": {"kiro_hooks_dir": value}}), encoding="utf-8")


@_POSIX_ONLY
@pytest.mark.parametrize("backend", [BACKEND_NAMESPACE, BACKEND_SEATBELT])
def test_the_configured_hooks_directory_is_sealed_like_the_default(
    hooks_home: Path, backend: str
) -> None:
    configured = hooks_home / "my" / "hooks"
    configured.mkdir(parents=True)
    _configure_hooks_dir("~/my/hooks")
    assert agent.resolved_kiro_hooks_dir() == configured.resolve()  # Crew reads it
    request = SandboxRequest(tier="standard", backend=backend)
    plan = plan_confinement(request, sandbox._live_plan_host(request))
    assert str(configured) in plan.readonly
    assert str(hooks_home / ".kiro" / "hooks") in plan.readonly
    if backend == BACKEND_SEATBELT:
        profile = sandbox_seatbelt.render_seatbelt_profile(plan)
        assert f'(deny file-write* (subpath "{configured}"))' in profile


@_POSIX_ONLY
def test_an_absent_configured_hooks_directory_is_created_for_the_seal(hooks_home: Path) -> None:
    (hooks_home / ".kiro" / "hooks").mkdir()
    (hooks_home / "my").mkdir()
    configured = hooks_home / "my" / "hooks"
    _configure_hooks_dir(str(configured))
    assert sandbox._materialize_kiro_hooks_dirs() == [str(configured)]
    assert (configured.stat().st_mode & 0o777) == 0o700
    assert sandbox._materialize_kiro_hooks_dirs() == []


@_POSIX_ONLY
@pytest.mark.parametrize("value", ["~", "outside-home", "relative/hooks"])
def test_a_setting_crew_rejects_adds_no_seal_and_no_fence(hooks_home: Path, value: str) -> None:
    if value == "outside-home":
        value = str(hooks_home.parent / "outside" / "hooks")
    _configure_hooks_dir(value)
    assert agent.resolved_kiro_hooks_dir() == hooks_home / ".kiro" / "hooks"
    assert sandbox._configured_kiro_hooks_dirs() == []
    assert not is_sensitive_write_path(str(hooks_home / "notes.txt"))


@_POSIX_ONLY
def test_the_file_tools_may_read_but_not_write_a_configured_hook(hooks_home: Path) -> None:
    configured = hooks_home / "my" / "hooks"
    configured.mkdir(parents=True)
    hook = str(configured / "guard.json")
    assert not is_sensitive_write_path(hook)  # unset: Crew reads the default only
    _configure_hooks_dir("~/my/hooks")
    assert is_sensitive_write_path(hook)
    assert is_sensitive_write_path("~/my/hooks/guard.json")
    assert not is_sensitive_path(hook)
    assert not is_sensitive_write_path(str(hooks_home / "my" / "notes.txt"))


@_POSIX_ONLY
@pytest.mark.parametrize("spelling", ["link-from-outside-home", "relative"])
def test_the_file_fence_covers_the_folder_a_setting_resolves_to(
    hooks_home: Path, monkeypatch: pytest.MonkeyPatch, spelling: str
) -> None:
    """The fence follows Crew's reader, not the setting's spelling, as the seal does."""
    configured = hooks_home / "my" / "hooks"
    configured.mkdir(parents=True)
    if spelling == "relative":
        monkeypatch.chdir(hooks_home)
        value = "my/hooks"
    else:
        link = hooks_home.parent / "outside-link"
        link.symlink_to(configured)
        value = str(link)
    _configure_hooks_dir(value)
    assert agent.resolved_kiro_hooks_dir() == configured.resolve()  # Crew reads it
    assert is_sensitive_write_path(str(configured / "guard.json"))
    assert not is_sensitive_write_path(str(hooks_home / "my" / "notes.txt"))


@_POSIX_ONLY
def test_a_setting_that_escapes_home_through_a_link_adds_no_fence(hooks_home: Path) -> None:
    outside = hooks_home.parent / "outside" / "hooks"
    outside.mkdir(parents=True)
    (hooks_home / "link").symlink_to(outside.parent)
    _configure_hooks_dir("~/link/hooks")
    assert agent.resolved_kiro_hooks_dir() == hooks_home / ".kiro" / "hooks"  # rejected
    assert not is_sensitive_write_path(str(hooks_home / "link" / "hooks" / "guard.json"))
    assert not is_sensitive_write_path(str(outside / "guard.json"))


@_POSIX_ONLY
def test_a_relative_setting_seals_its_link_spelling_too(
    hooks_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    safe = hooks_home / "safe-hooks"
    safe.mkdir()
    (hooks_home / "start").mkdir()
    (hooks_home / "start" / "hooks-link").symlink_to(safe)
    monkeypatch.chdir(hooks_home / "start")
    _configure_hooks_dir("hooks-link")
    assert agent.resolved_kiro_hooks_dir() == safe.resolve()  # Crew reads it
    targets = sandbox._resolved_kiro_hooks_targets()
    assert str(hooks_home / "start" / "hooks-link") in targets
    assert str(safe.resolve()) in targets


#: Each way ``agent.kiro_hooks_dir`` can be written, by what every consumer of the
#: folder does with it (the PR's setting-form table). Accepted forms: Crew reads
#: ``~/real/hooks``; the rejected forms leave Crew on the default and add nothing.
_SETTING_FORMS = [
    "absolute",
    "relative",
    "tilde",
    "leaf-link",
    "middle-link",
    "dangling-link",
    "outside-home",
    "rejected-home",
    "kiro-dir",
    "data-home",
    "kiro-home",
    "holds-kiro-home",
    "default-link",
    "dotdot-after-link",
    "dotdot",
    "missing-parent",
]
_REJECTED_FORMS = (
    "outside-home",
    "rejected-home",
    "kiro-dir",
    "data-home",
    "kiro-home",
    "holds-kiro-home",
    "dotdot-after-link",
    "dotdot",
)


def _lay_out_setting(
    home: Path, form: str, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, list[Path]]:
    """Build *form*'s layout; return the value written and the links on its way."""
    if form == "missing-parent":  # neither the folder nor its parent exists yet
        return "~/new/hooks", []
    real = home / "real" / "hooks"
    (real.parent if form == "dangling-link" else real).mkdir(parents=True)
    if form == "absolute":
        return str(real), []
    if form == "relative":
        monkeypatch.chdir(home)
        return "real/hooks", []
    if form == "tilde":
        return "~/real/hooks", []
    if form in ("leaf-link", "dangling-link"):
        (home / "hooks-link").symlink_to(real)
        return "~/hooks-link", [home / "hooks-link"]
    if form == "middle-link":
        (home / "mid").symlink_to(home / "real")
        return "~/mid/hooks", [home / "mid"]
    if form == "default-link":  # the written form and the default folder coincide
        (home / "hooks-link").symlink_to(home / ".kiro" / "hooks")
        return "~/hooks-link", [home / "hooks-link"]
    if form == "dotdot-after-link":  # the reader follows ``~/link`` before ``..``
        (home / "real" / "child").mkdir()
        (home / "link").symlink_to(home / "real" / "child")
        return "~/link/../hooks", []
    if form == "dotdot":
        return "~/real/x/../hooks", []
    if form == "kiro-dir":
        return "~/.kiro", []
    if form == "data-home":
        monkeypatch.setenv("KIROCREW_HOME", str(home / ".kiro" / "crew"))
        return "~/.kiro/crew", []
    if form in ("kiro-home", "holds-kiro-home"):
        (home / "outer" / "kh").mkdir(parents=True)
        monkeypatch.setenv("KIRO_HOME", str(home / "outer" / "kh"))
        return ("~/outer/kh" if form == "kiro-home" else "~/outer"), []
    if form == "outside-home":
        (home.parent / "outside").mkdir()
        (home / "out").symlink_to(home.parent / "outside")
        return "~/out", []
    return "~", []


@_POSIX_ONLY
@pytest.mark.parametrize("form", _SETTING_FORMS)
def test_each_setting_form_reaches_every_consumer(
    hooks_home: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    (hooks_home / ".kiro" / "hooks").mkdir()  # the default exists: only the setting's is made
    value, links = _lay_out_setting(hooks_home, form, monkeypatch)
    _configure_hooks_dir(value)
    real = (
        hooks_home / {"default-link": ".kiro", "missing-parent": "new"}.get(form, "real") / "hooks"
    )
    written = os.path.abspath(os.path.expanduser(value))
    accepted = form not in _REJECTED_FORMS
    reader = agent.resolved_kiro_hooks_dir()  # the hooks reader
    assert reader == (real.resolve() if accepted else hooks_home / ".kiro" / "hooks")
    created = sandbox._materialize_kiro_hooks_dirs()  # folder creation
    assert created == ([str(real)] if form in ("dangling-link", "missing-parent") else [])
    ns_request = SandboxRequest(tier="standard", backend=BACKEND_NAMESPACE)
    payload = sandbox_plan.namespace_payload(
        plan_confinement(ns_request, sandbox._live_plan_host(ns_request))
    )
    sb_request = SandboxRequest(tier="standard", backend=BACKEND_SEATBELT)
    profile = sandbox_seatbelt.render_seatbelt_profile(
        plan_confinement(sb_request, sandbox._live_plan_host(sb_request))
    )
    if not accepted:  # the seal and the fence add nothing for the setting
        assert sandbox._configured_kiro_hooks_dirs() == []
        assert security_paths._configured_kiro_hooks_targets() == []
        return
    assert str(real) in payload["readonly_dirs"]  # Linux seal
    assert f'(deny file-write* (subpath "{real}"))' in profile  # Seatbelt seal
    for link in links:  # a link on the way cannot be re-pointed
        assert str(link) in payload["parent_pins"]
        assert f'(deny file-write* (literal "{link}"))' in profile
    assert is_sensitive_write_path(str(real / "guard.json"))  # file-edit fence
    assert is_sensitive_write_path(os.path.join(written, "guard.json"))


class _WedgedForFolder:
    """The real resolver pool, except a request naming *folder* misses its deadline in lstat."""

    def __init__(self, real: object, folder: Path) -> None:
        self._real = real
        self._folder = os.fsencode(str(folder))
        self.wedged = 0
        syscall = (
            min(security_paths._FS_BLOCKING_SYSCALLS) if security_paths._FS_BLOCKING_SYSCALLS else 6
        )
        self._sample = str(syscall).encode("ascii")

    def call_op(self, op: int, payload: bytes, timeout: float | None = None) -> bytes:
        if self._folder in payload:
            self.wedged += 1
            raise SubprocessPoolTimeout("stub child wedged", child_syscall=self._sample)
        return self._real.call_op(op, payload, timeout)

    def __getattr__(self, name: str) -> object:
        return getattr(self._real, name)


@_POSIX_ONLY
def test_a_configured_folder_that_does_not_answer_refuses_the_write_within_the_bound(
    hooks_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fence resolves the folder in the resolver child, so a stall refuses, never hangs."""
    import kiro_crew.executors as executors
    from kiro_crew.security import _child_realpath

    monkeypatch.setattr(security_paths, "_path_resolve_degraded", {})
    monkeypatch.setattr(security_paths, "_path_resolve_load_probes", {})
    monkeypatch.setattr(security_paths, "_path_resolve_thread_waits", {})
    security._home_targets_cache.clear()
    configured = hooks_home / "my" / "hooks"
    configured.mkdir(parents=True)
    _configure_hooks_dir(str(configured))
    pool = _WedgedForFolder(executors.path_resolve_executor(), configured)
    monkeypatch.setattr(security_paths, "path_resolve_executor", lambda: pool)
    inline = _child_realpath.realpaths_sharing_folders

    def no_inline_resolution_of_the_folder(paths: list[str]) -> list[str | None]:
        assert str(configured) not in paths, "the folder was resolved outside the bound"
        return inline(paths)

    monkeypatch.setattr(
        _child_realpath, "realpaths_sharing_folders", no_inline_resolution_of_the_folder
    )
    try:
        reason = security.sensitive_write_path_refusal(str(hooks_home / "elsewhere" / "notes.md"))
    finally:
        security._home_targets_cache.clear()
        executors.shutdown_maintenance_executor()
    assert pool.wedged >= 1
    assert reason is not None and security.is_unverifiable_path_refusal(reason)


@_POSIX_ONLY
def test_an_absent_configured_folder_and_its_parents_are_made_before_the_seal(
    hooks_home: Path,
) -> None:
    """The spawn makes ``~/new/hooks`` itself, so no sandbox can make it first."""
    (hooks_home / ".kiro" / "hooks").mkdir()
    configured = hooks_home / "new" / "hooks"
    _configure_hooks_dir("~/new/hooks")
    assert not (hooks_home / "new").exists()
    assert agent.resolved_kiro_hooks_dir() == configured  # accepted while absent
    assert sandbox._materialize_kiro_hooks_dirs() == [str(configured)]
    for made in (configured, configured.parent):
        assert made.is_dir() and not made.is_symlink()
        assert (made.stat().st_mode & 0o777) == 0o700
    for backend in (BACKEND_NAMESPACE, BACKEND_SEATBELT):
        request = SandboxRequest(tier="standard", backend=backend)
        plan = plan_confinement(request, sandbox._live_plan_host(request))
        assert str(configured) in plan.readonly
    assert sandbox._materialize_kiro_hooks_dirs() == []


@_POSIX_ONLY
def test_the_fence_matches_the_folder_where_it_is_not_where_a_relocated_home_puts_it(
    hooks_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the data home moved, a hooks folder under ``~/.kiro/crew`` is not re-anchored."""
    configured = hooks_home / ".kiro" / "crew" / "custom-hooks"
    configured.mkdir(parents=True)
    moved = hooks_home / "crew-alt"
    (moved / "custom-hooks").mkdir(parents=True)
    monkeypatch.setenv("KIROCREW_HOME", str(moved))
    _configure_hooks_dir(str(configured))  # in the moved home's config.json
    security._home_targets_cache.clear()
    assert agent.resolved_kiro_hooks_dir() == configured.resolve()
    assert is_sensitive_write_path(str(configured / "guard.json"))
    assert not is_sensitive_write_path(str(moved / "custom-hooks" / "note.txt"))


@_POSIX_ONLY
def test_the_seal_reads_the_setting_once_for_both_spellings(
    hooks_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A change between two reads cannot pair one setting's folder with another's spelling."""
    configured = hooks_home / "my" / "hooks"
    configured.mkdir(parents=True)
    _configure_hooks_dir(str(configured))
    reads: list[int] = []
    load = agent._load_json

    def counted(path: object) -> object:
        reads.append(1)
        return load(path)

    monkeypatch.setattr(agent, "_load_json", counted)
    assert str(configured.resolve()) in sandbox._configured_kiro_hooks_dirs()
    assert len(reads) == 1

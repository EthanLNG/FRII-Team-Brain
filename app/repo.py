"""The brain's storage: a working copy of the GitHub repo. Every change is a signed commit.

All work on the copy happens under one lock, so reads never see a half-made change. Writes
fast-forward to GitHub first, check the page's revision, commit as the teammate, and push; if
GitHub moved meanwhile, the commit is rebased and pushed again.

Reads keep up with changes pushed directly to GitHub from outside the brain in one of
two ways:
- Waiting (the default): before reading, the copy fast-forwards to GitHub if it hasn't checked
  in the last 15 seconds. That check takes a second or more.
- Push notices (wait_for_github=False): GitHub tells the server about every push, and the
  server catches up at once (catch_up). Reads never wait for GitHub. As a backup, a read of a
  copy that hasn't checked in 15 seconds starts a check in the background and answers from the
  copy as it is.

Read answers are remembered until the copy changes. Every answer comes from the files at HEAD,
so the same question gets the same answer until a sync brings new commits or a write makes one.
A website page asks a dozen questions, and each would otherwise start a git process.
"""

from __future__ import annotations

import atexit
import logging
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Member
from .rules import ConflictError

COMMITTER_NAME = "Team Brain"
COMMITTER_EMAIL = "brain@team-brain.invalid"
KNOWN_HOSTS = Path(__file__).with_name("github_known_hosts")
NETWORK_TIMEOUT = 60

log = logging.getLogger(__name__)


@dataclass
class Commit:
    sha: str
    author_name: str
    author_email: str
    date: str  # ISO 8601
    subject: str
    files: list[str] = field(default_factory=list)

    @property
    def short(self) -> str:
        return self.sha[:8]


class GitError(RuntimeError):
    pass


class GitRepo:
    def __init__(
        self,
        url: str,
        path: str,
        branch: str = "main",
        deploy_key: str = "",
        fetch_interval: float = 15.0,
        wait_for_github: bool = True,
        committer_name: str = COMMITTER_NAME,
    ) -> None:
        self.url = url
        self.path = Path(path)
        self.branch = branch
        self.fetch_interval = fetch_interval
        self.wait_for_github = wait_for_github
        self.committer_name = (committer_name or "").strip() or COMMITTER_NAME
        self._lock = threading.RLock()
        # Talking to GitHub (fetch, push) is one at a time, and a background fetch holds only this
        # lock, so reads go on meanwhile. Take it after self._lock, never the other way round.
        self._net_lock = threading.RLock()
        self._last_fetch = 0.0
        self._checking = False  # a background check is under way
        # Answers to read questions at the current HEAD. Emptied whenever the copy changes.
        self._memo: dict[tuple, Any] = {}
        # The files on disk may differ from HEAD (a copy left by an earlier run, or a failed write
        # that couldn't be undone), so the next sync must reset them.
        self._dirty = True
        self._key_file: str | None = None
        self._ssh_ctl_dir: str | None = None
        if deploy_key:
            fd, self._key_file = tempfile.mkstemp(prefix="brain-deploy-key-")
            with os.fdopen(fd, "w") as f:
                f.write(deploy_key.strip() + "\n")
            os.chmod(self._key_file, stat.S_IRUSR | stat.S_IWUSR)
            ctl_parent = "/tmp" if os.path.isdir("/tmp") and os.access("/tmp", os.W_OK) else None
            self._ssh_ctl_dir = tempfile.mkdtemp(prefix="bssh-", dir=ctl_parent)
            atexit.register(self._cleanup_ssh)

    def _cleanup_ssh(self) -> None:
        if self._key_file:
            try:
                os.unlink(self._key_file)
            except OSError:
                pass
            self._key_file = None
        if self._ssh_ctl_dir:
            shutil.rmtree(self._ssh_ctl_dir, ignore_errors=True)
            self._ssh_ctl_dir = None

    def _safe_file(self, path: str) -> Path:
        if not path or "\x00" in path:
            raise GitError(f"Unsafe repository path: {path!r}")
        root = self.path.resolve()
        rel = Path(path)
        if rel.is_absolute() or ".." in rel.parts or ".git" in rel.parts:
            raise GitError(f"Unsafe repository path: {path!r}")
        current = root
        for part in rel.parts:
            current = current / part
            if current.is_symlink():
                raise GitError(f"Symlink path is not allowed: {path!r}")
        resolved = current.resolve()
        if not resolved.is_relative_to(root):
            raise GitError(f"Path escapes repository root: {path!r}")
        return current

    # -- plumbing ---------------------------------------------------------------------------

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(
            GIT_TERMINAL_PROMPT="0",
            GIT_COMMITTER_NAME=self.committer_name,
            GIT_COMMITTER_EMAIL=COMMITTER_EMAIL,
            GIT_CONFIG_NOSYSTEM="1",
        )
        if self._key_file:
            ctl = (
                f" -o ControlMaster=auto -o ControlPath={shlex.quote(f'{self._ssh_ctl_dir}/%C')} -o ControlPersist=120"
                if self._ssh_ctl_dir
                else ""
            )
            env["GIT_SSH_COMMAND"] = (
                f"ssh -i {shlex.quote(self._key_file)} -o IdentitiesOnly=yes "
                f"-o UserKnownHostsFile={shlex.quote(str(KNOWN_HOSTS))} -o StrictHostKeyChecking=yes{ctl}"
            )
        return env

    def _git(self, *args: str, cwd: Path | None = None, check: bool = True) -> str:
        result = subprocess.run(
            ["git", *args],
            cwd=str(cwd or self.path),
            env=self._env(),
            capture_output=True,
            text=True,
            timeout=60,
        )
        if check and result.returncode != 0:
            raise GitError(f"git {' '.join(args[:2])} failed: {result.stderr.strip()[:500]}")
        return result.stdout

    def _net(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        """A git command that talks to GitHub. If it runs out of time, git is asked to stop before
        it is killed, so it removes its lock files: Cloud Run can pause a background fetch for a while."""
        with self._net_lock:
            proc = subprocess.Popen(
                ["git", *args], cwd=str(self.path), env=self._env(),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                out, err = proc.communicate(timeout=NETWORK_TIMEOUT)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                raise GitError(f"git {args[0]} took longer than {NETWORK_TIMEOUT} seconds") from None
        if check and proc.returncode != 0:
            raise GitError(f"git {' '.join(args[:2])} failed: {err.strip()[:500]}")
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)

    def _remember(self, key: tuple, compute: Callable[[], Any]) -> Any:
        """The answer to a read question at the current HEAD, worked out once. Hold the lock."""
        if key not in self._memo:
            self._memo[key] = compute()
        return self._memo[key]

    # -- syncing ----------------------------------------------------------------------------

    def _cloned(self) -> bool:
        return (self.path / ".git").exists()

    def ensure(self) -> None:
        """Clone on first use. Afterwards, if the last check is stale, catch up with GitHub: right
        away when waiting for GitHub, otherwise in the background."""
        with self._lock:
            if not self._cloned():
                if self.path.exists():
                    shutil.rmtree(self.path)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._git(
                    "clone", "--branch", self.branch, "--single-branch", "--", self.url, str(self.path),
                    cwd=self.path.parent,
                )
                self._git("config", "core.quotePath", "false")
                self._memo.clear()
                self._dirty = False
                self._last_fetch = time.monotonic()
            elif time.monotonic() - self._last_fetch > self.fetch_interval:
                if self.wait_for_github:
                    self._sync()
                elif not self._checking:
                    self._checking = True
                    threading.Thread(target=self._check_in_background, name="github-check", daemon=True).start()

    def _check_in_background(self) -> None:
        try:
            self.catch_up()
        except Exception as exc:  # noqa: BLE001 - a backup check; the next read tries again
            log.warning("background check of GitHub failed: %s", exc)
        finally:
            with self._lock:
                self._checking = False

    def catch_up(self, pushed: str | None = None) -> bool:
        """Fetch from GitHub and move the copy forward. Reads go on while it fetches. pushed is the
        commit a push notice names: if the copy is already there (the brain's own push), nothing
        to do. True when the copy changed."""
        with self._lock:
            if not self._cloned():
                self.ensure()
                return True
            if pushed and pushed == self._remember(("head",), lambda: self._git("rev-parse", "HEAD").strip()):
                return False
        self._net("fetch", "--quiet", "origin", self.branch)
        with self._lock:
            return self._move_to_fetched()

    def _sync(self) -> None:
        with self._lock:
            self._net("fetch", "--quiet", "origin", self.branch)
            self._move_to_fetched()

    def _move_to_fetched(self) -> bool:
        """After a fetch: reset the copy to GitHub's branch. Mostly GitHub has nothing new, and then
        the files are already right, and so is everything remembered. Hold the lock."""
        head, remote = self._git("rev-parse", "HEAD", f"origin/{self.branch}").split()
        changed = self._dirty or head != remote
        if changed:
            self._memo.clear()
            self._git("reset", "--quiet", "--hard", f"origin/{self.branch}")
            self._git("clean", "-fdq")
            self._dirty = False
        self._last_fetch = time.monotonic()
        return changed

    def refresh(self) -> None:
        with self._lock:
            self.ensure()
            self._sync()

    # -- reading ----------------------------------------------------------------------------

    def head(self) -> str:
        with self._lock:
            self.ensure()
            return self._remember(("head",), lambda: self._git("rev-parse", "HEAD").strip())

    def tracked_files(self) -> list[str]:
        with self._lock:
            self.ensure()

            def files() -> list[str]:
                out = self._git("ls-files", "-z")
                return [p for p in out.split("\0") if p]

            return list(self._remember(("files",), files))

    def exists(self, path: str) -> bool:
        return self.revision(path) is not None

    def read(self, path: str) -> str | None:
        with self._lock:
            self.ensure()

            def text() -> str | None:
                try:
                    file = self._safe_file(path)
                except GitError:
                    return None
                if not file.is_file():
                    return None
                return file.read_text(encoding="utf-8", errors="replace")

            return self._remember(("read", path), text)

    def read_with_revision(self, path: str) -> tuple[str | None, str | None]:
        """Read a page and its revision together, so an edit can be checked against it."""
        with self._lock:
            self.ensure()
            return self.read(path), self.revision(path)

    def revision(self, path: str) -> str | None:
        """The page's blob id at HEAD, shortened. Changes whenever the page changes."""
        with self._lock:
            self.ensure()

            def rev() -> str | None:
                out = self._git("rev-parse", "--verify", "--quiet", f"HEAD:{path}", check=False).strip()
                return out[:12] if out else None

            return self._remember(("revision", path), rev)

    def revisions(self) -> dict[str, str]:
        """Revision of every tracked file, in one call."""
        with self._lock:
            self.ensure()

            def revs() -> dict[str, str]:
                out = self._git("ls-tree", "-r", "-z", "HEAD")
                found = {}
                for entry in out.split("\0"):
                    if not entry:
                        continue
                    meta, _, name = entry.partition("\t")
                    found[name] = meta.split()[2][:12]
                return found

            return dict(self._remember(("revisions",), revs))

    def log(
        self,
        *,
        since_commit: str | None = None,
        since_date: str | None = None,
        path: str | None = None,
        limit: int = 30,
    ) -> list[Commit]:
        def run() -> str:
            args = ["log", f"--max-count={limit}", "--format=%x1e%H%x1f%an%x1f%ae%x1f%aI%x1f%s", "--name-only"]
            if since_date:
                args.append(f"--since={since_date}")
            if since_commit:
                if re.fullmatch(r"[0-9a-fA-F]{4,40}", since_commit):
                    known = self._git("cat-file", "-t", since_commit, check=False).strip() == "commit"
                    if known:
                        args.append(f"{since_commit}..HEAD")
            if path:
                args += ["--", path]
            return self._git(*args)

        with self._lock:
            self.ensure()
            # git reads a bare --since date as that day at the current time, so that answer isn't fixed by HEAD.
            out = run() if since_date else self._remember(("log", since_commit, path, limit), run)
        commits = []
        for record in out.split("\x1e"):
            record = record.strip("\n")
            if not record:
                continue
            header, _, rest = record.partition("\n")
            sha, name, email, date, subject = header.split("\x1f")
            files = [f for f in rest.splitlines() if f.strip()]
            commits.append(Commit(sha, name, email, date, subject, files))
        return commits

    def creator(self, path: str) -> Commit | None:
        """The commit that first added a page."""
        with self._lock:
            self.ensure()
            out = self._remember(
                ("creator", path),
                lambda: self._git("log", "--diff-filter=A", "--format=%H%x1f%an%x1f%ae%x1f%aI%x1f%s", "--", path),
            ).strip().splitlines()
        if not out:
            return None
        sha, name, email, date, subject = out[-1].split("\x1f")
        return Commit(sha, name, email, date, subject, [path])

    # -- writing ----------------------------------------------------------------------------

    def apply(
        self,
        changes: dict[str, str],
        *,
        author: Member,
        message: str,
        expected: dict[str, str | None] | None = None,
    ) -> Commit:
        """Write the changed pages, commit them as `author`, and push.

        expected maps a path to the revision the change was based on: None means "don't
        check", "new" means the page must not exist yet.
        """
        with self._lock:
            self.ensure()
            if self.wait_for_github or self._dirty:
                self._sync()
            for path, rev in (expected or {}).items():
                current = self.revision(path)
                if rev == "new" and current is not None:
                    raise ConflictError(f"{path} already exists. Read it and edit it instead.")
                if rev not in (None, "new") and current != rev:
                    raise ConflictError(
                        f"{path} changed since you read it (now revision {current}). "
                        "Read it again and redo your change."
                    )
            created = {path for path in changes if not self._safe_file(path).is_file()}
            self._dirty = True
            try:
                for path, text in changes.items():
                    file = self._safe_file(path)
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text(text, encoding="utf-8")
                    self._git("add", "--", path)
                if not self._git("diff", "--cached", "--name-only").strip():
                    raise ConflictError("Nothing changed: the page already says that.")
                self._git("commit", "--quiet", f"--author={author.name} <{author.commit_email}>", "-m", message)
                rebased = self._push(expected=expected)
                self._dirty = False
            except BaseException:
                self._put_back()
                self._memo.clear()
                raise
            if rebased:
                self._memo.clear()
            else:
                self._invalidate_memo(changes, created)
            sha = self._git("rev-parse", "HEAD").strip()
            if sha:
                self._memo[("head",)] = sha
            return self.log(limit=1)[0] if sha else Commit(sha, author.name, author.commit_email, "", message)

    def _invalidate_memo(self, changes: dict[str, str], created: set[str]) -> None:
        """Drop only the cached read answers affected by `changes`. Hold the lock."""
        self._memo.pop(("head",), None)
        self._memo.pop(("files",), None)
        self._memo.pop(("revisions",), None)
        changed = set(changes)
        for p in changed:
            self._memo.pop(("read", p), None)
            self._memo.pop(("revision", p), None)
            if p in created or not self._memo.get(("creator", p)):
                self._memo.pop(("creator", p), None)
        for key in [k for k in self._memo if k[0] == "log" and (k[2] is None or k[2] in changed)]:
            self._memo.pop(key, None)

    def _remote_revision(self, path: str) -> str | None:
        out = self._git("rev-parse", "--verify", "--quiet", f"origin/{self.branch}:{path}", check=False).strip()
        return out[:12] if out else None

    def _put_back(self) -> None:
        """After a failed write, put the files back as they are on GitHub, without asking GitHub."""
        try:
            self._git("reset", "--quiet", "--hard", f"origin/{self.branch}")
            self._git("clean", "-fdq")
            self._dirty = False
        except (GitError, OSError, subprocess.SubprocessError) as exc:
            log.warning("couldn't put the copy back after a failed write: %s", exc)

    def _push(self, expected: dict[str, str | None] | None = None) -> bool:
        rebased = False
        for _ in range(3):
            if self._net("push", "--quiet", "origin", f"HEAD:{self.branch}", check=False).returncode == 0:
                self._last_fetch = time.monotonic()
                return rebased
            self._net("fetch", "--quiet", "origin", self.branch)
            for path, rev in (expected or {}).items():
                remote_rev = self._remote_revision(path)
                if rev == "new" and remote_rev is not None:
                    self._put_back()
                    self._move_to_fetched()
                    raise ConflictError(f"{path} already exists. Read it and edit it instead.")
                if rev not in (None, "new") and remote_rev != rev:
                    self._put_back()
                    self._move_to_fetched()
                    raise ConflictError(
                        f"{path} changed since you read it (now revision {remote_rev}). "
                        "Read it again and redo your change."
                    )
            rebase = subprocess.run(
                ["git", "rebase", "--quiet", f"origin/{self.branch}"],
                cwd=str(self.path), env=self._env(), capture_output=True, text=True, timeout=60,
            )
            if rebase.returncode != 0:
                self._git("rebase", "--abort", check=False)
                self._move_to_fetched()
                raise ConflictError(
                    "Someone changed the same lines at the same moment. "
                    "Read the page again and redo your change."
                )
            rebased = True
        self._sync()
        raise ConflictError("The change couldn't be saved to GitHub. Try again in a minute.")

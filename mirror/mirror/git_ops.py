"""Git adapter. Credentials go through GIT_ASKPASS environment variables, never through argv or remote URLs."""

from __future__ import annotations

import math
import os
import re
import signal
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

REFSPECS = ("+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*")
ASKPASS = """#!/bin/sh
case "$1" in
  Username*|username*) printf '%s\\n' "$HX_MIRROR_USER" ;;
  *) printf '%s\\n' "$HX_MIRROR_PASS" ;;
esac
"""
# Abort a transfer that moves less than 1 KiB/s for a minute at the HTTP layer, before the stall watchdog has to.
HTTP_OPTIONS = ("-c", "http.lowSpeedLimit=1024", "-c", "http.lowSpeedTime=60")
TAIL_BYTES = 64 * 1024
PROGRESS_LINE = re.compile(r"\d+% \(\d+/\d+\)")


class GitError(RuntimeError):
    pass


class GitTimeout(GitError):
    """The command was killed: too slow, stalled, or the run's time budget ran out. Retrying the same push repeats it."""


class Git:
    def __init__(
        self,
        timeout: int = 1800,
        stall_timeout: int = 900,
        deadline: float | None = None,
    ) -> None:
        self._timeout = timeout
        self._stall = stall_timeout
        self.deadline = deadline  # time.monotonic() value after which every running command is stopped
        handle, path = tempfile.mkstemp(prefix="hx-mirror-askpass-", suffix=".sh")
        with os.fdopen(handle, "w", encoding="utf-8") as script:
            script.write(ASKPASS)
        os.chmod(path, stat.S_IRWXU)
        self._askpass = path

    def close(self) -> None:
        Path(self._askpass).unlink(missing_ok=True)

    def out_of_time(self) -> bool:
        return self.deadline is not None and time.monotonic() >= self.deadline

    def _run(
        self, args: list[str], cwd: Path | None, credentials: tuple[str, str] | None
    ) -> str:
        """
        Run git in its own process group and watch it: kill the whole group (git-remote-https included) when it runs
        past git_timeout, prints no progress for stall_timeout, or the run's deadline passes
        """
        env = dict(os.environ)
        env.update(
            {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": self._askpass, "LC_ALL": "C"}
        )
        if credentials:
            env["HX_MIRROR_USER"], env["HX_MIRROR_PASS"] = credentials
        command = [
            "git",
            "-c",
            "credential.helper=",
            "-c",
            "core.askPass=" + self._askpass,
            *HTTP_OPTIONS,
            *args,
        ]
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        started = last = time.monotonic()
        buffers: dict[str, bytearray] = {"out": bytearray(), "err": bytearray()}

        def pump(stream: object, key: str, keep_all: bool) -> None:
            nonlocal last
            while True:
                chunk = stream.read1(65536)  # type: ignore[attr-defined]
                if not chunk:
                    return
                last = time.monotonic()
                buffer = buffers[key]
                buffer += chunk
                if not keep_all and len(buffer) > TAIL_BYTES:
                    del buffer[: len(buffer) - TAIL_BYTES]

        readers = [
            threading.Thread(
                target=pump, args=(process.stdout, "out", True), daemon=True
            ),
            threading.Thread(
                target=pump, args=(process.stderr, "err", False), daemon=True
            ),
        ]
        for reader in readers:
            reader.start()
        reason = ""
        while process.poll() is None:
            time.sleep(0.2)
            now = time.monotonic()
            if now - started > self._timeout:
                reason = f"git {args[0]} 超过 {self._timeout} 秒"
            elif now - last > self._stall:
                reason = f"git {args[0]} 连续 {self._stall} 秒没有进度"
            elif self.deadline is not None and now >= self.deadline:
                reason = f"git {args[0]} 被中止: 本次运行的时间预算用完"
            if reason:
                _kill_group(process)
                break
        process.wait()
        for reader in readers:
            reader.join(timeout=5)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        if reason:
            raise GitTimeout(reason)
        stdout = buffers["out"].decode("utf-8", "replace")
        if process.returncode != 0:
            detail = (
                (buffers["err"].decode("utf-8", "replace") or stdout)
                .replace("\r", "\n")
                .strip()
            )
            detail = (
                "\n".join(
                    line
                    for line in detail.splitlines()
                    if line.strip() and not PROGRESS_LINE.search(line)
                )
                or detail
            )
            if credentials and credentials[1]:
                detail = detail.replace(credentials[1], "***")
            raise GitError(f"git {args[0]} 失败: {detail[-800:]}")
        return stdout

    def fetch_mirror(
        self, directory: Path, url: str, credentials: tuple[str, str] | None
    ) -> None:
        """Keep a bare copy with exactly the source's branches and tags (no PR refs)."""
        if not (directory / "HEAD").exists():
            directory.mkdir(parents=True, exist_ok=True)
            self._run(["init", "--bare", "--quiet"], directory, None)
        self._run(
            ["fetch", "--prune", "--force", "--progress", url, *REFSPECS],
            directory,
            credentials,
        )

    def has_refs(self, directory: Path) -> bool:
        return bool(
            self._run(
                ["for-each-ref", "--count=1", "refs/heads", "refs/tags"],
                directory,
                None,
            ).strip()
        )

    def push_mirror(
        self,
        directory: Path,
        url: str,
        credentials: tuple[str, str] | None,
        prune: bool,
    ) -> int:
        """Push branches and tags; returns how many refs on the target actually changed."""
        return len(self._push_all(directory, url, credentials, prune))

    def _push_all(
        self,
        directory: Path,
        url: str,
        credentials: tuple[str, str] | None,
        prune: bool,
    ) -> set[str]:
        args = ["push", "--force", "--porcelain", "--progress"]
        if prune:
            args.append("--prune")
        return updated_refs(self._run([*args, url, *REFSPECS], directory, credentials))

    def remote_heads(
        self, url: str, credentials: tuple[str, str] | None
    ) -> dict[str, str]:
        output = self._run(["ls-remote", "--heads", url], None, credentials)
        heads: dict[str, str] = {}
        for line in output.splitlines():
            sha, _, ref = line.partition("\t")
            if ref:
                heads[ref.strip()] = sha.strip()
        return heads

    def push_in_steps(
        self,
        directory: Path,
        url: str,
        credentials: tuple[str, str] | None,
        prune: bool,
        step_mb: int,
    ) -> tuple[int, int]:
        """
        Push a large repository a slice of history at a time, then the usual full push. Each slice lands on the target
        for good, so a push cut off by a timeout or the time budget resumes from there on the next try or the next run.
        Returns (refs changed, slices pushed)
        .agents/notes/implemented/feature/2026-11-29-mirror-large-push.md
        """
        remote = self.remote_heads(url, credentials)
        have = list(remote.values())
        stepped: set[str] = set()
        pending: list[tuple[str, str]] = []
        slices = 0
        for ref, tip in self._local_heads(directory):
            base = remote.get(ref, "")
            if base == tip:
                continue
            for sha in self._checkpoints(directory, tip, base, step_mb)[:-1]:
                self._run(
                    [
                        "push",
                        "--force",
                        "--porcelain",
                        "--progress",
                        url,
                        f"{sha}:{ref}",
                    ],
                    directory,
                    credentials,
                )
                stepped.add(ref)
                have.append(sha)
                slices += 1
            pending.append((ref, tip))
        for batch in self._batches(directory, pending, have, step_mb)[:-1]:
            specs = [f"{tip}:{ref}" for ref, tip in batch]
            self._run(
                ["push", "--force", "--porcelain", "--progress", url, *specs],
                directory,
                credentials,
            )
            stepped.update(ref for ref, _ in batch)
            slices += 1
        return len(stepped | self._push_all(directory, url, credentials, prune)), slices

    def _batches(
        self,
        directory: Path,
        pending: list[tuple[str, str]],
        have: list[str],
        step_mb: int,
    ) -> list[list[tuple[str, str]]]:
        """Group branches so one push carries about step_mb the target lacks; a branch over it goes alone"""
        have, limit = list(have), step_mb * 1024 * 1024
        batches: list[list[tuple[str, str]]] = [[]]
        size = 0
        for ref, tip in pending:
            usage = self._disk_usage(directory, [tip, "--not", *have])
            if batches[-1] and size + usage > limit:
                batches.append([])
                size = 0
            batches[-1].append((ref, tip))
            size += usage
            have.append(tip)
        return batches

    def _disk_usage(self, directory: Path, revs: list[str]) -> int:
        try:
            return int(
                self._run(
                    [
                        "rev-list",
                        "--objects",
                        "--disk-usage",
                        "--ignore-missing",
                        *revs,
                    ],
                    directory,
                    None,
                )
                or 0
            )
        except (GitError, ValueError):
            return 0

    def _local_heads(self, directory: Path) -> list[tuple[str, str]]:
        output = self._run(
            ["for-each-ref", "--format=%(refname) %(objectname)", "refs/heads"],
            directory,
            None,
        )
        return [
            tuple(line.split(" ", 1)) for line in output.splitlines() if " " in line
        ]  # type: ignore[misc]

    def _checkpoints(
        self, directory: Path, tip: str, base: str, step_mb: int
    ) -> list[str]:
        """First-parent commits that split base..tip into slices of roughly step_mb on disk; the last one is tip."""
        span = tip
        if base and self._is_ancestor(directory, base, tip):
            span = f"{base}..{tip}"
        commits = self._run(
            ["rev-list", "--reverse", "--first-parent", span], directory, None
        ).split()
        if not commits:
            return [tip]
        try:
            usage = int(
                self._run(
                    ["rev-list", "--objects", "--disk-usage", span], directory, None
                ).strip()
                or 0
            )
        except GitError:
            usage = 0
        count = min(len(commits), max(1, math.ceil(usage / (step_mb * 1024 * 1024))))
        points = [
            commits[len(commits) * index // count - 1] for index in range(1, count + 1)
        ]
        return list(dict.fromkeys(points))

    def _is_ancestor(self, directory: Path, base: str, tip: str) -> bool:
        try:
            self._run(["merge-base", "--is-ancestor", base, tip], directory, None)
        except GitError:
            return False
        return True


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()


def updated_refs(porcelain: str) -> set[str]:
    """git push --porcelain marks each ref with a flag; "=" means already up to date. Returns the target refs changed."""
    refs: set[str] = set()
    for line in porcelain.splitlines():
        if "\t" in line and line[:1] in {" ", "+", "-", "*"}:
            spec = line.split("\t")[1]
            refs.add(spec.rpartition(":")[2] or spec)
    return refs


def count_updated_refs(porcelain: str) -> int:
    return len(updated_refs(porcelain))

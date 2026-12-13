"""Secure, allowlist-only command execution and read-only filesystem access.

This module is the ONLY place in HardwareMind that spawns processes or reads
files on behalf of the inspection layer. Design rules:

* ``shell=True`` is never used; commands run as an argv list.
* Only commands in ``ALLOWED_COMMANDS`` may run, resolved to fixed absolute paths.
* Every argument is validated against a per-command allowlist.
* Execution has a timeout, output is size-bounded, and a minimal environment is used.
* No privilege escalation (no sudo/pkexec). Permission problems are reported, not bypassed.
* File reads are limited to ``/proc``, ``/sys`` and ``/etc/os-release``.
* Logs contain metadata only (command name, status, duration, size), never output.
"""
from __future__ import annotations

import logging
import os
import posixpath
import re
import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Sequence

logger = logging.getLogger("hardwaremind.security")

MAX_ARG_LENGTH = 128
DEFAULT_TIMEOUT_S = 5.0
DEFAULT_MAX_OUTPUT_BYTES = 256 * 1024
SAFE_ENV = {"LC_ALL": "C", "LANG": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}

ALLOWED_READ_PREFIXES = ("/proc/", "/sys/")
ALLOWED_READ_FILES = frozenset({"/etc/os-release", "/usr/lib/os-release", "/proc", "/sys"})
_PERMISSION_MARKERS = (
    "permission denied", "operation not permitted", "must be root",
    "/dev/mem", "access denied", "not permitted",
)


class CommandStatus(str, Enum):
    SUCCESS = "success"
    NOT_FOUND = "not_found"
    PERMISSION_DENIED = "permission_denied"
    TIMEOUT = "timeout"
    REJECTED = "rejected"
    ERROR = "error"


@dataclass(frozen=True)
class CommandSpec:
    """Allowlist entry describing exactly how a command may be invoked."""

    name: str
    paths: tuple[str, ...]
    flags: frozenset[str] = frozenset()
    value_flags: dict = field(default_factory=dict)  # flag -> compiled regex for its value
    timeout_s: float = DEFAULT_TIMEOUT_S


ALLOWED_COMMANDS: dict[str, CommandSpec] = {
    "lscpu": CommandSpec("lscpu", ("/usr/bin/lscpu", "/bin/lscpu")),
    "lsblk": CommandSpec(
        "lsblk", ("/usr/bin/lsblk", "/bin/lsblk"),
        flags=frozenset({"-J", "-b", "-d"}),
        value_flags={"-o": re.compile(r"^[A-Z][A-Z0-9\-]*(,[A-Z][A-Z0-9\-]*)*$")},
    ),
    "free": CommandSpec("free", ("/usr/bin/free", "/bin/free"), flags=frozenset({"-b", "-h", "-m"})),
    "lspci": CommandSpec(
        "lspci", ("/usr/bin/lspci", "/sbin/lspci", "/usr/sbin/lspci"),
        flags=frozenset({"-nn", "-mm", "-k"}),
    ),
    "uname": CommandSpec("uname", ("/usr/bin/uname", "/bin/uname"), flags=frozenset({"-r", "-m", "-s", "-o"})),
    # Optional, read-only. Never run with sudo; typically needs root, in which case we report it.
    "dmidecode": CommandSpec(
        "dmidecode", ("/usr/sbin/dmidecode", "/sbin/dmidecode", "/usr/bin/dmidecode"),
        value_flags={"-t": re.compile(r"^(memory|16|17)$")},
    ),
}


@dataclass
class CommandResult:
    command: str
    status: CommandStatus
    stdout: str = ""
    stderr: str = ""
    returncode: Optional[int] = None
    duration_ms: float = 0.0
    truncated: bool = False
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status == CommandStatus.SUCCESS


@dataclass
class FileResult:
    path: str
    status: CommandStatus
    text: str = ""
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status == CommandStatus.SUCCESS


class CommandRejected(ValueError):
    """Raised internally when a request violates the allowlist."""


class SecureCommandExecutor:
    """Runs allowlisted read-only commands and reads allowlisted files."""

    def __init__(self, specs: Optional[dict[str, CommandSpec]] = None,
                 max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES) -> None:
        self._specs = specs if specs is not None else ALLOWED_COMMANDS
        self._max_output = max_output_bytes

    # ---- validation -------------------------------------------------
    def validate(self, command: str, args: Sequence[str]) -> tuple[CommandSpec, list[str]]:
        """Validate command name and arguments; return the spec and a clean arg list."""
        if not isinstance(command, str) or command not in self._specs:
            raise CommandRejected(f"command not allowed: {str(command)[:40]!r}")
        spec = self._specs[command]
        clean: list[str] = []
        it = iter(args)
        for arg in it:
            if not isinstance(arg, str) or len(arg) > MAX_ARG_LENGTH or "\x00" in arg or "\n" in arg:
                raise CommandRejected("invalid argument")
            if arg in spec.flags:
                clean.append(arg)
            elif arg in spec.value_flags:
                value = next(it, None)
                if value is None or not isinstance(value, str) or not spec.value_flags[arg].match(value):
                    raise CommandRejected(f"invalid value for {arg}")
                clean.extend([arg, value])
            else:
                raise CommandRejected(f"argument not allowed for {command}: {arg[:40]!r}")
        return spec, clean

    @staticmethod
    def _resolve(spec: CommandSpec) -> Optional[str]:
        for p in spec.paths:
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
        return None

    # ---- command execution -------------------------------------------
    def run(self, command: str, args: Sequence[str] = ()) -> CommandResult:
        """Run an allowlisted command. Never raises; failures are returned as a status."""
        start = time.monotonic()
        try:
            spec, clean = self.validate(command, list(args))
        except CommandRejected as exc:
            logger.warning("command rejected: %s", exc)
            return CommandResult(str(command)[:40], CommandStatus.REJECTED, message=str(exc))

        exe = self._resolve(spec)
        if exe is None:
            self._log(command, CommandStatus.NOT_FOUND, start, 0)
            return CommandResult(command, CommandStatus.NOT_FOUND, message=f"{command} is not installed")
        try:
            proc = subprocess.run(  # noqa: S603 - argv list, validated, no shell
                [exe, *clean], capture_output=True, timeout=spec.timeout_s,
                shell=False, env=dict(SAFE_ENV), stdin=subprocess.DEVNULL, check=False,
            )
        except subprocess.TimeoutExpired:
            self._log(command, CommandStatus.TIMEOUT, start, 0)
            return CommandResult(command, CommandStatus.TIMEOUT, message=f"{command} timed out")
        except FileNotFoundError:
            return CommandResult(command, CommandStatus.NOT_FOUND, message=f"{command} is not installed")
        except PermissionError:
            return CommandResult(command, CommandStatus.PERMISSION_DENIED, message=f"permission denied running {command}")
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("unexpected failure running %s", command)
            return CommandResult(command, CommandStatus.ERROR, message=f"unexpected error: {type(exc).__name__}")

        out_b, err_b = proc.stdout or b"", proc.stderr or b""
        truncated = len(out_b) > self._max_output
        stdout = out_b[: self._max_output].decode("utf-8", errors="replace")
        stderr = err_b[:4096].decode("utf-8", errors="replace")
        if proc.returncode != 0:
            low = stderr.lower()
            status = (CommandStatus.PERMISSION_DENIED if any(m in low for m in _PERMISSION_MARKERS)
                      else CommandStatus.ERROR)
            self._log(command, status, start, len(out_b))
            return CommandResult(command, status, stdout, stderr, proc.returncode,
                                 (time.monotonic() - start) * 1000, truncated,
                                 "permission denied" if status == CommandStatus.PERMISSION_DENIED
                                 else f"{command} exited with code {proc.returncode}")
        self._log(command, CommandStatus.SUCCESS, start, len(out_b))
        return CommandResult(command, CommandStatus.SUCCESS, stdout, stderr, 0,
                             (time.monotonic() - start) * 1000, truncated)

    # ---- read-only file access ---------------------------------------
    @staticmethod
    def _path_allowed(path: str) -> bool:
        if not isinstance(path, str) or "\x00" in path or not path.startswith("/"):
            return False
        norm = posixpath.normpath(path)
        return norm in ALLOWED_READ_FILES or norm.startswith(ALLOWED_READ_PREFIXES)

    def read_text_file(self, path: str, max_bytes: int = 64 * 1024) -> FileResult:
        """Read an allowlisted file (``/proc``, ``/sys``, os-release) as text."""
        if not self._path_allowed(path):
            logger.warning("file read rejected")
            return FileResult(str(path)[:80], CommandStatus.REJECTED, message="path not allowed")
        try:
            with open(os.path.normpath(path), "rb") as fh:
                data = fh.read(max_bytes)
            return FileResult(path, CommandStatus.SUCCESS, data.decode("utf-8", errors="replace"))
        except FileNotFoundError:
            return FileResult(path, CommandStatus.NOT_FOUND, message="file not found")
        except PermissionError:
            return FileResult(path, CommandStatus.PERMISSION_DENIED, message="permission denied")
        except OSError as exc:
            return FileResult(path, CommandStatus.ERROR, message=f"read error: {type(exc).__name__}")

    def list_dir(self, path: str) -> list[str]:
        """List names in an allowlisted directory; empty list on any failure."""
        if not self._path_allowed(path):
            return []
        try:
            return sorted(os.listdir(os.path.normpath(path)))
        except OSError:
            return []

    def link_target_name(self, path: str) -> Optional[str]:
        """Return the basename of a symlink target in an allowlisted location (e.g. a driver link)."""
        if not self._path_allowed(path):
            return None
        try:
            return os.path.basename(os.readlink(os.path.normpath(path)))
        except OSError:
            return None

    @staticmethod
    def _log(command: str, status: CommandStatus, start: float, nbytes: int) -> None:
        logger.info("exec command=%s status=%s duration_ms=%.1f bytes=%d",
                    command, status.value, (time.monotonic() - start) * 1000, nbytes)

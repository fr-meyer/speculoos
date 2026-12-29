"""Keep Workboard dispatch on held directories across path replacement."""

from __future__ import annotations

import os
import stat
import subprocess
import sys


def descriptor_path(fd: int) -> str:
    """Descriptor handle for writers. Use directory_fd for relative operations."""
    return f"/dev/fd/{fd}" if sys.platform == "darwin" else f"/proc/self/fd/{fd}"


def root_path(fd: int) -> str:
    """Resolve an authorized root for path comparison, never for opening children."""
    if sys.platform == "darwin":
        import fcntl

        if not hasattr(fcntl, "F_GETPATH"):
            raise OSError("workspace root lookup is unavailable")
        raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
        path = os.fsdecode(raw.split(b"\0", 1)[0])
    else:
        path = os.readlink(descriptor_path(fd))
    if path.endswith(" (deleted)") or not os.path.samestat(
        os.fstat(fd), os.stat(path, follow_symlinks=False),
    ):
        raise OSError("workspace root was replaced")
    return path


def _trusted_executable(*candidates: str) -> str:
    """Require a root-owned executable reached only through trusted directories."""
    for candidate in candidates:
        try:
            executable = os.path.realpath(candidate, strict=True)
            metadata = os.stat(executable)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_uid != 0
                or metadata.st_mode & 0o022
                or not metadata.st_mode & 0o111
            ):
                continue
            directory = os.path.dirname(executable)
            while True:
                parent = os.stat(directory)
                if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or parent.st_mode & 0o022:
                    break
                if directory == "/":
                    return executable
                directory = os.path.dirname(directory)
        except (OSError, ValueError):
            continue
    raise PermissionError("Workboard dispatch requires trusted system executables")


def git_rev_parse(fd: int, *args: str) -> subprocess.CompletedProcess[str]:
    """Run Git inside the held directory, without changing the parent's cwd."""
    argv = [_trusted_executable("/usr/bin/git", "/bin/git"), "rev-parse", *args]
    cwd = descriptor_path(fd)
    if sys.platform == "darwin":
        # Darwin /dev/fd/N is a handle but cannot serve as cwd. Only the
        # isolated child changes directory. No shell, inherited Git config,
        # preexec_fn, or lookup by the original pathname is involved.
        cwd = "/"
        argv = [
            _trusted_executable("/usr/bin/python3"), "-I", "-S", "-c",
            "import os,sys; os.fchdir(int(sys.argv[1])); os.execv(sys.argv[2], sys.argv[2:])",
            str(fd), *argv,
        ]
    return subprocess.run(
        argv, cwd=cwd, pass_fds=(fd,), env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        capture_output=True, text=True, timeout=10, check=False,
    )

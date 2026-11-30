"""Trusted Linux entrypoint for the attachment sandbox."""

import ctypes
import errno
import json
import os
import platform
import sys

MAX_INPUT_BYTES = 64 * 1024
_LANDLOCK_CREATE, _LANDLOCK_ADD, _LANDLOCK_RESTRICT = 444, 445, 446
_PR_SET_NO_NEW_PRIVS = 38
_LANDLOCK_CREATE_VERSION = 1
_LANDLOCK_RULE_PATH_BENEATH = 1
# Handle all v3 filesystem rights, including reparenting and truncation.
_FS_RIGHTS_V3 = (1 << 15) - 1
_READ_FILE = 1 << 2
_SCMP_ACT_ALLOW = 0x7FFF0000
_SCMP_ACT_ERRNO = 0x00050000
_SCMP_CMP_MASKED_EQ = 7
_SYSCALLS = (
    b"read", b"write", b"close", b"brk", b"mmap", b"munmap",
    b"mremap", b"mprotect", b"futex", b"rt_sigreturn", b"exit", b"exit_group",
)


class _PathRule(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("allowed_access", ctypes.c_uint64),
        ("parent_fd", ctypes.c_int32),
    ]


class _SyscallArg(ctypes.Structure):
    _fields_ = [
        ("arg", ctypes.c_uint),
        ("op", ctypes.c_uint),
        ("mask", ctypes.c_uint64),
        ("value", ctypes.c_uint64),
    ]


def _check(result: int) -> int:
    if result < 0:
        raise OSError(ctypes.get_errno() or errno.EPERM, "sandbox setup")
    return result


def _restrict_files(directory: str) -> None:
    if platform.machine() not in {"x86_64", "aarch64"}:
        raise OSError(errno.ENOSYS, "unsupported sandbox architecture")
    libc = ctypes.CDLL(None, use_errno=True)
    abi = _check(libc.syscall(_LANDLOCK_CREATE, 0, 0, _LANDLOCK_CREATE_VERSION))
    if abi < 3:
        raise OSError(errno.ENOSYS, "Landlock ABI 3 required")
    rights = ctypes.c_uint64(_FS_RIGHTS_V3)
    ruleset = _check(libc.syscall(_LANDLOCK_CREATE, ctypes.byref(rights), 8, 0))
    try:
        folder = os.open(directory, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            rule = _PathRule(_READ_FILE, folder)
            _check(libc.syscall(
                _LANDLOCK_ADD, ruleset, _LANDLOCK_RULE_PATH_BENEATH,
                ctypes.byref(rule), 0,
            ))
        finally:
            os.close(folder)
        _check(libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0))
        _check(libc.syscall(_LANDLOCK_RESTRICT, ruleset, 0))
    finally:
        os.close(ruleset)


def _restrict_syscalls(library: ctypes.CDLL) -> None:
    library.seccomp_init.argtypes = [ctypes.c_uint32]
    library.seccomp_init.restype = ctypes.c_void_p
    library.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    library.seccomp_rule_add.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint,
    ]
    library.seccomp_rule_add_array.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint,
        ctypes.POINTER(_SyscallArg),
    ]
    library.seccomp_load.argtypes = [ctypes.c_void_p]
    library.seccomp_release.argtypes = [ctypes.c_void_p]
    policy = library.seccomp_init(_SCMP_ACT_ERRNO | errno.EPERM)
    if not policy:
        raise OSError(errno.ENOMEM, "seccomp init")
    try:
        for name in _SYSCALLS:
            syscall = library.seccomp_syscall_resolve_name(name)
            if syscall < 0 or library.seccomp_rule_add(
                policy, _SCMP_ACT_ALLOW, syscall, 0
            ) < 0:
                raise OSError(errno.EPERM, "seccomp rule")
        openat = library.seccomp_syscall_resolve_name(b"openat")
        # O_PATH handles can otherwise expose metadata despite Landlock.
        flags = _SyscallArg(2, _SCMP_CMP_MASKED_EQ, os.O_PATH, 0)
        if openat < 0 or library.seccomp_rule_add_array(
            policy, _SCMP_ACT_ALLOW, openat, 1, ctypes.byref(flags),
        ) < 0:
            raise OSError(errno.EPERM, "seccomp open rule")
        if library.seccomp_load(policy) < 0:
            raise OSError(errno.EPERM, "seccomp load")
    finally:
        library.seccomp_release(policy)


def isolate(directory: str) -> None:
    """Enter both policies before processing any untrusted text."""
    import resource

    library = ctypes.CDLL("libseccomp.so.2", use_errno=True)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (128 * 1024**2, 128 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (2, 3))
    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
    _restrict_files(directory)
    _restrict_syscalls(library)


def inspect_file(directory: str) -> dict[str, int]:
    fd = os.open(directory + "/input.txt", os.O_RDONLY | os.O_NOFOLLOW)
    try:
        raw = bytearray()
        while len(raw) <= MAX_INPUT_BYTES:
            block = os.read(fd, MAX_INPUT_BYTES + 1 - len(raw))
            if not block:
                break
            raw.extend(block)
    finally:
        os.close(fd)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError("sandbox input is too large")
    text = raw.decode("utf-8")
    return {
        "bytes": len(raw), "lines": len(text.splitlines()), "words": len(text.split()),
    }


def main(directory: str) -> None:
    try:
        isolate(directory)
    except (OSError, ValueError):
        os._exit(70)
    try:
        result = inspect_file(directory)
        os.write(1, json.dumps(result).encode("ascii"))
    except (OSError, ValueError):
        os._exit(71)
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv[1])

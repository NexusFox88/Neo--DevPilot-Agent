"""
Resolve user paths for paired (remote) filesystem tools — PURELY LEXICALLY.

The resolver runs on the SERVER, but the path names a filesystem on the
PAIRED LAPTOP. The server cannot see that filesystem, so it must never
probe it: the previous implementation called `root.is_dir()` /
`Path.resolve()` host-side, which meant every valid laptop path "did not
exist" inside the Linux container and every paired_* tool call failed with
"Workspace root is not a directory" — the agent then told the user the
(correct) path was wrong.

Rules of this module:
  - All operations use ntpath/posixpath — pure string grammars, no I/O.
    The grammar is chosen by the SHAPE of the path (drive letter / UNC vs
    leading slash).
  - Existence is the laptop agent's authority; this module only checks
    what can be checked from the string itself: workspace containment
    (after lexical ..-collapsing) and blocked system prefixes.
  - `~`-relative paths pass through untouched: the laptop expands them
    against ITS home directory (server-side expanduser would lie).
"""

from __future__ import annotations

import ntpath
import posixpath
import re

__all__ = ["resolve_paired_path"]

_WIN_DRIVE_ABS = re.compile(r"^[A-Za-z]:[\\/]")   # C:\ or C:/ (but not C:rel)
_WIN_UNC = re.compile(r"^\\\\")                    # \\server\share

_BLOCKED_PREFIXES_WIN = (
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
)
_BLOCKED_PREFIXES_POSIX = (
    "/etc", "/usr", "/bin", "/sbin", "/var", "/sys", "/proc",
)


def _is_windows_style(path: str) -> bool:
    return bool(_WIN_DRIVE_ABS.match(path) or _WIN_UNC.match(path))


def _norm(path: str, windows: bool) -> str:
    """Lexically normalize in the path's own grammar (no filesystem)."""
    if windows:
        return ntpath.normpath(path.replace("/", "\\"))
    return posixpath.normpath(path)


def _is_abs(path: str, windows: bool) -> bool:
    if windows:
        return ntpath.isabs(path)
    return posixpath.isabs(path)


def _within(full: str, root: str, windows: bool) -> bool:
    """Containment after normalization. Windows paths compare case-blind."""
    if windows:
        f = ntpath.normcase(full)
        r = ntpath.normcase(root)
        sep = "\\"
    else:
        f, r = full, root
        sep = "/"
    return f == r or f.startswith(r + sep)


def _blocked(full: str, windows: bool) -> str | None:
    if windows:
        f = ntpath.normcase(full)
        for prefix in _BLOCKED_PREFIXES_WIN:
            if f.startswith(prefix):
                return f"Access denied: protected path ({prefix})"
    else:
        for prefix in _BLOCKED_PREFIXES_POSIX:
            if full.startswith(prefix):
                return f"Access denied: protected path ({prefix})"
    return None


def resolve_paired_path(user_path: str, workspace_root: str | None) -> tuple[str | None, str | None]:
    """
    Resolve a path for remote agent FS operations.

    Returns (resolved_path, error_message). On success error is None.
    The result is a lexically-normalized string; nothing touches this
    machine's filesystem.
    """
    raw = (user_path or "").strip()
    if not raw:
        return None, "path is required"

    # `~` expands on the laptop (its home), not here.
    if raw.startswith("~"):
        return raw, None

    if not workspace_root or not workspace_root.strip():
        # No workspace scope: pass through lexically-normalized and let the
        # laptop resolve relatives against its own working directory.
        windows = _is_windows_style(raw)
        normalized = _norm(raw, windows)
        blocked = _blocked(normalized, windows)
        if blocked:
            return None, blocked
        return normalized, None

    root_raw = workspace_root.strip()
    windows = _is_windows_style(root_raw)
    root = _norm(root_raw, windows)

    if _is_abs(raw, windows):
        candidate = _norm(raw, windows)
    else:
        # Absolute in the OTHER grammar (posix path under a Windows root or
        # vice versa) — cannot live under this root.
        other_absolute = _is_windows_style(raw) if not windows else posixpath.isabs(raw)
        if other_absolute:
            return None, f"Path must stay inside workspace: {workspace_root}"
        joined = root + ("\\" if windows else "/") + raw
        candidate = _norm(joined, windows)

    if not _within(candidate, root, windows):
        return None, f"Path must stay inside workspace: {workspace_root}"

    blocked = _blocked(candidate, windows)
    if blocked:
        return None, blocked

    return candidate, None

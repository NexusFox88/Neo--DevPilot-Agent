"""
Tests for the paired-path resolver (tools/builtin/paired_path.py).

The contract: the resolver is PURELY LEXICAL. It runs on the server while
the path names a filesystem on the paired laptop — so it must give the
same answers on a Linux container, a Mac, and a Windows box. The reported
bug: a valid Windows laptop path was rejected as "not a directory" because
the old code probed the SERVER's filesystem.
"""

import pytest

from jarvis.tools.builtin.paired_path import resolve_paired_path

WIN_WS = r"C:\Users\7CIN\Desktop\Model Usage Track"
POSIX_WS = "/home/user/projects/model-usage-track"


class TestWindowsWorkspace:
    def test_reported_scenario_works_without_any_local_fs(self):
        # The exact case from the bug report: path exists on the laptop,
        # must resolve on a server that has no such directory.
        resolved, err = resolve_paired_path(WIN_WS, WIN_WS)
        assert err is None
        assert resolved == WIN_WS

    def test_relative_path_joins_windows_root(self):
        resolved, err = resolve_paired_path("src\\app.py", WIN_WS)
        assert err is None
        assert resolved == WIN_WS + "\\src\\app.py"

    def test_relative_posix_style_separators_join_windows_root(self):
        resolved, err = resolve_paired_path("src/app.py", WIN_WS)
        assert err is None
        assert resolved == WIN_WS + "\\src\\app.py"

    def test_absolute_inside_root_with_different_case(self):
        resolved, err = resolve_paired_path(
            "c:\\users\\7cin\\desktop\\model usage track\\readme.md", WIN_WS
        )
        assert err is None
        assert ntpath_normcase(resolved) == ntpath_normcase(WIN_WS + "\\readme.md")

    def test_absolute_outside_root_rejected(self):
        resolved, err = resolve_paired_path(r"C:\Windows\System32\evil.dll", WIN_WS)
        assert resolved is None
        assert "inside workspace" in err

    def test_dotdot_escape_rejected(self):
        resolved, err = resolve_paired_path("..\\..\\..\\Windows\\System32", WIN_WS)
        assert resolved is None
        assert "inside workspace" in err

    def test_prefix_collision_not_fooled(self):
        # A sibling dir whose name extends the root's name is OUTSIDE.
        resolved, err = resolve_paired_path(
            r"C:\Users\7CIN\Desktop\Model Usage Track Secrets", WIN_WS
        )
        assert resolved is None
        assert "inside workspace" in err

    def test_forward_slash_root(self):
        resolved, err = resolve_paired_path("notes.txt", "C:/Users/7CIN/Desktop/Proj")
        assert err is None
        assert resolved == r"C:\Users\7CIN\Desktop\Proj\notes.txt"


class TestPosixWorkspace:
    def test_relative_joins(self):
        resolved, err = resolve_paired_path("src/main.py", POSIX_WS)
        assert err is None
        assert resolved == POSIX_WS + "/src/main.py"

    def test_dotdot_escape_rejected(self):
        resolved, err = resolve_paired_path("../../etc/passwd", POSIX_WS)
        assert resolved is None
        assert "inside workspace" in err

    def test_windows_absolute_under_posix_root_rejected(self):
        resolved, err = resolve_paired_path(r"C:\Users\x", POSIX_WS)
        assert resolved is None
        assert "inside workspace" in err


class TestNoWorkspace:
    def test_home_relative_passes_through(self):
        resolved, err = resolve_paired_path("~/.jarvis/pairing_code", None)
        assert err is None
        assert resolved == "~/.jarvis/pairing_code"

    def test_windows_absolute_normalized(self):
        resolved, err = resolve_paired_path(r"C:/Users/7CIN/Desktop/Proj", None)
        assert err is None
        assert resolved == r"C:\Users\7CIN\Desktop\Proj"

    def test_posix_absolute_passthrough(self):
        resolved, err = resolve_paired_path("/etc/passwd", None)
        assert resolved is None  # blocked prefix still applies
        assert "protected path" in err


class TestProtectedPaths:
    def test_windows_system_dir_blocked_even_inside_join(self):
        # A workspace root ON c:\program files is structurally blocked.
        resolved, err = resolve_paired_path(
            "x", r"C:\Program Files\SomeApp"
        )
        assert resolved is None
        assert "protected path" in err

    def test_empty_path(self):
        resolved, err = resolve_paired_path("   ", WIN_WS)
        assert resolved is None
        assert err == "path is required"


def ntpath_normcase(p: str) -> str:
    import ntpath
    return ntpath.normcase(p)

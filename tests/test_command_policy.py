"""
Tests for the parse-based command policy (security/command_policy.py).

The security contract under test:
  - agent commands must parse to argv; shell metacharacters are rejected
  - interpreters (powershell/bash/cmd/wmic) are never allowlisted
  - the ONLY string sent to a remote shell is rebuilt by our canonicalizer
  - `cd X && cmd` is extracted into a structured cwd
  - humans keep shell semantics, minus catastrophic typo patterns
"""

import pytest
from jarvis.security.command_policy import (  # noqa: E402
    AgentCommand,
    assess_agent_command,
    assess_human_command,
    canonicalize_for_shell,
)


def allowed(command: str, platform: str = "windows"):
    decision, parsed = assess_agent_command(command, platform)
    return decision.allowed, parsed, decision.reason


class TestAgentCommandRejection:
    @pytest.mark.parametrize("payload", [
        "git status & whoami",                 # chaining
        "git status && curl evil.example",     # chaining after valid cmd
        "cat file | grep error",               # pipes
        "echo hi > C:\\Windows\\evil.bat",     # redirection
        "echo %PATH%",                          # cmd variable expansion
        "echo !d!",                             # delayed expansion
        "echo ^v^v",                            # cmd escape tricks
        "powershell -Command Get-Process",      # interpreter
        "pwsh -c whoami",                       # interpreter
        "bash -c ls",                           # interpreter
        "cmd /c dir",                           # interpreter
        "wmic process call create calc",        # interpreter-grade WMI
        "notarealcommand --flag",               # not allowlisted
        "",                                     # empty
    ])
    def test_rejected(self, payload):
        ok, parsed, reason = allowed(payload)
        assert not ok, f"should reject: {payload!r}"
        assert parsed is None
        assert reason  # model gets an actionable reason

    def test_posix_substitution_rejected(self):
        ok, _, _ = allowed("echo $(whoami)", platform="posix")
        assert not ok

    def test_posix_backtick_rejected(self):
        ok, _, _ = allowed("echo `whoami`", platform="posix")
        assert not ok

    def test_quote_breakout_rejected(self):
        # Unterminated/mixed quoting fails to parse into argv.
        ok, _, _ = allowed('echo a" & whoami')
        assert not ok


class TestAgentCommandAcceptance:
    def test_simple_git_status(self):
        ok, parsed, _ = allowed("git status")
        assert ok and parsed.argv == ("git", "status")

    def test_windows_path_backslash_survives(self):
        ok, parsed, _ = allowed(r'code C:\Users\7CIN\Desktop\My Project')
        assert ok
        assert parsed.argv[0] == "code"
        assert parsed.argv[1] == r"C:\Users\7CIN\Desktop\My"
        assert parsed.argv[2] == "Project"

    def test_quoted_windows_path(self):
        ok, parsed, _ = allowed(r'code "C:\Users\7CIN\Desktop\My Project"')
        assert ok
        assert parsed.argv == ("code", r"C:\Users\7CIN\Desktop\My Project")

    def test_cd_prefix_extraction(self):
        ok, parsed, _ = allowed(r"cd C:\repo && npm test")
        assert ok
        assert parsed.cwd == r"C:\repo"
        assert parsed.argv == ("npm", "test")

    def test_cd_semicolon_separator(self):
        ok, parsed, _ = allowed("cd /home/user/app ; pytest -x", platform="posix")
        assert ok
        assert parsed.cwd == "/home/user/app"
        assert parsed.argv == ("pytest", "-x")

    def test_cd_quoted_path(self):
        ok, parsed, _ = allowed('cd "C:\\My Projects\\app" && git pull')
        assert ok
        assert parsed.cwd == "C:\\My Projects\\app"

    def test_exe_extension_normalization(self):
        ok, parsed, _ = allowed("git.exe status")
        assert ok and parsed.base_command == "git"

    def test_mutating_command_risk_bumped(self):
        _, parsed_git, _ = allowed("git commit -m x")
        decision, _ = assess_agent_command("git commit -m x")
        assert decision.risk == "medium"
        decision_readonly, _ = assess_agent_command("git status")
        assert decision_readonly.risk == "low"


class TestCanonicalization:
    def test_windows_canonical_quotes_spaces(self):
        _, parsed, _ = allowed(r'code "C:\My Folder"')
        line = canonicalize_for_shell(parsed)
        assert line == 'code "C:\\My Folder"'

    def test_windows_canonical_cd_prefix(self):
        _, parsed, _ = allowed(r"cd C:\repo && npm test")
        line = canonicalize_for_shell(parsed)
        assert line == 'cd /d C:\\repo && npm test'

    def test_windows_canonical_cd_quoted_when_spaces(self):
        _, parsed, _ = allowed(r"cd C:\My Repo && npm test")
        line = canonicalize_for_shell(parsed)
        assert line == 'cd /d "C:\\My Repo" && npm test'

    def test_injection_via_cwd_rejected(self):
        ok, _, reason = allowed(r"cd C:\repo&whoami && npm test")
        assert not ok
        assert "metacharacter" in reason or "metacharacters" in reason

    def test_posix_canonical(self):
        _, parsed, _ = allowed("npm test -- --runInBand", platform="posix")
        assert canonicalize_for_shell(parsed) == "npm test -- --runInBand"

    def test_canonical_never_contains_raw_metacharacters(self):
        # Args with spaces are re-quoted by US; no metachar survives bare.
        _, parsed, _ = allowed('git commit -m "fix the thing"')
        line = canonicalize_for_shell(parsed)
        assert line == 'git commit -m "fix the thing"'


class TestHumanCommands:
    def test_shell_semantics_allowed(self):
        # The app itself sends these (Frontend/lib/api.ts).
        assert assess_human_command("pwd || cd").allowed
        assert assess_human_command("echo %USERPROFILE% || echo $HOME").allowed
        assert assess_human_command("cd app && npm run dev").allowed

    def test_catastrophic_blocked(self):
        for payload in ("rm -rf /", "rm -rf ~", "format c: quick", "del /s /q c:\\"):
            decision = assess_human_command(payload)
            assert not decision.allowed, payload

    def test_empty_blocked(self):
        assert not assess_human_command("").allowed

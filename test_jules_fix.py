import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from jarvis.api.v1.mobile.external_agents import (
    _build_jules_issue_cmd,
    _is_assignee_error,
    JulesRequest,
)

t = "dGl0bGU="  # base64 of 'title'
b = "Ym9keQ=="  # base64 of 'body'

print("WIN w/ assignee :", _build_jules_issue_cmd("itsmeavanish/Neo--DevPilot-Agent", t, b, "jules", True))
print()
print("WIN no assignee :", _build_jules_issue_cmd("itsmeavanish/Neo--DevPilot-Agent", t, b, None, True))
print()
print("UNIX w/ assignee:", _build_jules_issue_cmd("acme/repo", t, b, "jules", False))
print()
print("UNIX no assignee:", _build_jules_issue_cmd("acme/repo", t, b, None, False))
print()
print("assignee-err T  :", _is_assignee_error("Validation Failed: 'jules' is not a collaborator"))
print("assignee-err T2 :", _is_assignee_error("HTTP 404: assignee not found"))
print("assignee-err F  :", _is_assignee_error("network unreachable"))
print()
r = JulesRequest(intent="do something", assignee="@me")
print("custom assignee :", r.assignee)
r2 = JulesRequest(intent="x")
print("default assignee:", r2.assignee)
r3 = JulesRequest(intent="x", assignee="")
print("empty assignee  :", repr(r3.assignee))
print("OK")

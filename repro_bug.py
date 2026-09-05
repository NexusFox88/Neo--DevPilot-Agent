import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from jarvis.agent.planner import Planner

cases = [
    r"Open Folder C:\Users\7CIN\Desktop\LangChainAgent",
    r"open folder C:\Users\7CIN\Desktop\LangChainAgent",
    r"Open C:\Users\7CIN\Desktop\LangChainAgent",
    r"code C:\Users\7CIN\Desktop\My Project",
    r"open file C:\Users\7CIN\Desktop\foo.py",
    r'Open Folder "C:\Users\7CIN\Desktop\LangChainAgent"',
    r"code",
]

for c in cases:
    action, path = Planner._parse_open_intent(c)
    print(f"{c!r:60} -> action={action!r}, path={path!r}")

# Also verify the generated plan for the exact user command
print("\n--- Plan for exact user command ---")
plan = Planner()._parse_simple_intent(r"Open Folder C:\Users\7CIN\Desktop\LangChainAgent")
for s in plan.steps:
    print(s.tool_name, s.params)

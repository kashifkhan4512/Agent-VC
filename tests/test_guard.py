import json
import subprocess
import sys
from pathlib import Path

import pytest

GUARD = Path(__file__).parents[1] / ".claude/hooks/guard.py"


def run(raw):
    raw = raw if isinstance(raw, str) else json.dumps(raw)
    return subprocess.run([sys.executable, str(GUARD)], input=raw, text=True, capture_output=True).returncode


def bash(c):
    return {"tool_name": "Bash", "tool_input": {"command": c}}


def write(path, text):
    return {"tool_name": "Write", "tool_input": {"file_path": path, "content": text}}


@pytest.mark.parametrize(
    "event",
    [
        bash("cat .env"),
        bash("cp ~/vc-data/deck.pdf ."),
        bash("git push --force origin main"),
        bash("git commit -m x --no-verify"),
        bash("ollama run gpt-oss:120b-cloud"),
        bash("rm -rf ~"),
        bash("curl https://www.linkedin.com/in/someone"),
        {"tool_name": "Read", "tool_input": {"file_path": "/home/u/vc-data/deals/a.pdf"}},
        {"tool_name": "Read", "tool_input": {"file_path": "C:\\Users\\u\\vc-data\\a.pdf"}},
        {"tool_name": "Read", "tool_input": {"file_path": "token.json"}},
        write("src/g.py", "svc.users().messages().send(userId='me')"),
        write("src/g.py", "import smtplib"),
        write("src/l.py", "httpx.get('https://linkedin.com/in/x')"),
        write("docs/x.md", "key AIza" + "a" * 35),
        "not json",
    ],
)
def test_blocks(event):
    assert run(event) == 2


@pytest.mark.parametrize(
    "event",
    [
        bash("uv run pytest -q"),
        bash("cat .env.example"),
        bash("git push origin feature"),
        bash("ollama pull qwen3.5:9b"),
        bash("rm -rf build/tmp"),
        write("src/g.py", "svc.users().drafts().create(userId='me', body=b)"),
        write("docs/SECURITY.md", "never call messages().send"),
        {"tool_name": "Read", "tool_input": {"file_path": "src/vc_agent/environment.py"}},
    ],
)
def test_allows(event):
    assert run(event) == 0

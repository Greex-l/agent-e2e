import json

import pytest

from agent_e2e.explorer import explore, validate_origin


def test_explorer_runs_open_and_snapshot(tmp_path, monkeypatch):
    commands = []

    class Result:
        returncode = 0
        stdout = "snapshot"
        stderr = ""

    monkeypatch.setattr("agent_e2e.explorer.shutil.which", lambda _: "playwright-cli")
    monkeypatch.setattr(
        "agent_e2e.explorer.subprocess.run",
        lambda command, **kwargs: commands.append(command) or Result(),
    )
    path = explore("http://127.0.0.1:4173", tmp_path, "session-1")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [item[2] for item in commands] == ["open", "snapshot"]
    assert data[0]["command"][0] == "playwright-cli"


@pytest.mark.parametrize(
    "url", ["ftp://example.invalid", "http://user@example.invalid", "http://x/?q=1"]
)
def test_explorer_rejects_unsafe_origin(url):
    with pytest.raises(ValueError):
        validate_origin(url)

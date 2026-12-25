import json
from pathlib import Path

from agent_e2e.cli import main
from tools.parallel_demo import create


def test_isolated_repair_wave(tmp_path):
    suite = tmp_path / "retired"
    cases = create(suite)
    before = {case.file: case.file.read_bytes() for case in cases}
    adapter = tmp_path / "adapter.py"
    adapter.write_text(
        """
import json,sys
packet=json.load(sys.stdin)
assert packet["category"]=="locator-review"
assert any("buy-print" in note["text"] for note in packet["sources"])
source=packet["source"].replace('page.get_by_role("button", name="Add to basket")','page.get_by_test_id("buy-print")')
print(json.dumps({"decision":"repair","candidate":source}))
""",
        encoding="utf-8",
    )
    index = tmp_path / "index.npz"
    assert main(["index", "--output", str(index)]) == 0
    assert (
        main(
            [
                "maintain",
                "--suite",
                str(suite),
                "--variant",
                "drift",
                "--out",
                str(tmp_path),
                "--probe",
                "1",
                "--streak",
                "1",
                "--workers",
                "3",
                "--repair-workers",
                "2",
                "--db",
                str(index),
                "--proposer",
                str(adapter),
            ]
        )
        == 0
    )
    state = json.loads(
        next(Path(tmp_path).glob("maintenance-*/maintenance.json")).read_text(encoding="utf-8")
    )
    assert state["summary"]["repaired"] == state["summary"]["issues"] == 3
    assert len(list(tmp_path.rglob("change.diff"))) == 3
    assert state["waves"][-1]["ok"] and not state["waves"][0]["ok"]
    assert all(p.read_bytes() == body for p, body in before.items())

"""Changes outside the documented repair surface must be escalated."""

import pytest

from agent_e2e.bench import ORDER, ORIGINAL, reference_patch
from agent_e2e.guard import verdict

SOURCE = ORDER.read_text(encoding="utf-8")


def test_real_demo_patch_is_a_locator_edit():
    assert verdict(SOURCE, reference_patch(SOURCE))["allowed"]
    assert verdict(SOURCE, "# note\n" + SOURCE)["allowed"]


@pytest.mark.parametrize(
    "change",
    [
        SOURCE.replace('"$36.00"', '"$40.00"'),
        SOURCE.replace("ui.check_text", "ui.check_visible"),
        SOURCE.replace("test_studio_discount", "hidden_test"),
        SOURCE.replace("def test_", "@pytest.mark.skip\ndef test_"),
        SOURCE.replace("def test_", "@pytest.mark.xfail\ndef test_"),
        SOURCE.replace("ui.open", "return\n        ui.open"),
        SOURCE.replace("ui.open", "page.wait_for_timeout(6000)\n        ui.open"),
        SOURCE.replace("ui.open", "pytest.skip()\n        ui.open"),
        SOURCE.replace(ORIGINAL, "page.get_by_test_id(get_value())"),
        SOURCE.replace(ORIGINAL, 'other_page.get_by_test_id("buy-print")'),
        SOURCE.replace("PAPER10", "PAPER50"),
        SOURCE.replace("ui.click(", "ui.click(force=True, locator="),
        SOURCE[: SOURCE.rfind("ui.check_text")],
        "invalid python(",
    ],
)
def test_requires_review(change):
    assert not verdict(SOURCE, change)["allowed"]

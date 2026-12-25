"""Create a disposable three-case suite that shares a retired locator."""

import argparse
from pathlib import Path

from agent_e2e.shards import prepare


def create(folder: Path):
    folder.mkdir(parents=True, exist_ok=False)
    cases = prepare(None, folder, 0)
    for case in cases:
        text = case.file.read_text(encoding="utf-8")
        replacement = text.replace(
            'page.get_by_test_id("buy-print")', 'page.get_by_role("button", name="Add to basket")'
        )
        case.file.write_text(replacement, encoding="utf-8", newline="\n")
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    output = parser.parse_args().folder
    print(f"Prepared {len(create(output))} independent cases in {output}")

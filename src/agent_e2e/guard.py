"""A narrow review policy. Approve only literal locator edits in known UI calls."""

import ast
from pathlib import Path

LOCATORS = {
    "get_by_role",
    "get_by_test_id",
    "get_by_label",
    "get_by_placeholder",
    "get_by_text",
    "get_by_title",
    "get_by_alt_text",
    "locator",
}
ACTIONS = {"click", "fill", "check_text", "check_visible"}


def is_locator(node: ast.expr) -> bool:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr not in LOCATORS or len(node.args) != 1:
        return False
    if not (isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
        return False
    return all(
        kw.arg in {"name", "exact"}
        and isinstance(kw.value, ast.Constant)
        and isinstance(kw.value.value, (str, bool))
        for kw in node.keywords
    )


class Policy(ast.NodeTransformer):
    """Keep the receiver, assertion, expected value, control flow and actions intact."""

    def visit_Call(self, node: ast.Call) -> ast.Call:
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "ui"
            and func.attr in ACTIONS
            and node.args
            and is_locator(node.args[0])
        ):
            # Preserve the expression to the left of .get_by_*(). A different page
            # or a newly introduced function call must go to a human reviewer.
            locator = node.args[0]
            locator.func.attr = "<reviewed-locator>"
            locator.args = []
            locator.keywords = []
        return self.generic_visit(node)


def verdict(before: str, after: str) -> dict:
    try:
        baseline = ast.parse(before)
        candidate = ast.parse(after)
        compile(candidate, "<candidate>", "exec")
    except (SyntaxError, ValueError) as exc:
        return {"allowed": False, "reason": f"Invalid Python ({type(exc).__name__})"}
    if ast.dump(baseline) == ast.dump(candidate):
        return {"allowed": True, "reason": "No executable change"}
    if ast.dump(Policy().visit(baseline)) != ast.dump(Policy().visit(candidate)):
        return {"allowed": False, "reason": "Change outside literal locators. Review required."}
    return {"allowed": True, "reason": "Locator-only edit. Verify against both app versions."}


def compare(before: Path, after: Path) -> dict:
    return verdict(before.read_text(encoding="utf-8"), after.read_text(encoding="utf-8"))

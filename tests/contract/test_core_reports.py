import ast
import inspect
from pathlib import Path

from apps.core import api as core
from apps.reports import api as reports


def test_original_signatures():
    expected = {
        core.transition: ["req", "to_status", "actor", "reason"],
        core.relations_of: ["user", "req"],
        core.sections_for: ["user", "req"],
        core.checkers_of: ["travel_type"],
        core.cost_leaders_of: ["cost_dept"],
        core.dept_leaders_of: ["dept"],
        core.notify: ["user_ids", "kind", "req", "message"],
        core.closed_requests: ["month"],
        reports.dispatch: ["req"],
        reports.activate: ["req"],
        reports.sign: ["report", "leader", "comment"],
        reports.section_context: ["req", "user"],
        reports.pending_tasks_for: ["user"],
    }
    for function, names in expected.items():
        assert list(inspect.signature(function).parameters) == names
    assert inspect.signature(core.transition).parameters["reason"].default == ""


def test_cross_app_imports_only_api():
    root = Path(__file__).resolve().parents[2]
    for app in ("core", "reports"):
        for path in (root / "apps" / app).rglob("*.py"):
            if "migrations" in path.parts:
                continue
            for node in ast.walk(ast.parse(path.read_text())):
                if (
                    isinstance(node, ast.ImportFrom)
                    and node.module
                    and node.module.startswith("apps.")
                ):
                    target = node.module.split(".")
                    if target[1] != app:
                        assert len(target) == 3 and target[2] == "api", (path, node.module)

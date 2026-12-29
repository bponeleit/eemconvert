"""Guard test ensuring all Python source files stay Python 3.5 compatible."""

import ast
import os
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FORBIDDEN_NODE_NAMES = (
    "JoinedStr",       # f-strings (3.6+)
    "FormattedValue",  # f-strings (3.6+)
    "AnnAssign",       # PEP 526 variable annotations (3.6+)
    "NamedExpr",       # walrus operator := (3.8+)
    "Match",           # structural pattern matching (3.10+)
)


def _iter_source_files():
    targets = [os.path.join(REPO_ROOT, "watermeter")]
    for subdir in ("src", "tests"):
        base = os.path.join(REPO_ROOT, subdir)
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                if name.endswith(".py"):
                    targets.append(os.path.join(root, name))
    return sorted(targets)


class TestPython35Compatibility(unittest.TestCase):
    def test_no_post_py35_syntax(self):
        forbidden = tuple(
            getattr(ast, name) for name in FORBIDDEN_NODE_NAMES if hasattr(ast, name)
        )
        for path in _iter_source_files():
            with open(path, "r", encoding="utf-8") as handle:
                source = handle.read()
            tree = ast.parse(source, filename=path)
            for node in ast.walk(tree):
                if isinstance(node, forbidden):
                    self.fail(
                        "%s line %d uses post-Python-3.5 syntax: %s"
                        % (path, getattr(node, "lineno", -1), type(node).__name__)
                    )
                if isinstance(node, ast.arguments) and getattr(node, "posonlyargs", []):
                    self.fail(
                        "%s line %d uses positional-only arguments (3.8+)"
                        % (path, getattr(node, "lineno", -1))
                    )
                if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                    for alias in node.names:
                        if alias.name == "annotations":
                            self.fail(
                                "%s line %d uses 'from __future__ import annotations' (3.7+)"
                                % (path, getattr(node, "lineno", -1))
                            )


if __name__ == "__main__":
    unittest.main()

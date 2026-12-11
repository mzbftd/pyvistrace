"""Hover help: where the names used in a function or module are defined."""
from conftest import write_project

from pyvistrace.analyzer import analyze_project
from pyvistrace.analyzer.symbols import symbols_for

FILES = {
    "pkg/__init__.py": "",
    "pkg/base.py": '''
        class Base:
            """Common base."""
            def helper(self):
                return 1
    ''',
    "pkg/app.py": '''
        import os.path
        import numpy as np
        from .base import Base

        LIMIT = 10


        class App(Base):
            def __init__(self, name):
                self.name = name
                self.count = 0

            def run(self, n: int = 3, *args, **kw):
                """Run it."""
                total = 0
                for i in range(n):
                    total += i
                self.count += self.helper()
                arr = np.zeros(n)
                p = os.path.join("a", "b")

                def inner(k):
                    return k + total + LIMIT

                return inner(arr.size), p, self.name


        def make():
            app = App("x")
            return app.run()


        def other():
            total = "a string here"
            return total
    ''',
}


def test_symbols_of_a_method(tmp_path):
    p = analyze_project(write_project(tmp_path, FILES))
    s = symbols_for(p, "pkg.app:App.run")["symbols"]
    assert s["n"] == {"kind": "param", "line": 13, "annotation": "int", "default": "3"}
    assert s["args"]["star"] == "*" and s["kw"]["star"] == "**"
    assert s["total"] == {"kind": "local", "lines": [15, 17]}
    assert s["i"]["kind"] == "local"
    assert s["range"]["kind"] == "builtin"
    # a method of a project base class, through self
    assert s["self.helper"]["kind"] == "method" and s["self.helper"]["target"] == "pkg.base:Base.helper"
    # an attribute set in another method
    assert s["self.name"]["kind"] == "attribute" and s["self.name"]["places"] == [["__init__", 10]]
    # external imports keep their full name
    assert s["np"] == {"kind": "import", "name": "numpy", "line": 2}
    assert s["np.zeros"]["name"] == "numpy.zeros"
    assert s["os.path.join"]["name"] == "os.path.join"
    # a nested function and a module variable
    assert s["inner"]["kind"] == "function" and s["inner"]["target"] == "pkg.app:App.run.<locals>.inner"
    assert s["LIMIT"] == {"kind": "global", "lines": [5], "file": "pkg/app.py"}


def test_names_inside_nested_functions_get_their_own_scope(tmp_path):
    p = analyze_project(write_project(tmp_path, FILES))
    out = symbols_for(p, "pkg.app:App.run")
    # `k` is a parameter of inner, `total` a variable of the enclosing run
    inner_line = 23
    assert out["by_line"][inner_line]["k"]["kind"] == "param"
    assert out["by_line"][inner_line]["total"] == {"kind": "closure", "lines": [15, 17], "scope": "App.run"}


def test_typed_locals_and_project_classes(tmp_path):
    p = analyze_project(write_project(tmp_path, FILES))
    s = symbols_for(p, "pkg.app:make")["symbols"]
    assert s["App"]["kind"] == "class" and s["App"]["target"] == "pkg.app:App"
    assert s["app"]["type"] == "App"
    assert s["app.run"]["target"] == "pkg.app:App.run"
    assert s["app.run"]["doc"] == "Run it."


def test_module_source_resolves_each_function_in_its_scope(tmp_path):
    p = analyze_project(write_project(tmp_path, FILES))
    out = symbols_for(p, "pkg.app")
    assert out["symbols"]["Base"]["target"] == "pkg.base:Base"
    assert out["symbols"]["Base"]["via_import"] == 3
    # `total` means different things in run and in other
    other_line = 35
    assert out["by_line"][other_line]["total"] == {"kind": "local", "lines": [34]}
    assert out["by_line"][15]["total"]["lines"] == [15, 17]


def test_node_api_returns_symbols(tmp_path):
    from fastapi.testclient import TestClient

    from pyvistrace.server import create_app

    root = write_project(tmp_path, FILES)
    c = TestClient(create_app(root, tmp_path / "trace.db"))
    d = c.get("/api/node", params={"id": "pkg.app:App.run"}).json()
    assert d["symbols"]["self.helper"]["target"] == "pkg.base:Base.helper"
    assert "by_line" in d

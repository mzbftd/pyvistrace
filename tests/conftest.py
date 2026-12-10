import textwrap
from pathlib import Path

import pytest


def write_project(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text).lstrip("\n"), encoding="utf-8")
    return root


SAMPLE = {
    "pkg/__init__.py": "",
    "pkg/geometry.py": '''
        """Geometry helpers."""
        import math


        class Shape:
            def area(self):
                raise NotImplementedError

            def describe(self):
                return f"{type(self).__name__} with area {self.area():.2f}"


        class Circle(Shape):
            def __init__(self, r):
                self.r = r

            def area(self):
                return math.pi * self.r ** 2


        def decorate(fn):
            return fn


        @decorate
        def total_area(shapes):
            total = 0
            for s in shapes:
                total += s.area()
            return total
    ''',
    "pkg/util.py": '''
        from .geometry import Circle, total_area


        def make(n):
            def inner(i):
                return Circle(i + 1)
            return [inner(i) for i in range(n)]


        def risky(x):
            if x < 0:
                raise ValueError("negative")
            return x * 2


        def gen(n):
            for i in range(n):
                yield i * i
    ''',
    "main.py": '''
        from pkg.util import make, risky, gen
        from pkg.geometry import total_area


        def main():
            shapes = make(3)
            area = total_area(shapes)
            try:
                risky(-1)
            except ValueError:
                pass
            squares = list(gen(3))
            return area, squares


        if __name__ == "__main__":
            main()
    ''',
}


@pytest.fixture
def sample_project(tmp_path) -> Path:
    return write_project(tmp_path / "proj", SAMPLE)

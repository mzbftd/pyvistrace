from pygraph.analyzer import analyze_project, build_cfg


def test_structure_nodes(sample_project):
    p = analyze_project(sample_project)
    ids = set(p.nodes)
    assert "pkg.geometry" in ids
    assert "pkg.geometry:Circle.area" in ids
    assert "pkg.util:make.<locals>.inner" in ids
    assert p.nodes["pkg.geometry"].module == "pkg.geometry"
    assert p.nodes["main"].module == "main"
    assert p.nodes["pkg.geometry:total_area"].decorators == ["decorate"]
    root = p.nodes[p.root_id]
    assert "dir:pkg" in root.children and "main" in root.children


def test_code_index_matches_decorated_function(sample_project):
    p = analyze_project(sample_project)
    f = sample_project / "pkg" / "geometry.py"
    node = p.nodes["pkg.geometry:total_area"]
    # runtime co_firstlineno of a decorated function is the decorator line
    assert p.lookup_code(str(f), node.lineno - 1) == node.id
    assert p.lookup_code(str(f), node.lineno) == node.id


def test_static_call_edges(sample_project):
    p = analyze_project(sample_project)
    edges = {(e["source"], e["target"]) for e in p.call_edges}
    assert ("main:main", "pkg.util:make") in edges
    assert ("main:main", "pkg.geometry:total_area") in edges
    # constructor call resolves to __init__ through the relative import
    assert ("pkg.util:make.<locals>.inner", "pkg.geometry:Circle.__init__") in edges
    # self.area() inside Shape.describe
    assert ("pkg.geometry:Shape.describe", "pkg.geometry:Shape.area") in edges


def test_cfg_branches_and_loops(sample_project):
    p = analyze_project(sample_project)
    src = p.sources["pkg.geometry"]
    node = p.nodes["pkg.geometry:total_area"]
    cfg = build_cfg(p.trees["pkg.geometry"], src, node.name, node.lineno)
    kinds = [n["kind"] for n in cfg["nodes"]]
    assert "loop" in kinds and "return" in kinds
    labels = {e["label"] for e in cfg["edges"]}
    assert {"next", "done", "loop", "return"} <= labels

    risky = p.nodes["pkg.util:risky"]
    cfg = build_cfg(p.trees["pkg.util"], p.sources["pkg.util"], risky.name, risky.lineno)
    labels = [e["label"] for e in cfg["edges"]]
    assert "True" in labels and "False" in labels and "raise" in labels


def test_cfg_module_level(sample_project):
    p = analyze_project(sample_project)
    cfg = build_cfg(p.trees["main"], p.sources["main"])
    assert any(n["kind"] == "branch" for n in cfg["nodes"])


def test_syntax_error_is_reported(tmp_path):
    (tmp_path / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    (tmp_path / "good.py").write_text("x = 1\n", encoding="utf-8")
    p = analyze_project(tmp_path)
    assert "bad" in p.errors
    assert "good" in p.nodes


def test_static_edges_through_local_types(tmp_path):
    from conftest import write_project

    proj = write_project(tmp_path / "t", {
        "shapes.py": """
            class Scene:
                def render(self):
                    return 1

            def make() -> Scene:
                return Scene()
        """,
        "main.py": """
            from shapes import Scene, make

            def direct():
                s = Scene()
                return s.render()

            def via_factory():
                s = make()
                return s.render()

            def via_annotation(scene: Scene):
                return scene.render()

            def via_ann_assign():
                s: "Scene" = load()
                return s.render()
        """,
    })
    p = analyze_project(proj)
    edges = {(e["source"], e["target"]) for e in p.call_edges}
    for fn in ("direct", "via_factory", "via_annotation", "via_ann_assign"):
        assert (f"main:{fn}", "shapes:Scene.render") in edges, fn

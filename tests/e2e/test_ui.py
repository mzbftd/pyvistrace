"""The web UI in a real browser: regressions that unit tests cannot see."""
from __future__ import annotations

# legend row of the highlighted call chain (-1: none)
ACTIVE_CHAIN = "() => [...document.querySelectorAll('.chain-row')].findIndex(r => r.classList.contains('on'))"
# ids of the edges drawn highlighted
GLOWING_EDGES = """() => [...document.querySelectorAll('.react-flow__edge')]
  .filter(e => (e.querySelector('.react-flow__edge-path')?.style.filter || '') !== '')
  .map(e => e.getAttribute('data-id'))"""


def open_view(page, base_url, focus: str):
    page.goto(f"{base_url}#focus={focus.replace(':', '%3A')}")
    page.wait_for_selector(".react-flow__node")
    # layout and fit-to-view are done when nodes and edges stop moving
    page.wait_for_function("""() => {
      const r = [...document.querySelectorAll('.react-flow__edge-path, .react-flow__node')]
        .map(e => { const b = e.getBoundingClientRect(); return [b.x, b.y, b.width, b.height].map(Math.round).join(); })
        .join('|');
      const same = r !== '' && r === window.__lastLayout;
      window.__lastLayout = r;
      return same;
    }""", polling=250)


def edge_point(page, edge_id: str, at: float = 0.5) -> tuple[float, float]:
    """Screen position of a point on an edge's hit area."""
    return tuple(page.evaluate(
        """([id, at]) => { const p = document.querySelector(`.react-flow__edge[data-id="${id}"] .react-flow__edge-interaction`);
          const pt = p.getPointAtLength(p.getTotalLength() * at), m = p.getScreenCTM();
          return [pt.x * m.a + m.e, pt.y * m.d + m.f]; }""", [edge_id, at]))


def test_source_and_statements_are_highlighted(page, base_url):
    open_view(page, base_url, "filters:convolve")
    page.wait_for_selector(".src-text .hl-kw")
    assert page.locator(".src-text .hl-kw", has_text="def").count() >= 1
    assert page.locator(".stmt-code .hl-kw", has_text="for").count() >= 1
    assert page.locator(".stmt-code .hl-builtin", has_text="range").count() >= 1


def test_hovered_edge_keeps_its_width(page, base_url):
    """Arrowheads scale with the stroke: a wider hovered edge made them jump."""
    open_view(page, base_url, "filters")
    path = page.locator(".react-flow__edge-path").first
    before = path.evaluate("e => getComputedStyle(e).strokeWidth")
    page.locator(".chain-row").first.hover()
    page.wait_for_timeout(300)
    assert path.evaluate("e => getComputedStyle(e).strokeWidth") == before
    assert page.evaluate(GLOWING_EDGES)


def test_hover_does_not_cycle_where_chains_overlap(page, base_url):
    """Where chains fan out of one node their hit areas overlap; small pointer
    movements there must not flip between chains."""
    open_view(page, base_url, "filters")
    points = page.evaluate("""() => {
      const out = [];
      for (const pa of document.querySelectorAll('.react-flow__edge-interaction')) {
        const L = pa.getTotalLength(), m = pa.getScreenCTM();
        for (let s = 0; s <= L; s += 4) {
          const pt = pa.getPointAtLength(s), x = pt.x * m.a + m.e, y = pt.y * m.d + m.f;
          const chains = new Set(document.elementsFromPoint(x, y)
            .filter(e => e.classList.contains('react-flow__edge-interaction'))
            .map(e => (e.parentElement.getAttribute('class').match(/chain-(\\d+)/) || [])[1]).filter(Boolean));
          if (chains.size >= 2) out.push([x, y]);
        }
      }
      return out;
    }""")
    assert points, "the example should have overlapping chains"
    page.evaluate("""() => { window.__chains = []; let last = null;
      const tick = () => { const a = (""" + ACTIVE_CHAIN + """)();
        if (a !== last) { window.__chains.push(a); last = a; } requestAnimationFrame(tick); };
      tick(); }""")
    for x, y in points[:: max(1, len(points) // 8)]:
        page.mouse.move(5, 500)
        page.wait_for_timeout(250)
        page.mouse.move(x, y)
        page.wait_for_timeout(100)
        page.evaluate("() => { window.__chains = []; }")
        for i in range(40):
            page.mouse.move(x + (i % 5) - 2, y + ((i * 3) % 7) - 3)
            page.wait_for_timeout(10)
        page.wait_for_timeout(100)
        switches = page.evaluate("() => window.__chains")
        assert len(switches) <= 1, f"chain flipped while the pointer jiggled at ({x:.0f}, {y:.0f}): {switches}"


def test_clicked_edge_stays_highlighted_while_selected(page, base_url):
    open_view(page, base_url, "filters")
    edge = page.evaluate("""() => [...document.querySelectorAll('.react-flow__edge')]
      .find(e => /chain-1/.test(e.getAttribute('class'))).getAttribute('data-id')""")
    x, y = edge_point(page, edge)
    page.mouse.move(x, y)
    # a click in the very frame the pointer arrives misses the SVG stroke in
    # Chromium; a person never clicks that fast
    page.wait_for_timeout(100)
    page.mouse.click(x, y)
    page.wait_for_selector(".inspector >> text=chain B")
    page.mouse.move(1000, 900)  # pointer away from every edge
    page.wait_for_timeout(500)
    assert page.evaluate(ACTIVE_CHAIN) == 1
    assert edge in page.evaluate(GLOWING_EDGES)
    # hovering another chain previews it, leaving returns to the selection
    page.locator(".chain-row").first.hover()
    page.wait_for_timeout(300)
    assert page.evaluate(ACTIVE_CHAIN) == 0
    page.mouse.move(1000, 900)
    page.wait_for_timeout(500)
    assert page.evaluate(ACTIVE_CHAIN) == 1
    # clicking the empty pane ends the selection and the highlight
    page.mouse.click(700, 200)
    page.wait_for_timeout(500)
    assert page.evaluate(ACTIVE_CHAIN) == -1
    assert page.evaluate(GLOWING_EDGES) == []


def _debugger_state(page):
    return page.evaluate("""() => ({
      title: document.querySelector('.fv-title b')?.textContent,
      active: [...document.querySelectorAll('.stmt.active .stmt-code')].map(e => e.textContent),
      returnedFrom: [...document.querySelectorAll('.stmt.returned-from .stmt-code')].map(e => e.textContent),
      lastEdges: document.querySelectorAll('.edge-last').length,
    })""")


def in_function(page, title: str):
    """Wait until the debugger shows a call of `title` and takes keys: the step
    bar is mounted and a statement is active. Keys pressed before that are lost."""
    page.wait_for_function("""(t) => document.querySelector('.fv-title b')?.textContent === t
      && document.querySelector('.step-kids') && document.querySelector('.stmt.active')""", arg=title)


def at_statement(page, text: str):
    page.wait_for_function("(t) => document.querySelector('.stmt.active .stmt-code')?.textContent.includes(t)",
                           arg=text)


def test_step_out_outlines_the_calling_statement(page, base_url):
    open_view(page, base_url, "main:Pipeline.run")
    page.locator(".call-row").first.click()
    in_function(page, "Pipeline.run")
    # step into the blur step: run's 2nd line calls self.step("blur", ...)
    page.keyboard.press("n")
    at_statement(page, "blur")
    page.wait_for_selector(".step-kids >> text=Pipeline.step")  # the line's calls are known
    page.keyboard.press("i")
    in_function(page, "Pipeline.step")
    page.keyboard.press("o")
    in_function(page, "Pipeline.run")
    page.wait_for_selector(".stmt.returned-from")
    # edges are drawn once the nodes are measured; a straight vertical edge has a
    # zero-width box, which Playwright calls hidden, so only wait for it to exist
    page.wait_for_selector(".edge-last", state="attached")
    s = _debugger_state(page)
    assert "sobel" in s["active"][0]  # the statement after the call
    assert "blur" in s["returnedFrom"][0]  # the call we came back from
    assert s["lastEdges"] == 1  # and the edge between them
    # a normal step forgets where we came from
    page.keyboard.press("n")
    at_statement(page, "threshold")
    page.wait_for_selector(".edge-last", state="attached")  # edges follow the nodes a frame later
    s = _debugger_state(page)
    assert s["returnedFrom"] == [] and s["lastEdges"] == 1


def test_step_back_past_the_start_lands_on_the_call_without_an_edge(page, base_url):
    open_view(page, base_url, "filters:blur")
    page.locator(".call-row").first.click()
    in_function(page, "blur")
    page.keyboard.press("p")
    in_function(page, "Pipeline.step")
    page.wait_for_selector(".stmt.returned-from")
    page.wait_for_selector(".react-flow__edge", state="attached")  # edges drawn: "no edge-last" means something
    page.wait_for_timeout(300)
    s = _debugger_state(page)
    assert s["active"] == s["returnedFrom"]  # back on the calling statement itself
    assert s["lastEdges"] == 0


def test_hover_help_on_names(page, base_url):
    """Hovering a name shows where it is defined, its value while stepping,
    and opens the definition."""
    open_view(page, base_url, "main:Pipeline.run")
    page.locator(".call-row").first.click()
    in_function(page, "Pipeline.run")
    page.keyboard.press("n")
    page.keyboard.press("n")
    at_statement(page, "sobel")

    def tip_for(selector):
        page.mouse.move(5, 500)
        page.wait_for_selector(".sym-tip", state="detached")
        page.locator(selector).first.hover()
        return page.wait_for_selector(".sym-tip").inner_text()

    t = tip_for('.source-pane [data-sym="self.step"]')
    assert "def Pipeline.step" in t and "main.py:17" in t
    t = tip_for('.source-pane [data-sym="smooth"]')
    assert "assigned in line 24" in t and "value after step 3" in t and "float64[96, 96]" in t
    t = tip_for('.source-pane [data-sym="self.sigma"]')
    assert "set in __init__" in t
    # in a box of the control-flow graph, then go to the definition
    t = tip_for('.stmt-code [data-sym="blur"]')
    assert "filters.py:24" in t
    page.locator(".sym-tip a", has_text="open").click()
    page.wait_for_function("() => document.querySelector('.fv-title b')?.textContent === 'blur'")

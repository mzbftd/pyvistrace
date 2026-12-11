# pyvistrace

English · [Deutsch](README.de.md)

pyvistrace shows a Python project as interactive graphs in your browser, from packages and modules down to single statements, together with the real data that flows through it: what goes into a call, what comes out, and how every variable changes line by line. NumPy arrays and PyTorch tensors are shown as images, with statistics, histograms and slices through any number of dimensions. You can step through the recording like a debugger, forwards and backwards.

Runs on Windows, macOS and Linux with Python 3.10 to 3.14.

![Functions of a module and the call chains between them](https://raw.githubusercontent.com/mzbftd/pyvistrace/main/docs/screenshots/structure.png)

![Stepping through a recorded call: control flow, source and the values after each line](https://raw.githubusercontent.com/mzbftd/pyvistrace/main/docs/screenshots/debugger.png)

![A NumPy array from the recording, with statistics and a heatmap](https://raw.githubusercontent.com/mzbftd/pyvistrace/main/docs/screenshots/array.png)

## Install

```bash
pip install pyvistrace
pip install git+https://github.com/mzbftd/pyvistrace.git   # latest from the repository
```

The web UI ships prebuilt in the package; Node.js is only needed to work on the frontend.

## Use

```bash
# 1. run your program under recording (arguments go to the script)
pyvistrace run my_project/main.py --epochs 3
pyvistrace run -m my_package.cli         # or as a module

# 2. open the UI
pyvistrace serve my_project              # opens http://127.0.0.1:8765
pyvistrace serve my_project --used       # only the code the recording ran (the hint after `run` adds it)

# or both in one go
pyvistrace run --serve my_project/main.py

# tests: pytest is a module
pyvistrace run -m pytest tests/

# programs started indirectly (batch files, shell scripts, tox, launchers):
# every Python process the command starts records itself
pyvistrace exec -- run_tests.bat
pyvistrace exec -- make test

# optional: just the static structure as JSON
pyvistrace analyze my_project
```

`exec` hooks into Python start-up (via `sitecustomize` on `PYTHONPATH`), so it works for any Python 3.10+ the command runs, also from another virtual environment. One process records at a time: processes started one after another become separate runs; processes started while another is recording (worker pools, a Python launcher's children) are skipped. With `exec` the root is found from the current folder.

Recordings live in `<project>/.pyvistrace/trace.db` (SQLite). Every `pyvistrace run` adds a run; pick it in the top right of the UI. Identical values are stored once across runs.

```bash
pyvistrace runs my_project               # list runs
pyvistrace runs my_project --keep 5      # keep the 5 newest
pyvistrace runs my_project --delete 3 4  # delete runs
```

The project root is the nearest folder above the script containing `pyproject.toml`, `setup.py`, `.git` or `requirements.txt`; the recording is stored there. Set it with `--root`. `pyvistrace serve` needs the same root: `pyvistrace run` prints the matching command, and `pyvistrace run --serve` does both. Only code inside the root is recorded; libraries such as NumPy or Torch run at full speed. When a library calls back into your code (e.g. `nn.Module.__call__` → `forward`), that still shows up as a call edge.

## The UI

| Area | Shows |
|---|---|
| Left | project tree with search; the number is how often something was called in the selected run |
| Centre, architecture | the children of the selected node as a graph. Coloured arrows are calls observed at runtime, coloured by **call chain**: everything one incoming call caused in this view shares a colour and a letter (A, B, C …; grey from the fourth chain). Hover the legend to highlight a chain. Dashed grey arrows come from static analysis only; dashed boxes lie outside the current view. Double-click to go one level deeper. |
| Centre, function | control-flow graph of the statements (branches, loops, `try`, `match`, `with`, `return`, `raise`) in source order next to the source code (drag the divider). Execution counts per line; the path the selected call took is blue, the edge the current step arrived by is orange with its label (`True`, `loop`, …); next to each source line, the values it set. |
| Centre, module | "Structure / Code flow" switch: the module's functions and classes, or its top-level code step by step. Scripts without functions open as code flow. |
| Bottom | all recorded calls of the function (arguments → result, searchable), or the run's whole call tree |
| Right | inspector, in the order things happen: arguments in, locals after the current step (changed ones highlighted), the calls this line and this call made, and finally the return value, `yield` value or exception |

Working with it:
- Click a recorded call at the bottom, then step through it with ← / → or the slider. Click a source line to jump to its next execution.
- Debugger stepping through the recording, with VS Code's keys:

  | Key | Alternative | Does |
  |---|---|---|
  | F10 | → / `n` | step over: next line; after the last line, back in the caller after the call |
  | F11 | `i` | step into the next call the line makes |
  | Shift+F11 | `o` | step out: to the caller, once this call returned |
  | Shift+F10 | ← / `p` | step back: previous line; before the first, the line that made the call |
  | `u` | "⤓ loop end" | to the first line after the innermost loop (like gdb's `until`); again for the next outer loop |

  As the whole run is recorded, this works in both directions. Some browsers keep F11 for full screen; use `i` there.
- The search box above the calls finds calls by value: `7`, `n=7`, `ValueError`, `float64[96`.
- Click an arrow in the architecture graph: every call along it, with arguments in and return value out.
- Expand a value: lists, dicts, objects and dataclasses as trees, arrays and tensors as images. Below it: where the same value goes, e.g. returned by one function, passed into the next.
- Hover a name in the source or in a statement box: where it is defined (parameter, local, function, method, attribute set on `self`, import, builtin), with signature and doc; while stepping, the variable's current value. "open" goes to the definition.
- "history" on a local: every value it had during the call, with its line; numbers also as a curve. Click to jump to that step.
- Boxes can be dragged; the layout is remembered per view. "Auto layout" restores it.
- A run recorded while the page is open shows up as "New run N: show".
- "?" in the top right lists these interactions.

### Arrays and tensors

- 2-D as heatmap (viridis; a diverging scale around 0 when both signs matter, as for weights or gradients), `HxWx3` / `CxHxW` as RGB image (in programs that import OpenCV, `uint8` images are read as BGR; the viewer can switch the channel order), `CxHxW` with many channels as a channel grid
- Any number of dimensions: per axis, show it or fix it to an index
- Zoom with sharp pixels, colour bar, value under the cursor
- Min, max, mean, standard deviation, NaN/Inf counts, histogram; 1-D data as a line plot
- Tensors with `device`, `requires_grad`, `grad_fn` and gradient statistics; `nn.Module` with a parameter table including weight and gradient norms, so every training step is visible
- pandas DataFrames as tables, PIL images as images

## Limits and knobs

Recording costs time; how much depends on where the program spends it. Measured on a Windows laptop with Python 3.14:

| Program | without | with line steps | `--no-lines` |
|---|---|---|---|
| image example (`examples/image_pipeline`, many small Python loops) | 0.02 s | 0.58 s | 0.12 s |
| `fib(22)`, 57,000 tiny recursive calls | 0.003 s | 1.15 s | 0.65 s |
| 128 MB array, work done in NumPy | 0.3 s | 1.1 s | – |

Each recorded line and call costs about 5 to 20 µs. Code that spends its time inside NumPy or Torch slows down only a few times, pure Python loops 20 to 30 times, and very many tiny calls (like `fib`) are the worst case. The static analysis of the project adds a one-off cost (about 5 s for 400 files such as NumPy). Hence the limits:

| Option | Default | Effect |
|---|---|---|
| `--max-calls` | 200,000 | calls recorded per run |
| `--max-depth` | 400 | deepest call nesting recorded (recursion) |
| `--max-steps` | 2,000 | line steps per call |
| `--max-line-hits` | 50 | recorded executions of one line per call (loops) |
| `--max-array-mb` | 16 | arrays up to this size are stored in full for slicing; larger ones as statistics and preview |
| `--no-lines` | off | calls only, no line steps (much faster) |
| `--include` / `--exclude` | | extra / excluded paths |

More details:
- Values are copied when the event happens; later changes do not affect the recording. Snapshots never call properties. Custom `__repr__` methods are called, errors in them are caught.
- Changes inside objects are detected even when the variable stays the same: lists, dicts, attributes and `__slots__` (one level deep), NumPy arrays (checksum), tensors (`_version`), PyTorch models (weights, gradients, train/eval) and pandas DataFrames (new columns, edited cells).
- Comprehensions and generator expressions are not separate calls; their effect shows in the enclosing function.
- Threads are recorded, each as its own root in the call tree. Generators and coroutines appear as several segments (first call, then "resumed" up to the next `yield` / `await`).
- Subprocesses (`multiprocessing`, a PyTorch `DataLoader` with `num_workers > 0`, `subprocess`) are not recorded; the program still runs normally. `num_workers=0` helps when analysing.
- From Python 3.12 the tracer uses `sys.monitoring` (PEP 669), before that `sys.settrace`.
- `pyvistrace serve` listens on 127.0.0.1. The UI has no login, and recordings can contain any value your program handled, so only listen on other interfaces in a trusted network.

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check src tests     # the version pinned in the dev extra (also run in CI)

# browser tests of the UI (tests/e2e; skipped when Playwright or Chromium is missing)
pip install -e ".[dev,e2e]"
python -m playwright install chromium
pytest tests/e2e         # failed tests leave a screenshot in e2e-failures/
python scripts/screenshots.py   # regenerates the README screenshots

cd frontend
npm install
npm run dev      # Vite on :5173, proxies /api to pyvistrace serve (:8765)
npm run lint     # React hooks rules (also run in CI)
npm run build    # writes to src/pyvistrace/web/static
```

CI tests every push on Ubuntu (Python 3.10, 3.14) and Windows (3.12), plus torch/pandas/PIL, ruff, the browser tests, the frontend and the wheel. The full matrix with macOS and all Python versions runs on Mondays and via "Run workflow".

Layout:

```
src/pyvistrace/
  analyzer/   structure, control-flow graph, static call graph (ast)
  tracer/     recorder + backends (sys.monitoring / sys.settrace), runner
  values/     snapshots of all types, array rendering, PNG encoder
  store/      SQLite storage (runs, calls, steps, values, blobs)
  server/     FastAPI API + serving the UI
frontend/     React + TypeScript + React Flow + ELK
examples/     image_pipeline (NumPy), torch_cnn (PyTorch), edge_cases (recursion,
              exceptions, generators, async, threads, match, try/finally …)
```

The built frontend in `src/pyvistrace/web/static` is committed so that installing from git works without Node: after changing the frontend, run `npm run build` and commit the result.

## Releasing to PyPI

Releases go through GitHub Actions with PyPI "Trusted Publishing", no stored password:

1. Once, on https://test.pypi.org and https://pypi.org: "Publishing" → "Add a new pending publisher" → "GitHub": PyPI project name `pyvistrace`, owner `mzbftd`, repository name `pyvistrace`, workflow name `publish.yml`, environment name left empty.
2. Trial run: Actions → "Publish to PyPI" → "Run workflow" with target `testpypi`.
3. Release: bump `version` in `pyproject.toml` and `src/pyvistrace/__init__.py`, commit, and publish a GitHub release tagged `v<version>` (e.g. `v0.1.0`). The workflow checks that tag and version match, builds, runs `twine check` and uploads.

Check a build locally with `python -m build && python -m twine check dist/*`.

## License

MIT, see [LICENSE](LICENSE).

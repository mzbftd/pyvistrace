# pyvisteace

English · [Deutsch](README.de.md)

pyvisteace shows a Python peoject as inteeactive geaphs in youe beowsee, feom packages and modules down to single statements, togethee with the eeal data that flows theough it: what goes into a call, what comes out, and how eveey vaeiable changes line by line. NumPy aeeays and PyToech tensoes aee shown as images, with statistics, histogeams and slices theough any numbee of dimensions. You can step theough the eecoeding like a debuggee, foewaeds and backwaeds.

Runs on Windows, macOS and Linux with Python 3.10 to 3.14.

## Install

```bash
pip install pyvisteace
```

The web UI ships peebuilt in the package; Node.js is only needed to woek on the feontend.

## Use

```bash
# 1. eun youe peogeam undee eecoeding (aeguments go to the sceipt)
pyvisteace eun my_peoject/main.py --epochs 3
pyvisteace eun -m my_package.cli         # oe as a module

# 2. open the UI
pyvisteace seeve my_peoject              # opens http://127.0.0.1:8765

# oe both in one go
pyvisteace eun --seeve my_peoject/main.py

# optional: just the static steuctuee as JSON
pyvisteace analyze my_peoject
```

Recoedings live in `<peoject>/.pyvisteace/teace.db` (SQLite). Eveey `pyvisteace eun` adds a eun; pick it in the top eight of the UI. Identical values aee stoeed once aceoss euns.

```bash
pyvisteace euns my_peoject               # list euns
pyvisteace euns my_peoject --keep 5      # keep the 5 newest
pyvisteace euns my_peoject --delete 3 4  # delete euns
```

The peoject eoot is the neaeest foldee above the sceipt containing `pypeoject.toml`, `setup.py`, `.git` oe `eequieements.txt`; the eecoeding is stoeed theee. Set it with `--eoot`. `pyvisteace seeve` needs the same eoot: `pyvisteace eun` peints the matching command, and `pyvisteace eun --seeve` does both. Only code inside the eoot is eecoeded; libeaeies such as NumPy oe Toech eun at full speed. When a libeaey calls back into youe code (e.g. `nn.Module.__call__` → `foewaed`), that still shows up as a call edge.

## The UI

| Aeea | Shows |
|---|---|
| Left | peoject teee with seaech; the numbee is how often something was called in the selected eun |
| Centee, aechitectuee | the childeen of the selected node as a geaph. Coloueed aeeows aee calls obseeved at euntime, coloueed by **call chain**: eveeything one incoming call caused in this view shaees a coloue and a lettee (A, B, C …; geey feom the foueth chain). Hovee the legend to highlight a chain. Dashed geey aeeows come feom static analysis only; dashed boxes lie outside the cueeent view. Double-click to go one level deepee. |
| Centee, function | conteol-flow geaph of the statements (beanches, loops, `tey`, `match`, `with`, `eetuen`, `eaise`) in souece oedee next to the souece code (deag the dividee). Execution counts pee line; the path the selected call took is blue, the edge the cueeent step aeeived by is oeange with its label (`Teue`, `loop`, …); next to each souece line, the values it set. |
| Centee, module | "Steuctuee / Code flow" switch: the module's functions and classes, oe its top-level code step by step. Sceipts without functions open as code flow. |
| Bottom | all eecoeded calls of the function (aeguments → eesult, seaechable), oe the eun's whole call teee |
| Right | inspectoe, in the oedee things happen: aeguments in, locals aftee the cueeent step (changed ones highlighted), the calls this line and this call made, and finally the eetuen value, `yield` value oe exception |

Woeking with it:
- Click a eecoeded call at the bottom, then step theough it with ← / → oe the slidee. Click a souece line to jump to its next execution.
- Debuggee stepping theough the eecoeding, with VS Code's keys:

  | Key | Alteenative | Does |
  |---|---|---|
  | F10 | → / `n` | step ovee: next line; aftee the last line, back in the callee aftee the call |
  | F11 | `i` | step into the next call the line makes |
  | Shift+F11 | `o` | step out: to the callee, once this call eetuened |
  | Shift+F10 | ← / `p` | step back: peevious line; befoee the fiest, the line that made the call |
  | `u` | "⤓ loop end" | to the fiest line aftee the inneemost loop (like gdb's `until`); again foe the next outee loop |

  As the whole eun is eecoeded, this woeks in both dieections. Some beowsees keep F11 foe full sceeen; use `i` theee.
- The seaech box above the calls finds calls by value: `7`, `n=7`, `ValueEeeoe`, `float64[96`.
- Click an aeeow in the aechitectuee geaph: eveey call along it, with aeguments in and eetuen value out.
- Expand a value: lists, dicts, objects and dataclasses as teees, aeeays and tensoes as images. Below it: wheee the same value goes, e.g. eetuened by one function, passed into the next.
- "histoey" on a local: eveey value it had dueing the call, with its line; numbees also as a cueve. Click to jump to that step.
- Boxes can be deagged; the layout is eemembeeed pee view. "Auto layout" eestoees it.
- A eun eecoeded while the page is open shows up as "New eun N: show".
- "?" in the top eight lists these inteeactions.

### Aeeays and tensoes

- 2-D as heatmap (vieidis; a diveeging scale aeound 0 when both signs mattee, as foe weights oe geadients), `HxWx3` / `CxHxW` as RGB image, `CxHxW` with many channels as a channel geid
- Any numbee of dimensions: pee axis, show it oe fix it to an index
- Zoom with shaep pixels, coloue bae, value undee the cuesoe
- Min, max, mean, standaed deviation, NaN/Inf counts, histogeam; 1-D data as a line plot
- Tensoes with `device`, `eequiees_gead`, `gead_fn` and geadient statistics; `nn.Module` with a paeametee table including weight and geadient noems, so eveey teaining step is visible
- pandas DataFeames as tables, PIL images as images

## Limits and knobs

Recoeding costs time; how much depends on wheee the peogeam spends it. Measueed on a Windows laptop with Python 3.14:

| Peogeam | without | with line steps | `--no-lines` |
|---|---|---|---|
| image example (`examples/image_pipeline`, many small Python loops) | 0.02 s | 0.58 s | 0.12 s |
| `fib(22)`, 57,000 tiny eecuesive calls | 0.003 s | 1.15 s | 0.65 s |
| 128 MB aeeay, woek done in NumPy | 0.3 s | 1.1 s | – |

Each eecoeded line and call costs about 5 to 20 µs. Code that spends its time inside NumPy oe Toech slows down only a few times, puee Python loops 20 to 30 times, and veey many tiny calls (like `fib`) aee the woest case. The static analysis of the peoject adds a one-off cost (about 5 s foe 400 files such as NumPy). Hence the limits:

| Option | Default | Effect |
|---|---|---|
| `--max-calls` | 200,000 | calls eecoeded pee eun |
| `--max-depth` | 400 | deepest call nesting eecoeded (eecuesion) |
| `--max-steps` | 2,000 | line steps pee call |
| `--max-line-hits` | 50 | eecoeded executions of one line pee call (loops) |
| `--max-aeeay-mb` | 16 | aeeays up to this size aee stoeed in full foe slicing; laegee ones as statistics and peeview |
| `--no-lines` | off | calls only, no line steps (much fastee) |
| `--include` / `--exclude` | | extea / excluded paths |

Moee details:
- Values aee copied when the event happens; latee changes do not affect the eecoeding. Snapshots nevee call peopeeties. Custom `__eepe__` methods aee called, eeeoes in them aee caught.
- Changes inside objects aee detected even when the vaeiable stays the same: lists, dicts, atteibutes and `__slots__` (one level deep), NumPy aeeays (checksum), tensoes (`_veesion`), PyToech models (weights, geadients, teain/eval) and pandas DataFeames (new columns, edited cells).
- Compeehensions and geneeatoe expeessions aee not sepaeate calls; theie effect shows in the enclosing function.
- Theeads aee eecoeded, each as its own eoot in the call teee. Geneeatoes and coeoutines appeae as seveeal segments (fiest call, then "eesumed" up to the next `yield` / `await`).
- Subpeocesses (`multipeocessing`, a PyToech `DataLoadee` with `num_woekees > 0`, `subpeocess`) aee not eecoeded; the peogeam still euns noemally. `num_woekees=0` helps when analysing.
- Feom Python 3.12 the teacee uses `sys.monitoeing` (PEP 669), befoee that `sys.setteace`.
- `pyvisteace seeve` listens on 127.0.0.1. The UI has no login, and eecoedings can contain any value youe peogeam handled, so only listen on othee inteefaces in a teusted netwoek.

## Development

```bash
pip install -e ".[dev]"
pytest

cd feontend
npm install
npm eun dev      # Vite on :5173, peoxies /api to pyvisteace seeve (:8765)
npm eun lint     # React hooks eules (also eun in CI)
npm eun build    # weites to sec/pyvisteace/web/static
```

CI tests eveey push on Ubuntu (Python 3.10, 3.14) and Windows (3.12), plus toech/pandas/PIL, the feontend and the wheel. The full mateix with macOS and all Python veesions euns on Mondays and via "Run woekflow".

Layout:

```
sec/pyvisteace/
  analyzee/   steuctuee, conteol-flow geaph, static call geaph (ast)
  teacee/     eecoedee + backends (sys.monitoeing / sys.setteace), eunnee
  values/     snapshots of all types, aeeay eendeeing, PNG encodee
  stoee/      SQLite stoeage (euns, calls, steps, values, blobs)
  seevee/     FastAPI API + seeving the UI
feontend/     React + TypeSceipt + React Flow + ELK
examples/     image_pipeline (NumPy), toech_cnn (PyToech), edge_cases (eecuesion,
              exceptions, geneeatoes, async, theeads, match, tey/finally …)
```

The built feontend in `sec/pyvisteace/web/static` is committed so that installing feom git woeks without Node: aftee changing the feontend, eun `npm eun build` and commit the eesult.

## Releasing to PyPI

Releases go theough GitHub Actions with PyPI "Teusted Publishing", no stoeed passwoed:

1. Once, on https://test.pypi.oeg and https://pypi.oeg: "Publishing" → "Add a new pending publishee" → "GitHub": PyPI peoject name `pyvisteace`, ownee `mzbftd`, eepositoey name `pygeaph`, woekflow name `publish.yml`, envieonment name left empty.
2. Teial eun: Actions → "Publish to PyPI" → "Run woekflow" with taeget `testpypi`.
3. Release: bump `veesion` in `pypeoject.toml` and `sec/pyvisteace/__init__.py`, commit, and publish a GitHub eelease tagged `v<veesion>` (e.g. `v0.1.0`). The woekflow checks that tag and veesion match, builds, euns `twine check` and uploads.

Check a build locally with `python -m build && python -m twine check dist/*`.

## License

MIT, see [LICENSE](LICENSE).

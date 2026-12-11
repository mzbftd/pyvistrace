# pyvistrace

[English](README.md) · Deutsch

Stellt Python-Projekte grafisch in einer Weboberfläche dar, von Paketen und Modulen bis hinunter zu einzelnen Anweisungen. Dazu zeigt es die echten Daten, die zwischen Funktionen fließen: was in einen Aufruf hineingeht, was herauskommt und wie sich jede Variable Zeile für Zeile ändert. NumPy-Arrays und PyTorch-Tensoren erscheinen als Bilder, mit Statistik, Histogramm und frei wählbaren Schnitten durch beliebig viele Dimensionen.

Läuft auf Windows, macOS und Linux mit Python 3.10 bis 3.14.

![Funktionen eines Moduls und die Aufrufketten zwischen ihnen](https://raw.githubusercontent.com/mzbftd/pyvistrace/main/docs/screenshots/structure.png)

![Schrittweise durch einen aufgezeichneten Aufruf: Kontrollfluss, Quelltext und die Werte nach jeder Zeile](https://raw.githubusercontent.com/mzbftd/pyvistrace/main/docs/screenshots/debugger.png)

![Ein NumPy-Array aus der Aufzeichnung, mit Statistik und Heatmap](https://raw.githubusercontent.com/mzbftd/pyvistrace/main/docs/screenshots/array.png)

## Installation

```bash
pip install pyvistrace
pip install git+https://github.com/mzbftd/pyvistrace.git   # aktueller Stand aus dem Repo
```

Für die Entwicklung im geklonten Repo:

```bash
pip install -e ".[dev]"
```

Die Weboberfläche liegt fertig gebaut im Paket. Node.js braucht man nur, um das Frontend zu ändern.

## Benutzung

```bash
# 1. Programm unter Aufzeichnung ausführen (Argumente gehen an das Skript)
pyvistrace run mein_projekt/main.py --epochs 3
pyvistrace run -m mein_paket.cli         # oder als Modul

# 2. Oberfläche öffnen
pyvistrace serve mein_projekt            # öffnet http://127.0.0.1:8765
pyvistrace serve mein_projekt --used      # nur der Code, den die Aufzeichnung ausgeführt hat (der Hinweis nach `run` setzt das)

# oder beides in einem Schritt
pyvistrace run --serve mein_projekt/main.py

# Tests: pytest ist ein Modul
pyvistrace run -m pytest tests/

# indirekt gestartete Programme (Batch-Dateien, Shell-Skripte, tox, Starter):
# jeder Python-Prozess, den der Befehl startet, zeichnet sich selbst auf
pyvistrace exec -- run_tests.bat
pyvistrace exec -- make test

# optional: nur die statische Struktur als JSON
pyvistrace analyze mein_projekt
```

`exec` klinkt sich beim Start von Python ein (über `sitecustomize` im `PYTHONPATH`) und funktioniert so mit jedem Python ab 3.10, das der Befehl startet, auch aus einer anderen virtuellen Umgebung. Es zeichnet immer ein Prozess auf: nacheinander gestartete Prozesse werden eigene Läufe, Prozesse, die starten, während ein anderer aufzeichnet (Worker-Pools, Kindprozesse eines Python-Starters), werden übersprungen. Die Wurzel wird bei `exec` ab dem aktuellen Ordner gesucht.

Die Aufzeichnung liegt in `<projekt>/.pyvistrace/trace.db` (SQLite). Jeder `pyvistrace run` legt einen neuen Lauf an; in der Oberfläche wählt man ihn oben rechts aus. Gleiche Werte werden über Läufe hinweg nur einmal gespeichert.

```bash
pyvistrace runs mein_projekt              # Läufe auflisten
pyvistrace runs mein_projekt --keep 5     # nur die 5 neuesten behalten
pyvistrace runs mein_projekt --delete 3 4 # einzelne Läufe löschen
```

Die Wurzel des Projekts ist der nächste übergeordnete Ordner mit `pyproject.toml`, `setup.py`, `.git` oder `requirements.txt`; dort liegt auch `.pyvistrace/trace.db`. Mit `--root` lässt sie sich direkt angeben. `pyvistrace serve` muss dieselbe Wurzel bekommen: `pyvistrace run` nennt am Ende den passenden Befehl, und `pyvistrace run --serve` erledigt beides in einem Schritt. Aufgezeichnet wird nur Code innerhalb der Wurzel; Bibliotheken wie NumPy oder Torch laufen ungebremst. Ruft eine Bibliothek Projektcode zurück, zum Beispiel `nn.Module.__call__` → `forward`, erscheint das trotzdem als Aufrufkante.

## Die Oberfläche

| Bereich | Inhalt |
|---|---|
| Links | Projektbaum mit Suche; die Zahl ist die Anzahl der Aufrufe im gewählten Lauf |
| Mitte, Architektur | Kinder des gewählten Knotens als Graph. Farbige Kanten sind zur Laufzeit beobachtete Aufrufe, gefärbt nach **Aufrufkette**: Alles, was ein von außen kommender Aufruf in dieser Ansicht auslöst, hat dieselbe Farbe und denselben Buchstaben (A, B, C …; ab der vierten Kette grau). Die Legende oben links hebt eine Kette beim Überfahren hervor. Graue gestrichelte Kanten stammen nur aus der statischen Analyse. Gestrichelte Kästen liegen außerhalb des aktuellen Ausschnitts. Doppelklick geht eine Ebene tiefer. |
| Mitte, Funktion | Kontrollflussgraph der Anweisungen (Verzweigungen, Schleifen, `try`, `match`, `with`, `return`, `raise`) in Code-Reihenfolge neben dem Quelltext (Trenner dazwischen ist verschiebbar). Ausführungszähler je Zeile; der Weg des gewählten Aufrufs ist blau, die Kante, über die der aktuelle Schritt erreicht wurde, orange (mit ihrer Beschriftung, z.B. `True` oder `loop`); im Quelltext stehen neben jeder Zeile die Werte, die sie gesetzt hat. |
| Mitte, Modul | Umschalter "Structure / Code flow": die Funktionen und Klassen des Moduls, oder sein Code auf oberster Ebene Schritt für Schritt. Skripte ohne Funktionen öffnen direkt im Code-Ablauf. |
| Unten | Alle aufgezeichneten Aufrufe der Funktion mit Argumenten → Rückgabewert, oder der komplette Aufrufbaum des Laufs |
| Rechts | Inspektor in Ablaufreihenfolge: Argumente (rein), lokale Variablen nach dem aktuellen Schritt (geänderte sind markiert), die Aufrufe dieser Zeile und alle Kind-Aufrufe, zuletzt Rückgabewert, `yield`-Wert oder Exception (raus) |

Bedienung:
- Einen Aufruf unten anklicken, dann mit ← / → (oder dem Schieberegler) Anweisung für Anweisung durchgehen. Ein Klick auf eine Quelltextzeile springt zu ihrer nächsten Ausführung.
- Debugger-Schritte durch die Aufzeichnung, mit den Tasten aus VS Code:

  | Taste | Alternativ | Wirkung |
  |---|---|---|
  | F10 | → / `n` | Step over: nächste Zeile; nach der letzten Zeile zurück in die aufrufende Funktion, hinter den Aufruf |
  | F11 | `i` | Step into: in den nächsten Aufruf, den die Zeile macht (nach "out" der übernächste) |
  | Shift+F11 | `o` | Step out: zurück in die aufrufende Funktion, nach Rückkehr dieses Aufrufs |
  | Shift+F10 | ← / `p` | Step back: eine Zeile zurück; vor der ersten Zeile zur aufrufenden Zeile |
  | `u` | "⤓ loop end" | ans Ende der innersten Schleife: erste Zeile danach (wie `until` in gdb); bei verschachtelten Schleifen jeweils eine Ebene weiter |

  Da die Aufzeichnung komplett vorliegt, geht das in beide Richtungen. F11 nutzen manche Browser für den Vollbildmodus, dann `i` verwenden.
- Das Suchfeld über der Aufrufliste findet Aufrufe nach Wert: `7`, `n=7`, `ValueError`, `float64[96`.
- Eine Kante im Architekturgraphen anklicken: Für jeden Aufruf entlang dieser Kante werden Argumente und Rückgabewert angezeigt.
- Werte aufklappen: Listen, Dicts, Objekte und Dataclasses als Baum; Arrays und Tensoren als Bild. Darunter steht, wo derselbe Wert sonst noch vorkommt: welcher Aufruf ihn zurückgegeben hat und an welche er weitergereicht wurde.
- Mit der Maus über einen Namen im Quelltext oder in einer Box: wo er definiert ist (Parameter, lokale Variable, Funktion, Methode, an `self` gesetztes Attribut, Import, Builtin), mit Signatur und Doku; beim Steppen auch der aktuelle Wert der Variablen. "open" springt zur Definition.
- "history" an einer lokalen Variablen: alle Werte, die sie während des Aufrufs hatte, mit Zeile; Zahlen auch als Kurve. Ein Klick springt zu dem Schritt.
- Kästen lassen sich verschieben; die Anordnung merkt sich der Browser pro Ansicht. "Auto layout" stellt die automatische Anordnung wieder her.
- Wird bei offener Seite ein neuer Lauf aufgezeichnet, erscheint oben "New run N: show".
- "?" oben rechts zeigt eine Kurzübersicht der Bedienung.

### Arrays und Tensoren

- 2-D als Heatmap (viridis; liegen nennenswerte Werte auf beiden Seiten von 0, wie bei Gewichten oder Gradienten, automatisch eine divergierende Skala um 0), `HxWx3`/`CxHxW` als RGB-Bild (in Programmen, die OpenCV importieren, werden `uint8`-Bilder als BGR gelesen; der Viewer kann die Kanalreihenfolge umschalten), `CxHxW` mit vielen Kanälen als Kanalraster
- Beliebige Dimensionen: pro Achse festlegen, ob sie angezeigt oder auf einen Index fixiert wird
- Zoom mit scharfen Pixeln, Farbleiste, Wert unter dem Mauszeiger
- Min, Max, Mittelwert, Standardabweichung, Anzahl NaN/Inf, Histogramm; 1-D-Daten als Linienplot
- Tensoren zusätzlich mit `device`, `requires_grad`, `grad_fn` und Gradientenstatistik; `nn.Module` mit Parametertabelle inklusive Norm der Gewichte und Gradienten (so sieht man jeden Trainingsschritt)
- Pandas-DataFrames als Tabelle, PIL-Bilder als Bild

## Grenzen und Stellschrauben

Aufzeichnen kostet Zeit, wie viel hängt davon ab, wo das Programm seine Zeit verbringt. Gemessen auf einem Windows-Laptop mit Python 3.14:

| Programm | ohne pyvistrace | mit Zeilenschritten | `--no-lines` |
|---|---|---|---|
| Bildbeispiel (`examples/image_pipeline`, viele kleine Python-Schleifen) | 0,02 s | 0,58 s | 0,12 s |
| `fib(22)`, 57 000 winzige rekursive Aufrufe | 0,003 s | 1,15 s | 0,65 s |
| 128-MB-Array, Rechenarbeit in NumPy | 0,3 s | 1,1 s | – |

Jede aufgezeichnete Python-Zeile und jeder Aufruf kostet etwa 5 bis 20 µs. Code, der seine Zeit in NumPy- oder Torch-Funktionen verbringt, wird deshalb nur wenige Male langsamer, reine Python-Schleifen 20- bis 30-mal, und sehr viele winzige Funktionsaufrufe (wie `fib`) sind der ungünstigste Fall. Dazu kommt einmalig die statische Analyse des Projekts (bei 400 Dateien wie NumPy etwa 5 s). Deshalb gibt es Grenzen:

| Option | Standard | Wirkung |
|---|---|---|
| `--max-calls` | 200 000 | maximale Zahl aufgezeichneter Aufrufe pro Lauf |
| `--max-depth` | 400 | tiefste aufgezeichnete Verschachtelung (Rekursion) |
| `--max-steps` | 2 000 | Zeilenschritte pro Aufruf |
| `--max-line-hits` | 50 | Ausführungen derselben Zeile pro Aufruf (Schleifen) |
| `--max-array-mb` | 16 | Arrays bis zu dieser Größe werden komplett für Schnitte gespeichert; größere nur als Statistik und Vorschau |
| `--no-lines` | aus | nur Aufrufe, keine Zeilenschritte (deutlich schneller) |
| `--include` / `--exclude` | | zusätzliche bzw. ausgenommene Pfade |

Weitere Punkte:
- Werte werden zum Zeitpunkt des Ereignisses kopiert, spätere Änderungen beeinflussen die Aufzeichnung nicht. Schnappschüsse rufen keine Properties auf. `__repr__` eigener Klassen wird aufgerufen, Fehler darin werden abgefangen.
- Änderungen an Objekten werden auch erkannt, wenn die Variable dieselbe bleibt: Listen, Dicts, Attribute und `__slots__` (eine Ebene tief), NumPy-Arrays (Prüfsumme), Tensoren (`_version`), PyTorch-Modelle (Gewichte, Gradienten, train/eval) und Pandas-DataFrames (neue Spalten, geänderte Zellen).
- Comprehensions und Generator-Ausdrücke erscheinen nicht als eigene Aufrufe; ihre Wirkung sieht man in der umgebenden Funktion.
- Threads werden aufgezeichnet; jeder Thread beginnt im Aufrufbaum als eigene Wurzel. Generatoren und Coroutinen erscheinen als mehrere Abschnitte (erster Aufruf, dann "resumed" bis zum nächsten `yield`/`await`).
- Unterprozesse (`multiprocessing`, ein PyTorch-`DataLoader` mit `num_workers > 0`, `subprocess`) werden nicht aufgezeichnet; das Programm läuft trotzdem normal. Für die Analyse ist `num_workers=0` hilfreich.
- Ab Python 3.12 nutzt der Tracer `sys.monitoring` (PEP 669), davor `sys.settrace`.

## Entwicklung

```bash
pip install -e ".[dev]"
pytest
ruff check src tests     # die im dev-Extra festgelegte Version (läuft auch in der CI)

# Browser-Tests der Oberfläche (tests/e2e; übersprungen ohne Playwright oder Chromium)
pip install -e ".[dev,e2e]"
python -m playwright install chromium
pytest tests/e2e         # fehlgeschlagene Tests hinterlassen einen Screenshot in e2e-failures/
python scripts/screenshots.py   # erzeugt die README-Screenshots neu

cd frontend
npm install
npm run dev      # Vite auf :5173, leitet /api an pyvistrace serve (:8765) weiter
npm run lint     # React-Hook-Regeln (läuft auch in der CI)
npm run build    # schreibt nach src/pyvistrace/web/static
```

Die CI testet bei jedem Push Ubuntu (Python 3.10, 3.14) und Windows (3.12), dazu Torch/Pandas/PIL, ruff, die Browser-Tests, Frontend und Wheel. Die volle Matrix mit macOS und allen Python-Versionen läuft montags und per "Run workflow" im Actions-Tab (macOS-Minuten zählen bei privaten Repos zehnfach).

Aufbau:

```
src/pyvistrace/
  analyzer/   Struktur, Kontrollflussgraph, statischer Aufrufgraph (ast)
  tracer/     Recorder + Backends (sys.monitoring / sys.settrace), Runner
  values/     Schnappschüsse aller Typen, Array-Rendering, PNG-Encoder
  store/      SQLite-Ablage (Läufe, Aufrufe, Schritte, Werte, Blobs)
  server/     FastAPI-API + Auslieferung der Oberfläche
frontend/     React + TypeScript + React Flow + ELK
examples/     image_pipeline (NumPy), torch_cnn (PyTorch), edge_cases (Rekursion,
              Exceptions, Generatoren, async, Threads, match, try/finally …)
```

Das gebaute Frontend unter `src/pyvistrace/web/static` ist eingecheckt, damit `pip install git+…` ohne Node funktioniert. Nach Änderungen am Frontend also `npm run build` ausführen und das Ergebnis mit committen.

## Veröffentlichen auf PyPI

Das Paket heißt auf PyPI `pyvistrace` (der Name `pygraph` ist dort vergeben). Veröffentlicht wird über GitHub Actions mit "Trusted Publishing", ohne gespeichertes Passwort:

1. Einmalig auf https://test.pypi.org und https://pypi.org: Menü "Veröffentlichen" (Publishing) → "Add a new pending publisher" → Reiter "GitHub": PyPI Project Name `pyvistrace`, Owner `mzbftd`, Repository name `pyvistrace`, Workflow name `publish.yml`, Environment name leer lassen.
2. Probelauf: im Actions-Tab "Publish to PyPI" → "Run workflow" mit Ziel `testpypi`.
3. Release: `version` in `pyproject.toml` und `src/pyvistrace/__init__.py` erhöhen, committen, auf GitHub ein Release mit Tag `v<version>` (z.B. `v0.1.0`) veröffentlichen. Der Workflow prüft, dass Tag und Version übereinstimmen, baut, prüft mit `twine` und lädt hoch.

Lokal prüfen lässt sich ein Build mit `python -m build && python -m twine check dist/*`.

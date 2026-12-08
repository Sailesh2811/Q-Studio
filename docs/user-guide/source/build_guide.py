"""Builds guide.html (the Qaulium Studio user guide) from the screenshots in final/ and the marker positions
in final/marks.json. render.mjs then prints it to PDF."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

HERE = Path(__file__).parent
SHOTS = HERE / "final"
MARKS = json.loads((SHOTS / "marks.json").read_text())
W, H = 1440, 900  # CSS pixels of the captured window

# Hand-placed markers (CSS pixels) for the screen tour, read off the screenshot.
MARKS["tour"] = [
    {"n": 1, "x": 168, "y": 16, "w": 76, "h": 28},     # project switcher
    {"n": 2, "x": 258, "y": 16, "w": 64, "h": 28},     # File
    {"n": 3, "x": 18, "y": 50, "w": 32, "h": 140},     # left icons (top)
    {"n": 4, "x": 62, "y": 50, "w": 290, "h": 160},    # project panel
    {"n": 5, "x": 520, "y": 280, "w": 790, "h": 380},  # canvas
    {"n": 6, "x": 356, "y": 84, "w": 680, "h": 34},    # status + views
    {"n": 7, "x": 1342, "y": 86, "w": 74, "h": 32},    # Run
    {"n": 8, "x": 1236, "y": 16, "w": 118, "h": 28},   # batteries
    {"n": 9, "x": 18, "y": 780, "w": 32, "h": 66},     # left icons (bottom): Marketplace, Artifacts
]


def figure(name: str, caption: str, legend: list[str] | None = None, key: str | None = None, crop: str = "") -> str:
    marks = MARKS.get(key or name, [])
    spots = []
    for m in marks:
        pad = 4
        left, top = (m["x"] - pad) / W * 100, (m["y"] - pad) / H * 100
        width, height = (m["w"] + 2 * pad) / W * 100, (m["h"] + 2 * pad) / H * 100
        spots.append(
            f'<div class="spot" style="left:{left:.2f}%;top:{top:.2f}%;width:{width:.2f}%;height:{height:.2f}%">'
            f'<span>{m["n"]}</span></div>'
        )
    items = ""
    if legend:
        items = '<ol class="legend">' + "".join(f"<li><b class=\"num\">{i}</b><span>{t}</span></li>" for i, t in enumerate(legend, 1)) + "</ol>"
    return (
        f'<figure class="shot {crop}"><div class="frame"><img src="final/{name}.png" alt="">{"".join(spots)}</div>'
        f"<figcaption>{caption}</figcaption>{items}</figure>"
    )


def tip(text: str, kind: str = "tip", title: str = "Tip") -> str:
    return f'<div class="box {kind}"><div class="box-title">{title}</div><p>{text}</p></div>'


def steps(*items: str) -> str:
    return '<ol class="steps">' + "".join(f"<li>{i}</li>" for i in items) + "</ol>"


def term(cmd: str) -> str:
    return f'<pre class="term"><code>{escape(cmd)}</code></pre>'


css = (HERE / "guide.css").read_text()
font_dir = (HERE / "node_modules" / "@fontsource-variable").resolve()

body = f"""
<section class="cover">
  <img class="cover-icon" src="icon.png" alt="">
  <div class="cover-text">
    <p class="kicker">User guide</p>
    <h1>Qaulium Studio</h1>
    <p class="sub">Build and run quantum programs by connecting blocks.<br>A step-by-step guide for first-time users.</p>
    <p class="meta">Desktop edition · version 0.9.0 beta 1 · November 2026</p>
  </div>
  <div class="cover-shot">{figure('05-results', '', key='none')}</div>
</section>

<section class="toc">
  <h2>What is inside</h2>
  <ol>
    <li><span>What Qaulium Studio is</span><i>3</i></li>
    <li><span>Install it</span><i>4</i></li>
    <li><span>A tour of the screen</span><i>5</i></li>
    <li><span>Your first run, in three clicks</span><i>6</i></li>
    <li><span>Build your own workflow</span><i>9</i></li>
    <li><span>Moving around</span><i>16</i></li>
    <li><span>Saving, exporting and projects</span><i>18</i></li>
    <li><span>Batteries</span><i>20</i></li>
    <li><span>Data and results</span><i>21</i></li>
    <li><span>Settings</span><i>23</i></li>
    <li><span>When something goes wrong</span><i>24</i></li>
    <li><span>Words you will see</span><i>25</i></li>
  </ol>
</section>

<section>
  <h2><em>1</em> What Qaulium Studio is</h2>
  <p class="lead">Qaulium Studio lets you build a quantum program the way you build with toy bricks: you put
  <b>blocks</b> on a page and join them with <b>wires</b>. Then you press <b>Run</b>, and the app shows you
  what came out.</p>
  <p>You do not need to write code, and you do not need a quantum computer. The app comes with its own
  quantum <b>simulator</b> called <b>MENOS</b>: a program that behaves like a quantum computer, running on
  your own PC.</p>
  <div class="cards">
    <div class="card"><h4>No account</h4><p>There is no sign-in. You open the app and start.</p></div>
    <div class="card"><h4>No internet</h4><p>Everything runs on your computer. Your work stays on your computer.</p></div>
    <div class="card"><h4>62 ready examples</h4><p>Open one, press Run, and see it work. Then change it.</p></div>
  </div>
  <h3>Three words to know before you start</h3>
  <dl class="glossary small">
    <dt>Project</dt><dd>A folder for your work. One project can hold many workflows.</dd>
    <dt>Workflow</dt><dd>One drawing of blocks and wires: one program you can run.</dd>
    <dt>Block</dt><dd>One step of the program, for example "make a GHZ state" or "measure". The app also calls
    blocks <b>components</b>.</dd>
  </dl>
  <p>The full word list is on the last page.</p>
</section>

<section>
  <h2><em>2</em> Install it</h2>
  <p>You need a 64-bit computer with <b>Windows 10 or 11</b>, or <b>Ubuntu 22.04 or 24.04</b>, and about
  <b>2&nbsp;GB</b> of free disk space. You do not need to install anything else first.</p>

  <h3>On Windows</h3>
  {steps(
    "Double-click the file <code>qaulium-studio_0.9.0-beta.1_x64.exe</code>.",
    "Windows may show a blue box saying <b>“Windows protected your PC”</b>. This happens because this beta "
    "version is not signed yet. Click <b>More info</b>, then <b>Run anyway</b>.",
    "Read the licence and click <b>I Agree</b>.",
    "Choose who the app is for (<b>Only for me</b> is fine) and where to put it (the suggested folder is fine). "
    "Click <b>Install</b>.",
    "Click <b>Finish</b>. The app opens. Next time, open it from the <b>Start menu</b> or the "
    "<b>Qaulium Studio</b> icon on your desktop.",
  )}
  {tip("The first start can take a few seconds while the app gets ready. A window then opens on the start page.")}

  <h3>On Ubuntu</h3>
  {steps(
    "Open the folder that holds <code>qaulium-studio_0.9.0-beta.1_amd64.deb</code>.",
    "Right-click an empty part of the folder and choose <b>Open in Terminal</b>.",
    "Type this line and press <b>Enter</b>. It asks for your password: type it and press Enter (the "
    "letters do not show while you type; that is normal).",
  )}
  {term("sudo apt install ./qaulium-studio_0.9.0-beta.1_amd64.deb")}
  {steps(
    "When it finishes, open <b>Show Apps</b> (the grid of dots) and click <b>Qaulium Studio</b>.",
  ).replace('<ol class="steps">', '<ol class="steps" start="4">')}

  <h3>Removing the app</h3>
  <p><b>Windows:</b> open <b>Settings → Apps → Installed apps</b>, find <b>Qaulium Studio</b>, click the three
  dots and choose <b>Uninstall</b>.<br>
  <b>Ubuntu:</b> in a terminal, type:</p>
  {term("sudo apt remove qaulium-studio")}
  <p>Removing the app keeps your projects (see <i>Where is my work kept?</i> on page 24).</p>
</section>

<section>
  <h2><em>3</em> A tour of the screen</h2>
  <p>This is what you see once a workflow is open. Each number is explained below the picture.</p>
  {figure('03-example-open', 'The main screen, with the GHZ state example open.', [
    "<b>Project name.</b> Click it to switch to another project, rename it or make a new one.",
    "<b>File menu.</b> New workflow, save to a file, export, rename, delete.",
    "<b>Left icons.</b> From the top: <b>Project</b> (your workflows), <b>Components</b> (the blocks), "
    "<b>Files</b> and <b>Datasets</b>.",
    "<b>Project panel.</b> The workflows in this project. Click one to open it.",
    "<b>Canvas.</b> Your blocks and wires. Drag the empty background to move around; use the mouse wheel to zoom.",
    "<b>Status bar.</b> <i>Build</i> says whether the drawing is complete; <i>Checks</i>, <i>Results</i> and "
    "<i>History</i> are next to it; <i>Flow / Code</i> switches between blocks and code.",
    "<b>Run.</b> Runs the workflow. The keyboard shortcut is <b>Ctrl + Enter</b>.",
    "<b>Batteries.</b> The app's run credits (see section 8).",
    "<b>More places.</b> <b>Marketplace</b> (ready datasets) and <b>Artifacts</b> (saved outputs).",
  ], key='tour')}
</section>

<section>
  <h2><em>4</em> Your first run, in three clicks</h2>
  <p class="lead">The fastest way to learn is to run an example. We will use <b>GHZ state</b>: four qubits
  that are linked together, so that when you look at them they are either <b>all 0</b> or <b>all 1</b>.</p>

  <h3>Click 1: open the example</h3>
  <p>When the app opens you see the start page. The examples are under <b>Start from a working example</b>.</p>
  {figure('01-start', 'The start page.', [
    "<b>Create new project</b> starts an empty project (section 5).",
    "<b>Categories.</b> Click one to see only those examples, for example <i>Algorithms</i> or "
    "<i>Machine learning</i>. Scroll down and click <b>Show all 62 examples</b> to see every one.",
    "<b>GHZ state.</b> Click this card.",
  ])}
  <p>The example opens in a new project. On the canvas you see two blocks joined by a wire: <b>GHZ state</b>
  makes the linked qubits, and <b>Measure</b> looks at them.</p>

  <h3>Click 2: Run</h3>
  <p>Click the green <b>Run</b> button at the top right. The run settings page opens and the run starts.</p>
  {figure('04-run-panel', 'The run page while and after the run.', [
    "<b>Run workflow</b> starts the run again.",
    "<b>Simulator.</b> <code>menos</code> is the built-in simulator. You can leave it as it is.",
    "<b>Shots</b>: how many times the program is repeated (2048). More shots give smoother bars but take longer.",
  ])}
  {tip("Under <b>Before you run</b> the app shows the size of the program and how many batteries it will use, "
       "before it uses any.")}

  <h3>Click 3: Results</h3>
  <p>Click <b>Results</b> in the bar at the top.</p>
  {figure('05-results', 'The results of the GHZ state run.', [
    "<b>Measurement distribution.</b> The answer. <code>0000</code> came out about half the time and "
    "<code>1111</code> the other half. Nothing else ever appears: that is the linked state working.",
    "<b>Stages.</b> What ran, on which simulator, and how long it took.",
    "<b>Plan.</b> MENOS has several ways to simulate; this shows which one it chose and why.",
  ])}
  {tip("Read each answer from right to left: the last digit is qubit 0. So <code>0001</code> means only qubit 0 "
       "was 1.", "note", "Reading the bit strings")}
  {tip("If you press Run again without changing anything, the app shows the earlier answer at once "
       "(<b>“Served from cache”</b>) and uses no batteries.")}
</section>

<section>
  <h2><em>5</em> Build your own workflow</h2>
  <p class="lead">Now build the same thing yourself, from an empty page. It takes about two minutes.</p>

  <h3>Step 1: make a project</h3>
  <p>Go back to the start page (close the app and open it again, or use the project name at the top →
  <b>New project…</b>). Click <b>Create new project</b>, type a name, and click the arrow.</p>
  {figure('11-name-project', 'Name your project.', [
    "Type a name. Below the box it says whether the name is free.",
    "Click the arrow (or press Enter) to create it.",
  ])}

  <h3>Step 2: make a workflow</h3>
  <p>The new project is empty. Click <b>New workflow</b>.</p>
  {figure('12-empty-project', 'An empty project.', ["Click <b>New workflow</b>."])}
  <p>An empty canvas opens. Now open the list of blocks: click the <b>Components</b> icon on the far left
  (the second icon).</p>
  {figure('13-new-workflow', 'A new, empty workflow.', ["The <b>Components</b> icon."])}

  <h3>Step 3: add the blocks</h3>
  <p>The Components panel lists every block, in groups such as <i>Data</i>, <i>Quantum ML</i> and
  <i>Algorithms</i>. Type in the search box to find one quickly.</p>
  {figure('15-search-ghz', 'Searching for a block.', [
    "Type <b>ghz</b> in the search box.",
    "<b>Drag</b> the <i>GHZ state</i> block onto the canvas and let go.",
  ])}
  <p>Do the same for <b>Measure</b>: type <b>measure</b> in the search box and drag <i>Measure</i> onto the
  canvas, to the right of the first block.</p>
  {figure('16-two-blocks', 'Two blocks on the canvas, not joined yet.', [
    "The <b>GHZ state</b> block. <i>n 3</i> means it uses 3 qubits.",
    "The <b>Measure</b> block. It has a red border: something is missing.",
    "The app says what: <i>measure needs qubits on 'in'</i>. The wire is missing.",
  ])}

  <h3>Step 4: join them with a wire</h3>
  <p>Each block has small dots on its sides. Dots on the <b>right</b> are outputs, dots on the <b>left</b> are
  inputs. Press on the <b>out</b> dot of GHZ state, hold the mouse button, move to the <b>in</b> dot of
  Measure, and let go.</p>
  <p>In our case the app refuses the wire, and says why:</p>
  {figure('17-mismatch', 'The wire was refused.', [
    "<b>Width mismatch</b>: GHZ state gives 3 qubits (<code>QReg[3]</code>) but Measure expects 2 "
    "(<code>QReg[2]</code>). The sizes must match.",
  ])}
  {tip("The app never guesses. When something does not fit, it tells you what and why, so you can fix it.",
       "note", "This is normal")}

  <h3>Step 5: change a setting</h3>
  <p><b>Click a block</b> to see its settings. Click the <b>Measure</b> block, change <b>n</b> from 2 to
  <b>3</b>, and press Enter.</p>
  {figure('18-inspector', 'The settings of the Measure block.', [
    "Set <b>n</b> to <b>3</b>.",
    "The block now says <i>n 3</i>.",
  ])}
  <p>Close the settings with the <b>×</b>, then draw the wire again, from <b>out</b> to <b>in</b>. This time
  it stays.</p>
  {figure('19-connected', 'The finished workflow.', [
    "The wire joins the two blocks.",
    "<b>Build: builds</b> with a green tick: the drawing is complete.",
    "Click <b>Run</b>.",
  ])}

  <h3>Step 6: run it and read the answer</h3>
  <p>Click <b>Run</b>, wait a moment, and click <b>Results</b>.</p>
  {figure('20-own-results', 'Your own workflow worked.', [
    "Three qubits this time: <code>000</code> and <code>111</code>, about half each.",
  ])}
  <p>That is all there is to it: <b>add blocks, join them, set their numbers, run</b>. Every example works the
  same way, so open a few and look at how they are built.</p>
  {tip("The app saves your work by itself. The word <b>saved</b> at the top right tells you it is done.")}
</section>

<section>
  <h2><em>6</em> Moving around</h2>
  <h3>Getting back to the canvas</h3>
  <p>After a run you are on the Run or Results page. To get back to your blocks, click the workflow name
  in the bar (it reads <i>GHZ state · Results</i>) and choose <b>Canvas / notebook</b>.</p>
  {figure('06b-view-menu', 'The view menu.', ["<b>Canvas / notebook</b> takes you back to your blocks."])}

  <h3>Earlier runs</h3>
  <p>Click <b>History</b> to see your earlier runs. <b>Re-run exactly</b> repeats one with the same settings;
  <b>Compare backends…</b> runs the same workflow on several simulators side by side. The list of
  <b>Recent runs</b> is also at the bottom of the project panel on the left.</p>
  {figure('06-history', 'The History menu.')}

  <h3>Blocks or code</h3>
  <p>If you like to type, click <b>Code</b> at the top of the canvas. Every block becomes a line of Python,
  and you can run each one with its ▶ button. <b>Flow</b> brings the blocks back. Both views show the same
  workflow: a change in one appears in the other.</p>
  {figure('07-code', 'The same workflow in the Code view.', ["Switch between <b>Flow</b> and <b>Code</b> here."])}
</section>

<section>
  <h2><em>7</em> Saving, exporting and projects</h2>
  <p>Your work is saved by itself as you go. The <b>File</b> menu has everything else:</p>
  {figure('09-file-menu', 'The File menu.')}
  <table class="plain">
    <tr><th>New workflow</th><td>Adds another workflow to this project.</td></tr>
    <tr><th>Open file… / Save to file</th><td>Opens or saves a workflow as a file, for example to send it to someone.</td></tr>
    <tr><th>Duplicate, Rename…, Delete…</th><td>Copy, rename or delete this workflow.</td></tr>
    <tr><th>Export</th><td>Saves the workflow as a Qiskit or PennyLane Python script, an OpenQASM 3 file or a
    Jupyter notebook, for use in other tools.</td></tr>
    <tr><th>Browse templates…</th><td>Opens the list of examples.</td></tr>
  </table>
  <h3>Projects</h3>
  <p>Click the <b>project name</b> at the top left to switch to another project, make a new one, rename,
  close or delete the current one. Deleted projects can be brought back from <b>Deleted projects…</b>.</p>
  {figure('25-project-switcher', 'The project menu.')}
</section>

<section>
  <h2><em>8</em> Batteries</h2>
  <p><b>Batteries</b> are the app's run credits. The green bars at the top right show how many you have
  (500). Click them to see the details.</p>
  {figure('10-batteries', 'The Batteries page.')}
  <ul class="dots">
    <li>You get <b>500 batteries every month</b>. The page says when the next ones arrive.</li>
    <li>A small run on MENOS uses almost nothing (the GHZ run used 0.03). A run that the app has done before
    uses none.</li>
    <li>The app tells you the price <b>before</b> a run (under <i>Before you run</i>).</li>
    <li>Buying batteries is not part of this version.</li>
  </ul>
</section>

<section>
  <h2><em>9</em> Data and results</h2>
  <h3>Marketplace: ready datasets</h3>
  <p>Some examples learn from data, such as flowers or wines. The <b>Marketplace</b> (the shop icon at the
  bottom left) has datasets that are ready to use. Each card shows its size and a <b>Verified</b> mark.
  Drag one onto your canvas to use it.</p>
  {figure('21-marketplace', 'The Dataset Marketplace.')}
  <h3>Datasets: your own data</h3>
  <p>The <b>Datasets</b> icon (the fourth one at the top left) holds your own data. Click <b>Upload</b>, or drop
  a file on the panel. CSV, Parquet, JSON, NumPy, HDF5, Arrow and images can be used.</p>
  {figure('22-datasets', 'Your datasets (left) next to the marketplace.')}
  <h3>Artifacts: everything a run produced</h3>
  <p>Every run keeps what it made: the answer, a chart, the code it ran and a report. Find them under
  <b>Artifacts</b> (top right of the status bar, or the box icon at the bottom left). Click one to see it,
  download it, or run it again exactly.</p>
  {figure('23-artifacts', 'The Artifacts page after two runs.')}
</section>

<section>
  <h2><em>10</em> Settings</h2>
  <p>You do not need to change any settings. The app works as it is.</p>
  <p>If you are an advanced user, you can change a few things in a small text file called
  <code>settings.toml</code>. It does not exist until you create it:</p>
  <table class="plain">
    <tr><th>Windows</th><td><code>C:\\Users\\<i>your name</i>\\AppData\\Roaming\\Qaulium Studio\\settings.toml</code></td></tr>
    <tr><th>Ubuntu</th><td><code>~/.config/qaulium-studio/settings.toml</code></td></tr>
  </table>
  <p>Each line is one setting. For example, to let MENOS use 8 processor threads:</p>
  {term('QSTUDIO_MENOS_THREADS = "8"')}
  <p>Close and open the app again after you change the file.</p>
  {tip("If the file has a mistake, the app says which file and which line when it starts. Fix the line, or "
       "delete the file to go back to normal.", "note", "If you make a mistake")}
</section>

<section>
  <h2><em>11</em> When something goes wrong</h2>
  <table class="faq">
    <tr><th>A block has a red border</th><td>Something in the drawing is missing or does not fit. Read the
    yellow <b>problem</b> box at the bottom of the canvas: it says what is wrong.</td></tr>
    <tr><th>A wire will not stay</th><td>The two ends do not fit. A message at the top says why, for example
    a <b>width mismatch</b>: make the numbers (<i>n</i>) of both blocks the same.</td></tr>
    <tr><th>Run is greyed out</th><td>The drawing is not complete. Look at <b>Build</b> in the status bar and
    fix the problems it lists.</td></tr>
    <tr><th>I cannot find my blocks after a run</th><td>Click the workflow name in the bar and choose
    <b>Canvas / notebook</b> (section 6).</td></tr>
    <tr><th>“Windows protected your PC”</th><td>Click <b>More info</b>, then <b>Run anyway</b>. This beta is not
    signed yet.</td></tr>
    <tr><th>“Qaulium Studio could not start”</th><td>The window shows the reason. Copy the text, or take a
    screenshot, and send it to Qaulium AI support. Then close the window and try again.</td></tr>
    <tr><th>The app is slow on a big program</th><td>Large programs (many qubits) need more memory and time.
    The <i>Before you run</i> table shows the expected time; try fewer qubits or fewer shots.</td></tr>
    <tr><th>Do I need the internet?</th><td>No. The app never needs the internet. Links to websites open in
    your normal web browser.</td></tr>
    <tr><th>Where is my work kept?</th><td>In the <code>.qstudio</code> folder in your home folder (on Windows:
    <code>C:\\Users\\<i>your name</i>\\.qstudio</code>). Copy that folder to make a backup. Removing the app does
    not delete it; delete the folder yourself if you want your projects gone.</td></tr>
  </table>
</section>

<section>
  <h2><em>12</em> Words you will see</h2>
  <dl class="glossary">
    <dt>Artifact</dt><dd>Something a run produced and kept: an answer, a chart, code or a report.</dd>
    <dt>Batteries</dt><dd>The app's run credits. You get 500 each month.</dd>
    <dt>Bit string</dt><dd>An answer such as <code>0101</code>: one digit per qubit, read from right to left.</dd>
    <dt>Block (component)</dt><dd>One step of a workflow, shown as a box on the canvas.</dd>
    <dt>Build</dt><dd>The app's check that the drawing is complete and every wire fits.</dd>
    <dt>Canvas</dt><dd>The big page where you place blocks and wires.</dd>
    <dt>Dataset</dt><dd>A table of data that a workflow can learn from.</dd>
    <dt>GHZ state</dt><dd>A group of qubits linked so that they are all 0 or all 1 when measured.</dd>
    <dt>Measure</dt><dd>The block that looks at the qubits and turns them into ordinary 0s and 1s.</dd>
    <dt>MENOS</dt><dd>The quantum simulator inside Qaulium Studio. It runs on your computer.</dd>
    <dt>Project</dt><dd>A folder for your work, holding one or more workflows.</dd>
    <dt>Qubit</dt><dd>The quantum version of a bit. It can be 0 and 1 at the same time until it is measured.</dd>
    <dt>Run</dt><dd>Carrying out a workflow once, from start to end.</dd>
    <dt>Shots</dt><dd>How many times a program is repeated in one run. The bars show how often each answer came out.</dd>
    <dt>Simulator</dt><dd>A program that behaves like a quantum computer, on an ordinary computer.</dd>
    <dt>Wire</dt><dd>A line from one block's output to another block's input. It carries qubits or data.</dd>
    <dt>Workflow</dt><dd>A drawing of blocks and wires that you can run.</dd>
  </dl>
  <p class="end">Qaulium Studio · © 2026 Qaulium AI · qauliumai.com</p>
</section>
"""

html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Qaulium Studio User Guide</title>
<style>
@font-face {{ font-family: 'Inter'; src: url('file://{font_dir}/inter/files/inter-latin-wght-normal.woff2') format('woff2'); font-weight: 100 900; }}
@font-face {{ font-family: 'Chivo'; src: url('file://{font_dir}/chivo/files/chivo-latin-wght-normal.woff2') format('woff2'); font-weight: 100 900; }}
@font-face {{ font-family: 'JetBrains Mono'; src: url('file://{font_dir}/jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2') format('woff2'); font-weight: 100 900; }}
{css}
</style></head><body>{body}</body></html>"""
(HERE / "guide.html").write_text(html)
print("wrote guide.html")

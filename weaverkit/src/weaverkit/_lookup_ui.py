"""The browser app served by ``braidworks serve``: Look up, Sources and Saved.

One self-contained page (no external fonts or scripts) serves ``/``, ``/sources`` and
``/saved`` (``/explore`` is kept as an alias of ``/sources``) and switches between them
without a reload, so a result survives moving between views.

- **Look up** reads as a sentence ("Look up 4 IDs as protein.query and return …"); each
  part opens a card. The planned route is drawn as a small loom.
- **Sources** is the loom: shared keys run down as warp threads, capabilities run across
  as weft. "Thread a route" numbers every key by passes from a start key and draws the
  route to the chosen end as one thread.
- **Saved** holds runs, saved queries and examples, each with a woven swatch of its route.

The installed field catalogue and the source grid are injected at render time; route
planning, runs, review and saved runs use ``/api/plan``, ``/api/run/stream``,
``/api/review``, ``/api/resume`` and ``/api/runs``.
"""

from __future__ import annotations

import html
import json
from collections import Counter

from braidworks.core.catalog import field_catalog
from braidworks.core.registry import BraidRegistry
from braidworks.core.traverse import relationship_name

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Braidworks</title>
<style>
/* Linen (light) and walnut (dark). Source colours are by domain; status is always a word. */
:root {
  --bg: #f3ecdf; --panel: #fbf8f1; --line: #dccfb8; --wash: #ede3d1; --warp: #d9ccb4; --hi: #f1e4c8;
  --ink: #2b2119; --muted: #65564a; --shuttle: #2b2119;
  --org: #94660f; --mic: #56662b; --dis: #6a3f6b; --pro: #2f4b78; --str: #a63d2f; --other: #65564a;
  --rev: #7a4b00; --rev-bg: #f6e7c4; --err: #b3261e; --err-bg: #fbe5e3;
  --sans: "IBM Plex Sans", "Source Sans 3", "Segoe UI", system-ui, -apple-system, sans-serif;
  --mono: "IBM Plex Mono", "JetBrains Mono", ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  --shadow: 0 18px 48px rgba(43, 33, 25, 0.18);
  color-scheme: light;
}
@media (prefers-color-scheme: dark) { :root {
  --bg: #1c1612; --panel: #26201a; --line: #43372c; --wash: #30281f; --warp: #41362b; --hi: #3a2f1f;
  --ink: #f1e6d2; --muted: #b6a58d; --shuttle: #f1e6d2;
  --org: #ddaa4a; --mic: #a9b86c; --dis: #c397c4; --pro: #93acd8; --str: #e58a72; --other: #b6a58d;
  --rev: #f0c46a; --rev-bg: #4a3816; --err: #ff8a80; --err-bg: #3d1f1d;
  --shadow: 0 18px 48px rgba(0, 0, 0, 0.45);
  color-scheme: dark; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.5 var(--sans); }
button, input, select, textarea { font: inherit; color: inherit; }
button { cursor: pointer; }
code, .mono { font-family: var(--mono); font-size: 0.9em; }
h1, h2, h3 { margin: 0; }
[hidden] { display: none !important; }
body.static .server, body.static #adv { display: none !important; }
:focus-visible { outline: 2px solid var(--ink); outline-offset: 2px; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
.muted { color: var(--muted); }
.btn { min-height: 40px; padding: 0 14px; border-radius: 8px; border: 1px solid var(--line); background: transparent; font-size: 14px; }
.btn:hover { border-color: var(--ink); }
.btn.primary { border: 0; background: var(--ink); color: var(--bg); font-weight: 600; }
.btn.primary:disabled { opacity: 0.45; cursor: not-allowed; }
.btn.small { min-height: 34px; padding: 0 11px; font-size: 13px; }
input[type=search], input[type=text], input[type=number], select, textarea { border: 1px solid var(--line); border-radius: 8px; background: var(--bg); padding: 0 11px; min-height: 40px; }
textarea { padding: 10px 12px; font: 14px/1.6 var(--mono); width: 100%; resize: vertical; }
.dye { display: inline-block; width: 4px; height: 14px; border-radius: 2px; flex: none; }
.seg { display: inline-flex; padding: 3px; border-radius: 9px; background: var(--wash); }
.seg button { min-height: 34px; padding: 0 12px; border-radius: 7px; border: 0; background: transparent; font-size: 14px; }
.seg button[aria-checked="true"], .seg button[aria-selected="true"] { background: var(--panel); font-weight: 600; }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 12px; }

/* header */
.top { border-bottom: 1px solid var(--line); background: var(--panel); }
.top .in { max-width: 1376px; margin: 0 auto; padding: 12px 32px; display: flex; flex-wrap: wrap; align-items: center; gap: 12px 28px; }
.brand { display: flex; color: var(--ink); }
.brand svg { width: 210px; height: 22px; }
.nav { display: flex; gap: 4px; }
.nav a { text-decoration: none; color: var(--muted); padding: 8px 14px; border-radius: 6px; }
.nav a[aria-current="page"] { background: var(--wash); color: var(--ink); font-weight: 600; }
details.adv { margin-left: auto; position: relative; }
details.adv > summary { list-style: none; display: inline-flex; align-items: center; gap: 8px; min-height: 40px; padding: 0 14px; border-radius: 8px; border: 1px solid var(--line); cursor: pointer; font-size: 14px; }
details.adv > summary::-webkit-details-marker { display: none; }
details.adv[open] > summary { border-color: var(--ink); }
.badge { font-size: 12px; padding: 0 7px; border-radius: 99px; background: var(--wash); color: var(--muted); }
.advgrid { position: absolute; z-index: 20; right: 0; top: calc(100% + 8px); width: min(480px, 92vw); max-height: 80vh; overflow-y: auto; padding: 18px; display: grid; gap: 14px; background: var(--panel); border: 1px solid var(--line); border-radius: 12px; box-shadow: var(--shadow); }
.advgrid label { display: grid; gap: 4px; font-size: 13.5px; font-weight: 600; }
.advgrid .note, .note { font-weight: 400; font-size: 12.5px; color: var(--muted); }
.advgroup { font-size: 12.5px; font-weight: 600; color: var(--muted); border-top: 1px solid var(--line); padding-top: 10px; }
.advgroup:first-child { border-top: 0; padding-top: 0; }
.two { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }

main { max-width: 1376px; margin: 0 auto; padding: 22px 32px 64px; display: grid; gap: 22px; }
.notice { margin: 0; padding: 10px 14px; border-radius: 8px; background: var(--rev-bg); font-weight: 600; }

/* look up: the query sentence and its cards */
.query { position: relative; }
.sentence { position: relative; padding: 18px 20px; display: grid; gap: 10px; font-size: 16px; }
.line { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.line > .lead { width: 84px; color: var(--muted); }
.tok { display: inline-flex; align-items: center; gap: 8px; min-height: 44px; padding: 0 12px; border-radius: 8px; border: 1px solid var(--line); background: var(--bg); font-size: 14.5px; max-width: 100%; }
.tok[aria-expanded="true"] { border: 1.5px solid var(--ink); }
.tok .preview { font-family: var(--mono); font-size: 13px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 34ch; }
.tok.add { border-style: dashed; border-color: var(--muted); background: transparent; }
.chosen { display: contents; }
.chip { display: inline-flex; align-items: center; gap: 6px; min-height: 44px; padding: 0 4px 0 10px; border-radius: 8px; background: var(--wash); font: 13.5px var(--mono); }
.chip button { width: 32px; height: 32px; border: 0; border-radius: 6px; background: transparent; color: var(--muted); display: inline-grid; place-items: center; }
.chip button:hover { background: var(--line); color: var(--ink); }
.line .go { margin-left: auto; display: flex; gap: 8px; align-items: center; }
.pop { position: absolute; z-index: 10; top: calc(100% - 6px); left: 20px; width: min(560px, calc(100% - 40px)); padding: 16px; display: grid; gap: 12px; background: var(--panel); border: 1px solid var(--line); border-radius: 12px; box-shadow: var(--shadow); }
.pop.wide { width: min(740px, calc(100% - 40px)); }
.pop .foot { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
.drop { display: grid; place-items: center; gap: 4px; padding: 16px; border: 1.5px dashed var(--muted); border-radius: 10px; text-align: center; cursor: pointer; }
.list { border: 1px solid var(--line); border-radius: 8px; max-height: 440px; overflow-y: auto; }
.typeopt { display: grid; grid-template-columns: 4px minmax(0, 1fr); gap: 2px 10px; width: 100%; text-align: left; padding: 9px 12px; border: 0; border-top: 1px solid var(--line); background: transparent; }
.typeopt:first-child { border-top: 0; }
.typeopt[aria-checked="true"] { background: var(--wash); }
.typeopt .dye { grid-row: span 2; height: auto; }
.typeopt .tid { font: 500 13.5px var(--mono); }
.typeopt .desc { font-size: 12.5px; color: var(--muted); }
.group { border-top: 1px solid var(--line); }
.group:first-child { border-top: 0; }
.ghead { display: flex; align-items: center; gap: 8px; padding: 9px 12px 3px; font-size: 13.5px; }
.ghead b { font-weight: 600; }
.match { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 2px 10px; align-items: start; padding: 6px 12px 6px 24px; cursor: pointer; }
.match input { margin-top: 4px; width: 16px; height: 16px; accent-color: var(--ink); }
.match .tid { font: 500 13px var(--mono); }
.match .desc { display: block; font-size: 12.5px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.match .tag { font-size: 12px; color: var(--muted); white-space: nowrap; }
.match.off { opacity: 0.5; cursor: not-allowed; }
.thru { display: grid; grid-template-columns: auto 4px minmax(0, 1fr); gap: 2px 10px; align-items: start; width: 100%; text-align: left; padding: 9px 12px; border: 0; border-top: 1px solid var(--line); background: transparent; }
.thru:first-child { border-top: 0; }
.thru input { margin-top: 3px; width: 16px; height: 16px; accent-color: var(--ink); grid-row: span 2; }
.thru .dye { grid-row: span 2; height: auto; }
.thru .what { font-size: 13.5px; }
.thru .gives { font-size: 12.5px; color: var(--muted); }
.thru.off { opacity: 0.5; }
.morebtn { margin: 0 0 6px 24px; min-height: 30px; padding: 0 8px; border: 0; background: transparent; text-decoration: underline; font-size: 13px; }

/* route: a small loom (keys down, passes across) */
.routerow { border-top: 1px solid var(--line); padding: 14px 20px 16px; display: grid; gap: 10px; }
.routerow .head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 14px; font-size: 13px; }
.routerow .head b { font-weight: 600; color: var(--muted); }
.problem { color: var(--rev); font-size: 13.5px; white-space: pre-line; }
.options { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px 16px; }
.options label { display: grid; gap: 4px; font-size: 13.5px; }
.miniloom { overflow-x: auto; }
.progress { font-size: 13.5px; color: var(--muted); }
.progress.error { color: var(--err); }

/* woven cells, shared by the grid, the route and the swatches */
.wv { display: grid; place-items: center; }
.ring { width: 11px; height: 11px; border-radius: 99px; border: 2.5px solid currentColor; background: var(--panel); }
.sq { width: 11px; height: 11px; border-radius: 2px; background: currentColor; }
.sq.fan { outline: 2px solid currentColor; outline-offset: 2px; }

/* results */
.results { display: grid; gap: 12px; }
.rhead { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; }
.rhead h2 { font-size: 20px; }
.counts, .downloads { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.pill { min-height: 34px; padding: 0 12px; border-radius: 99px; border: 1px solid var(--line); background: transparent; font-size: 13px; font-weight: 500; }
.pill[aria-pressed="true"] { border: 1.5px solid var(--ink); background: var(--wash); }
.resumebar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; padding: 12px 16px; border-radius: 10px; background: var(--rev-bg); }
.tablebox { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; font-size: 13.5px; }
th, td { text-align: left; vertical-align: top; padding: 11px 14px; border-top: 1px solid var(--line); }
thead th { border-top: 0; font-size: 12px; font-weight: 600; color: var(--muted); background: var(--wash); white-space: nowrap; }
thead th code { color: var(--ink); }
td.input { font-family: var(--mono); font-weight: 500; white-space: nowrap; }
.matched { margin-top: 3px; color: var(--muted); font: 12px var(--sans); white-space: normal; min-width: 200px; max-width: 280px; }
.status { display: inline-flex; align-items: center; gap: 6px; padding: 1px 7px; border-radius: 5px; font-size: 12px; font-weight: 600; }
.status::before { content: ""; width: 7px; height: 7px; border-radius: 99px; background: currentColor; }
.s-review { background: var(--rev-bg); color: var(--rev); }
.s-unresolved { color: var(--muted); }
.s-unresolved::before { background: transparent; border: 1.5px solid currentColor; }
.s-error { background: var(--err-bg); color: var(--err); }
.vals { display: flex; flex-wrap: wrap; gap: 4px; max-width: 340px; }
.vals code { background: var(--bg); border-radius: 4px; padding: 1px 6px; }
.vals.prose { display: grid; gap: 3px; }
.size { display: block; margin-top: 5px; font-size: 12px; color: var(--muted); }
.more { border: 0; background: none; padding: 0; font-size: 12px; text-decoration: underline; }
.absent, .missing { color: var(--muted); font-size: 12.5px; }
.why { margin-top: 4px; color: var(--rev); font-size: 12px; }
tr.review-row td { background: var(--rev-bg); }
.review { display: grid; gap: 6px; }
.cand { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 13px; }
.cand .conf { font-family: var(--mono); font-size: 12px; color: var(--muted); }
.choose { border: 1px solid var(--rev); background: var(--panel); color: var(--rev); border-radius: 6px; padding: 2px 10px; font-size: 12.5px; }
.choose[aria-pressed="true"] { background: var(--rev); color: var(--panel); }
.after { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.after .card { padding: 16px 18px; display: grid; gap: 10px; align-content: start; }
.after h3 { font-size: 15px; }
.hop { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; font-size: 13px; padding: 6px 0; border-top: 1px solid var(--line); }
.hop:first-child { border-top: 0; }
.hop .n { width: 18px; color: var(--muted); }
.hop .tally { width: 100%; padding-left: 28px; color: var(--muted); font-size: 12.5px; }
.hop .bad { color: var(--err); }
.cite { display: grid; gap: 2px; font-size: 13px; border-top: 1px solid var(--line); padding-top: 8px; }
.cite:first-child { border-top: 0; padding-top: 0; }
.cite a { color: inherit; word-break: break-all; }
.lic { font: 12px var(--mono); color: var(--muted); }

/* sources: the loom */
.tools { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; }
.tools input[type=search] { flex: 0 1 260px; min-width: 180px; background: var(--panel); }
.domains { display: flex; flex-wrap: wrap; gap: 4px; }
.domains button { display: inline-flex; align-items: center; gap: 6px; min-height: 40px; padding: 0 10px; border-radius: 8px; border: 1px solid var(--line); background: var(--panel); font-size: 13.5px; }
.domains button[aria-pressed="true"] { border: 1.5px solid var(--ink); background: var(--wash); }
.threadbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; min-height: 48px; padding: 6px 8px 6px 14px; }
.endpoint { font: 600 13px var(--mono); padding: 3px 9px; border-radius: 99px; border: 1.5px solid var(--ink); }
.endpoint.empty { border: 1px dashed var(--muted); font-weight: 400; color: var(--muted); }
.endpoint.preview { border-style: dashed; }
.readout { margin: 0; flex: 1; min-width: 240px; font-size: 13.5px; color: var(--muted); }
.loomwrap { display: flex; flex-wrap: wrap; gap: 20px; align-items: flex-start; }
.loom { flex: 999 1 820px; min-width: 0; overflow-x: auto; }
.lgrid { display: grid; width: max-content; padding-right: 16px; }
.lcorner { display: flex; flex-direction: column; justify-content: space-between; gap: 12px; padding: 14px 12px 10px 16px; border-bottom: 1px solid var(--line); }
.legend { list-style: none; margin: 0; padding: 0; display: grid; gap: 8px; font-size: 13px; }
.legend li { display: flex; align-items: center; gap: 10px; color: var(--ink); }
.legend .slot { display: inline-grid; place-items: center; width: 16px; height: 16px; flex: none; }
.legend .num { font-size: 11px; font-weight: 600; border-radius: 99px; background: var(--wash); }
.lcorner .seg button { padding: 0 9px; font-size: 13px; white-space: nowrap; }
.kh { width: 20px; padding: 12px 0 6px; border: 0; border-bottom: 1px solid var(--line); background: transparent; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 5px; color: var(--muted); }
.kh.on { color: var(--ink); font-weight: 600; background: var(--hi); }
.kh.reach { color: var(--ink); }
.kh .kn { writing-mode: vertical-rl; transform: rotate(180deg); font: 12px var(--mono); white-space: nowrap; height: 236px; overflow: hidden; text-align: left; }
.kh .kb { width: 18px; height: 18px; display: grid; place-items: center; border-radius: 99px; font-size: 11px; font-weight: 600; }
.kh .kb.end { background: var(--shuttle); color: var(--panel); }
.kh .kb.hop { background: var(--wash); color: var(--ink); }
.kh .kd { width: 16px; height: 4px; border-radius: 2px; }
.rl { display: flex; align-items: center; gap: 8px; height: 24px; padding: 0 12px 0 16px; border: 0; background: transparent; text-align: left; color: var(--muted); }
.rl.lit { color: var(--ink); }
.rl.on { background: var(--hi); }
.rl .w { width: 64px; flex: none; font-size: 12.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rl .w.first { font-weight: 600; color: var(--ink); }
.rl .c { font: 12px var(--mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rl.on .c { font-weight: 600; }
.rc { display: flex; }
.rc.sep, .rl.sep { border-top: 1px solid var(--line); }
.cell { width: 20px; height: 24px; display: grid; place-items: center; cursor: pointer; }
.fold .rl, .fold .cell { height: 30px; }
.hv { background-color: var(--wash) !important; }
.side { flex: 1 1 260px; max-width: 300px; min-width: 0; position: sticky; top: 16px; max-height: calc(100vh - 32px); overflow-y: auto; padding: 18px 20px; display: grid; gap: 14px; }
.side h2 { font-size: 17px; overflow-wrap: anywhere; }
.side .sec { display: grid; gap: 6px; border-top: 1px solid var(--line); padding-top: 12px; }
.side .sec > span { font-size: 12.5px; font-weight: 600; color: var(--muted); }
.step { display: flex; align-items: center; gap: 8px; font-size: 13.5px; }
.step .c { font: 12.5px var(--mono); color: var(--muted); overflow-wrap: anywhere; }
.keypill { justify-self: start; display: inline-flex; align-items: center; gap: 7px; min-height: 30px; padding: 0 10px; border-radius: 99px; border: 1px solid var(--line); background: transparent; font: 12.5px var(--mono); text-align: left; overflow-wrap: anywhere; }
button.keypill:hover { border-color: var(--ink); }
.actions { display: flex; flex-wrap: wrap; gap: 8px; }

/* saved: the pattern book */
.savedtools { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 14px; }
.savedtools input[type=search] { flex: 0 1 340px; min-width: 220px; background: var(--panel); }
.shelf { display: grid; gap: 10px; }
.shelf h2 { font-size: 15px; }
.cards { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 12px; }
.pattern { display: grid; grid-template-rows: auto 1fr; overflow: hidden; }
.pattern.waiting { border: 1.5px solid var(--rev); }
.swatch { display: grid; height: 92px; padding: 10px 18px; background: var(--bg); border-bottom: 1px solid var(--line); }
.pbody { display: grid; gap: 8px; padding: 14px 16px; }
.pbody h3 { font-size: 15px; }
.route-line { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; font-size: 13px; color: var(--muted); }
.route-line code { color: var(--ink); }
.pfoot { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.pfoot .meta { margin-right: auto; font-size: 12.5px; color: var(--muted); }
.strip { display: flex; height: 6px; border-radius: 3px; overflow: hidden; gap: 2px; }
.empty { padding: 18px; color: var(--muted); font-size: 14px; }
@media (max-width: 720px) { .line > .lead { width: auto; } .top .in, main { padding-inline: 16px; } }
</style>
</head>
<body>
<header class="top">
  <div class="in">
    <a class="brand" href="/" data-view="lookup" aria-label="Braidworks home">
      <svg viewBox="-3 -3 404 42" fill="none" stroke="currentColor" stroke-width="5" stroke-linecap="square" stroke-linejoin="round" aria-hidden="true"><path d="M2 34V2h14c7 0 11 3 11 8s-4 8-11 8H2m14 0c8 0 13 3 13 8s-5 8-13 8H2"/><path transform="translate(40 0)" d="M2 34V2h14c8 0 13 4 13 9s-5 10-13 10H2m14 0 14 13"/><path transform="translate(81 0)" d="M1 34 15 2h3l14 32M6 24h21"/><path transform="translate(123 0)" d="M2 2h14M9 2v32M2 34h14"/><path transform="translate(151 0)" d="M2 34V2h12c11 0 17 6 17 16s-6 16-17 16H2"/><g transform="translate(191 0)" stroke-linecap="butt"><path d="M16 4 33 33h3l9-31"/><path d="M19.45 22 26.48 10" stroke="var(--panel)" stroke-width="9"/><path d="M1 2 10 33h3L30 4"/><path d="M19.45 22 26.48 10" stroke="var(--str)"/></g><path transform="translate(246 0)" d="M33 18c0 10-6 17-16 17S1 28 1 18 7 1 17 1s16 7 16 17Z"/><path transform="translate(288 0)" d="M2 34V2h14c8 0 13 4 13 9s-5 10-13 10H2m14 0 14 13"/><path transform="translate(328 0)" d="M2 2v32M28 2 2 24m11-9 16 19"/><path transform="translate(367 0)" d="M28 6c-4-3-8-5-14-5C6 1 2 5 2 10c0 12 27 3 27 15 0 6-5 10-14 10-6 0-11-2-15-6"/></svg>
    </a>
    <nav class="nav" aria-label="Main">
      <a href="/" data-view="lookup" class="server">Look up</a>
      <a href="/sources" data-view="sources">Sources</a>
      <a href="/saved" data-view="saved" class="server">Saved</a>
    </nav>
    <details class="adv" id="adv">
      <summary>Settings <span class="badge" id="changed" hidden></span></summary>
      <div class="advgrid">
        <span class="advgroup">Sources and matching</span>
        <label for="a-policy">Where to look
          <select id="a-policy"><option value="local_first">Local data first, then web APIs</option><option value="api_first">Web APIs first, then local data</option><option value="local_only">Local data only</option><option value="api_only">Web APIs only</option></select></label>
        <label for="a-review">Ambiguous matches
          <select id="a-review"><option value="halt">Pause for my choice</option><option value="allow_continue">Take the best match (the row stays marked)</option></select></label>
        <label for="a-conf">Minimum confidence (0–1)
          <input type="number" id="a-conf" min="0" max="1" step="0.05" value="0"><span class="note">Lower-scoring matches pause for review. Scores are source heuristics.</span></label>
        <span class="advgroup">Lists in later steps</span>
        <label for="a-expand">When a step returns a list
          <select id="a-expand"><option value="top">Use the first member</option><option value="all">Follow every member</option><option value="top_k">Follow the first few</option></select></label>
        <div class="two">
          <label for="a-k">How many to follow<input type="number" id="a-k" min="1" value="3"></label>
          <label for="a-max">Most rows in one run<input type="number" id="a-max" min="1" value="10000"></label>
        </div>
        <span class="advgroup">Cache and saved runs</span>
        <label for="a-cache">Lookup cache file<input type="text" id="a-cache" class="mono" placeholder="off, e.g. data/lookups.sqlite"></label>
        <label for="a-rundb">Saved runs file<input type="text" id="a-rundb" class="mono" placeholder="off, e.g. data/runs.sqlite"><span class="note">Set this to keep runs you can reopen or continue from Saved.</span></label>
        <div class="two">
          <label for="a-runid">Run name<input type="text" id="a-runid" placeholder="generated if blank"></label>
          <label for="a-lease">Run lease (seconds)<input type="number" id="a-lease" min="1" value="60"></label>
        </div>
        <span class="note">Files are on the server’s disk, inside the folder it was started in (or its <code>--data-dir</code>).</span>
        <button type="button" class="btn small" id="resetadv">Reset to defaults</button>
      </div>
    </details>
  </div>
</header>

<main>
  __NOTICE__

  <!-- LOOK UP -->
  <section id="view-lookup" aria-label="Look up">
    <h1 class="sr">Look up</h1>
    <div style="display:grid; gap:22px">
    <section class="card query" aria-label="Query">
      <div class="sentence">
        <div class="line">
          <span class="lead">Look up</span>
          <button type="button" class="tok" id="tok-ids" aria-expanded="false" aria-controls="pop-ids"><b id="idcount">0 IDs</b><span class="preview" id="idpreview">paste or upload</span></button>
          <span class="muted" id="as-word">as</span>
          <button type="button" class="tok mono" id="tok-type" aria-expanded="false" aria-controls="pop-type"></button>
        </div>
        <div class="line">
          <span class="lead">for each</span>
          <span class="chosen" id="through" aria-live="polite"></span>
          <button type="button" class="tok add" id="tok-through" aria-expanded="false" aria-controls="pop-through">+ Follow a list <span class="note">optional</span></button>
        </div>
        <div class="line">
          <span class="lead">and return</span>
          <span class="chosen" id="chosen" aria-live="polite"></span>
          <button type="button" class="tok add" id="tok-add" aria-expanded="false" aria-controls="pop-fields">+ Add field</button>
          <span class="go">
            <button type="button" class="btn" id="save">Save query</button>
            <input type="text" id="savename" placeholder="Name this query" aria-label="Query name" hidden>
            <button type="button" class="btn" id="saveok" hidden>Save</button>
            <button type="button" class="btn primary" id="run" disabled>Get fields</button>
          </span>
        </div>

        <div class="pop" id="pop-ids" role="dialog" aria-label="Your IDs" hidden>
          <label for="ids" class="note">One ID per line. Commas and semicolons also separate IDs; spaces do not, so names like Escherichia coli stay whole.</label>
          <textarea id="ids" rows="7" spellcheck="false" aria-label="Identifiers" placeholder="P04637&#10;BRCA1"></textarea>
          <label class="drop" for="file"><b>Upload a list or a table</b><span class="note">A .txt file fills the box. For a .csv, .tsv or Excel (.xlsx) file, choose the column that holds your IDs and say what they are.</span></label>
          <input type="file" id="file" accept=".txt,.csv,.tsv,.xlsx,text/plain,text/csv,text/tab-separated-values,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" hidden>
          <span class="note" id="tablenote" hidden></span>
          <div class="tablepick" id="tablepick" hidden></div>
          <div class="foot"><button type="button" class="btn small" id="cleartable" hidden>Use pasted IDs instead</button><span></span><button type="button" class="btn primary" data-close>Done</button></div>
        </div>

        <div class="pop" id="pop-type" role="dialog" aria-label="Type of these IDs" hidden>
          <input type="search" id="typeq" placeholder="Search types" aria-label="Search types">
          <div class="list" id="types" role="radiogroup" aria-label="Input type"></div>
          <div class="foot"><span class="note">Common starting types first. Braidworks does not guess: the type decides the route.</span><button type="button" class="btn primary" data-close>Done</button></div>
        </div>

        <div class="pop wide" id="pop-through" role="dialog" aria-label="Follow a list" hidden>
          <p class="note" style="margin:0">Some sources return a list, such as every ortholog of a gene or every child taxon. Pick one to look up your fields for every member of that list, one row each. Each row keeps the ID it came from.</p>
          <div class="list" id="throughs"></div>
          <div class="foot"><span class="note" id="throughnote"></span><button type="button" class="btn primary" data-close>Done</button></div>
        </div>

        <div class="pop wide" id="pop-fields" role="dialog" aria-label="Add fields" hidden>
          <div style="display:flex; gap:8px"><input type="search" id="q" style="flex:1; min-width:0" placeholder="Search fields, e.g. structures, pathways, lineage" aria-label="Search fields"><button type="button" class="btn primary" data-close>Done</button></div>
          <div class="foot note"><span id="fieldsummary"></span><span id="fieldscope"></span></div>
          <div class="list" id="matches"></div>
        </div>
      </div>

      <div class="routerow" id="routebox">
        <div class="head"><b>Route</b><span id="routehead" class="muted">Choose IDs, their type and a field.</span></div>
        <div class="miniloom" id="routeloom"></div>
        <div class="problem" id="problem"></div>
        <details id="optionsbox" hidden><summary class="note" id="optionshead" style="cursor:pointer">Options for this route</summary><div class="options" id="options" style="padding-top:10px"></div></details>
        <span class="progress" id="progress" aria-live="polite">Paste IDs, choose their type and at least one field.</span>
      </div>
    </section>

    <section class="results" id="results" hidden aria-live="polite">
      <div class="rhead">
        <h2>Results</h2>
        <div class="counts" id="counts"></div>
        <div class="downloads" aria-label="Download">
          <label>Format <select id="exfmt"><option value="csv">CSV</option><option value="tsv">TSV</option><option value="xlsx">Excel</option><option value="json">JSON</option></select></label>
          <label><input type="checkbox" class="expart" value="results" checked> Results</label>
          <label><input type="checkbox" class="expart" value="sources" checked> Sources</label>
          <label><input type="checkbox" class="expart" value="bib" checked> Citations (BibTeX)</label>
          <label title="Write identifiers with their standard prefix, as Translator and BioThings tools exchange them"><input type="checkbox" id="excurie"> IDs as CURIEs (NCBITaxon:9606)</label>
          <label title="One .zip with the parts and a standard description of the run (RO-Crate): the query, when it ran, each source's version, licence and citation. IDs are written as CURIEs."><input type="checkbox" id="excrate"> As an RO-Crate</label>
          <button class="btn small" type="button" id="exgo">Download</button>
          <button class="btn small" type="button" id="exreport" title="A report of the run for people: what was asked, what came back, the sources and a methods paragraph. One HTML file that works offline.">Report</button>
        </div>
      </div>
      <div class="resumebar" id="resumebar" hidden>
        <span id="resumetext"></span>
        <button class="btn primary" id="resume" type="button">Resume</button>
      </div>
      <div class="card tablebox"><table id="table"></table></div>
      <div class="after">
        <section class="card" id="routecard" hidden>
          <h3>How this was answered</h3>
          <div id="route"></div>
          <a href="/sources" data-view="sources" class="note">See these sources in Sources</a>
        </section>
        <section class="card" id="citecard" hidden>
          <h3>Sources to cite</h3>
          <div id="cites"></div>
        </section>
      </div>
    </section>
    </div>
  </section>

  <!-- SOURCES -->
  <section id="view-sources" aria-label="Sources" hidden>
    <h1 class="sr">Sources</h1>
    <div style="display:grid; gap:12px">
      <details class="card" id="srcmanage" hidden style="padding:12px 16px">
        <summary style="cursor:pointer; font-weight:600">Published sources <span class="note" id="smsum"></span></summary>
        <p class="note" style="margin:8px 0">Add a published source to this installation, or remove one, the same as <code>braidworks sources add</code>. The core set comes with <code>pip install braidworks</code>; add-ons need a large download, a long setup, or have a restricted licence.</p>
        <div style="overflow-x:auto"><table class="ldtable" style="width:100%; border-collapse:collapse; font-size:13.5px"><tbody id="smrows"></tbody></table></div>
      </details>
      <details class="card" id="localdata" hidden style="padding:12px 16px">
        <summary style="cursor:pointer; font-weight:600">Local data <span class="note" id="ldsum"></span></summary>
        <p class="note" style="margin:8px 0">Sources that can answer from a local copy, for faster and reproducible runs. Setting one up downloads and builds it here, the same as <code>braidworks setup</code>.</p>
        <div style="overflow-x:auto"><table class="ldtable" style="width:100%; border-collapse:collapse; font-size:13.5px"><tbody id="ldrows"></tbody></table></div>
      </details>
      <div class="tools">
        <div class="seg" role="radiogroup" aria-label="Mode" id="modes"></div>
        <input type="search" id="lq" placeholder="Filter by source, capability or key" aria-label="Filter sources and keys">
        <div class="domains" role="group" aria-label="Domain" id="domains"></div>
        <button type="button" class="btn" id="lclear" style="border-color:var(--ink); font-weight:600" hidden>Clear</button>
      </div>
      <div class="card threadbar">
        <span id="ends"></span>
        <p class="readout" id="readout" aria-live="polite"></p>
        <label class="note" style="display:inline-flex; align-items:center; gap:8px">Examples <select id="presets"></select></label>
      </div>
      <div class="loomwrap">
        <div class="loom card" id="loom"></div>
        <aside class="card side" id="side"></aside>
      </div>
    </div>
  </section>

  <!-- SAVED -->
  <section id="view-saved" aria-label="Saved" hidden>
    <h1 class="sr">Saved</h1>
    <div style="display:grid; gap:22px">
      <div class="savedtools">
        <input type="search" id="sq" placeholder="Search runs, queries and examples" aria-label="Search saved items">
        <div class="seg" role="radiogroup" aria-label="Show" id="shelves"></div>
        <span class="note" id="rundbnote" style="margin-left:auto"></span>
      </div>
      <div id="gallery" style="display:grid; gap:22px"></div>
    </div>
  </section>
</main>

<script>
const CATALOG = __CATALOG__;
const STARTS = __STARTS__;
const EXAMPLES = __EXAMPLES__;
const LOOM = __LOOM__;
// A static copy (weaverkit view) has no server: it shows Sources only.
const STATIC = __STATIC__;
const ROUTE = __ROUTE__;
const RECIPES_KEY = "braidworks.recipes";  // also read by the older graph builder

const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;
const shown = x => (x !== null && typeof x === "object" ? JSON.stringify(x) : String(x));
const X = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18"/></svg>`;

const FIELDS = CATALOG.map(([type_id, description, sources, inputs, consumers]) => ({ type_id, description, sources, inputs, consumers }));
const BY_ID = Object.fromEntries(FIELDS.map(f => [f.type_id, f]));
const KEYDOM = Object.fromEntries(LOOM.keys.map(k => [k[0], k[1]]));
const WEAVER = LOOM.weavers;  // id -> {label, title, license, backends, dom}
const dye = d => `var(--${d || "other"})`;
const srcDom = id => (WEAVER[id] || {}).dom || "other";
const srcLabel = id => (WEAVER[id] || {}).label || id;
const fieldDom = f => KEYDOM[f.type_id] || (f.sources.length ? srcDom(f.sources[0]) : "other");

const state = { have: STARTS[0] || "", want: [], table: null, params: {}, paramCaps: [], routeOk: false, running: false,
  filter: null, decisions: {}, token: null, exports: null, open: {}, allGroups: false, path: null, traverse: [] };

// ======================= local data (#448) =======================
const MB = n => n ? (n >= 1e9 ? (n / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(n / 1e6)) + " MB") : "?";
async function loadLocalData() {
  if (STATIC) return;
  const r = await fetch("/api/local-data").catch(() => null);
  if (!r || !r.ok) return;
  const listing = await r.json(), rows = listing.datasets || [];
  const box = $("#localdata"); box.hidden = !rows.length;
  const ready = rows.filter(d => d.state === "ready").length;
  $("#ldsum").textContent = `· ${ready} of ${rows.length} ready`;
  $("#ldrows").innerHTML = rows.map(d => {
    const id = `${d.source}/${d.dataset}`;
    const state = d.state === "ready" ? `ready · ${esc(d.release)}${d.built_at ? " · built " + esc(d.built_at.slice(0, 10)) : ""}` : d.state === "invalid" ? "built by an older version" : "not set up";
    const action = d.bundled ? `<span class="note">ships with the package</span>`
      : !d.can_set_up ? `<span class="note">needs your own file: <code>${esc(d.command)}</code></span>`
      : !listing.setup_allowed ? `<span class="note">on the server: <code>${esc(d.command)}</code></span>`
      : `<button type="button" class="btn small" data-ldsetup="${esc(id)}">${d.state === "ready" ? "Rebuild" : "Set up"}</button>`;
    return `<tr style="border-top:1px solid var(--line)"><td style="padding:8px 6px"><strong>${esc(id)}</strong><div class="note">${esc(d.description)}</div></td><td style="padding:8px 6px">${state}</td><td style="padding:8px 6px; text-align:right">${action}</td></tr><tr hidden data-ldpanel="${esc(id)}"><td colspan="3" style="padding:0 6px 10px"></td></tr>`;
  }).join("");
  state.localData = Object.fromEntries(rows.map(d => [`${d.source}/${d.dataset}`, d]));
}
document.addEventListener("click", async e => {
  const open = e.target.closest("[data-ldsetup]");
  if (open) {
    const id = open.dataset.ldsetup, d = state.localData[id];
    const panel = document.querySelector(`[data-ldpanel="${CSS.escape(id)}"]`); panel.hidden = false;
    panel.firstElementChild.innerHTML = `<div class="card" style="padding:10px 12px; display:grid; gap:8px">
      <span>Downloads about <strong>${MB(d.download_bytes)}</strong> and builds about <strong>${MB(d.built_bytes)}</strong> here. Licence: <strong>${esc(d.licence)}</strong>.</span>
      ${d.licence_acceptance ? `<label><input type="checkbox" data-ldaccept> I accept the ${esc(d.licence)} licence (recorded with the data)</label>` : ""}
      <span><button type="button" class="btn small" data-ldgo="${esc(id)}">Download and build</button> <button type="button" class="btn small" data-ldcancel="${esc(id)}">Cancel</button></span>
      <span class="note" aria-live="polite" data-ldprogress></span></div>`;
    return;
  }
  const cancel = e.target.closest("[data-ldcancel]");
  if (cancel) { document.querySelector(`[data-ldpanel="${CSS.escape(cancel.dataset.ldcancel)}"]`).hidden = true; return; }
  const go = e.target.closest("[data-ldgo]");
  if (!go) return;
  const id = go.dataset.ldgo, d = state.localData[id], panel = go.closest("td"), progress = panel.querySelector("[data-ldprogress]");
  const accept = panel.querySelector("[data-ldaccept]");
  if (d.licence_acceptance && !(accept && accept.checked)) { progress.textContent = "Tick the licence box first."; return; }
  go.disabled = true; progress.textContent = "Starting…";
  const r = await fetch("/api/local-data/setup", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ source: d.source, dataset: d.dataset, accept_licence: !!(accept && accept.checked) }) });
  const started = await r.json().catch(() => ({}));
  if (!r.ok) { progress.textContent = started.error || "Could not start."; go.disabled = false; return; }
  for (;;) {
    await new Promise(res => setTimeout(res, 1000));
    const s = await (await fetch(`/api/local-data/job?id=${encodeURIComponent(started.job)}`)).json();
    const last = (s.events || []).slice(-1)[0];
    if (s.state === "running") { progress.textContent = last ? `${last.stage}: ${last.name}${last.total ? ` (${Math.round(100 * last.done / last.total)}%)` : ""}` : "Working…"; continue; }
    progress.textContent = s.state === "done" ? `Ready: release ${s.status.release}.` : `Failed: ${s.error}`;
    go.disabled = false;
    if (s.state === "done") loadLocalData();
    break;
  }
});

// ======================= published sources (#488) =======================
async function loadSources() {
  if (STATIC) return;
  const r = await fetch("/api/sources").catch(() => null);
  if (!r || !r.ok) return;
  const listing = await r.json(), rows = listing.sources || [];
  $("#srcmanage").hidden = !rows.length;
  $("#smsum").textContent = `· ${rows.filter(s => s.version).length} of ${rows.length} installed`;
  $("#smrows").innerHTML = rows.map(s => {
    const state = s.version ? `installed ${esc(s.version)}` : "not installed";
    const kind = s.core ? "core" : "add-on";
    const cmd = `braidworks sources ${s.version ? "remove" : "add"} ${s.name}${!s.version && s.needs_acceptance ? " --accept-licence" : ""}`;
    const action = !listing.manage_allowed ? `<span class="note">on the server: <code>${esc(cmd)}</code></span>`
      : `<button type="button" class="btn small" data-smgo="${esc(s.name)}" data-smact="${s.version ? "remove" : "add"}">${s.version ? "Remove" : "Add"}</button>`;
    const accept = !s.version && s.needs_acceptance && listing.manage_allowed
      ? `<label class="note" style="display:block"><input type="checkbox" data-smaccept="${esc(s.name)}"> I accept the ${esc(s.licence)} licence</label>` : "";
    return `<tr style="border-top:1px solid var(--line)"><td style="padding:8px 6px"><strong>${esc(s.name)}</strong> <span class="note">${kind}</span><div class="note">${esc(s.title)}</div><div class="note">${esc(s.terms)}</div></td><td style="padding:8px 6px">${state}</td><td style="padding:8px 6px; text-align:right">${action}${accept}<div class="note" aria-live="polite" data-smnote="${esc(s.name)}"></div></td></tr>`;
  }).join("");
}
document.addEventListener("click", async e => {
  const go = e.target.closest("[data-smgo]");
  if (!go) return;
  const name = go.dataset.smgo, act = go.dataset.smact;
  const note = document.querySelector(`[data-smnote="${CSS.escape(name)}"]`);
  const accept = document.querySelector(`[data-smaccept="${CSS.escape(name)}"]`);
  go.disabled = true; note.textContent = act === "add" ? "Installing…" : "Removing…";
  const r = await fetch(`/api/sources/${act}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ name, accept_licence: !!(accept && accept.checked) }) });
  const done = await r.json().catch(() => ({}));
  if (!r.ok) { note.textContent = done.needs_acceptance ? "Tick the licence box first." : (done.error || "Failed."); go.disabled = false; return; }
  note.textContent = `${done.state}${done.warning ? ". " + done.warning : ""}. Reloading…`;
  setTimeout(() => location.reload(), 1200);  // the page lists the installed sources
});

// ======================= views =======================
const VIEWS = { "/": "lookup", "/sources": "sources", "/explore": "sources", "/saved": "saved" };
function show(view, push) {
  for (const v of ["lookup", "sources", "saved"]) $("#view-" + v).hidden = v !== view;
  document.querySelectorAll(".nav a").forEach(a => { if (a.dataset.view === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  if (push && !STATIC) history.pushState({ view }, "", view === "lookup" ? "/" : "/" + view);
  if (view === "sources") { renderLoom(); loadSources(); loadLocalData(); }
  if (view === "saved") renderGallery();
  document.title = view === "lookup" ? "Braidworks" : `Braidworks · ${view[0].toUpperCase() + view.slice(1)}`;
}
document.addEventListener("click", e => {
  const a = e.target.closest("a[data-view]");
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey) return;
  e.preventDefault(); if (STATIC) return;
  show(a.dataset.view, true); window.scrollTo({ top: 0 });
});
addEventListener("popstate", () => show(VIEWS[location.pathname] || "lookup", false));

// ======================= look up: inputs =======================
function ids() { return $("#ids").value.split(/[\n\r,;]+/).map(s => s.trim()).filter(Boolean); }
function startTypes() { return state.table ? Object.values(state.table.picks).filter(Boolean) : [state.have]; }
// Passes from the start types to every type, over the catalogue's producer inputs.
function hops(starts) {
  const h = {}; starts.forEach(s => { h[s] = 0; });
  let grew = true;
  while (grew) { grew = false;
    for (const f of FIELDS) { const best = Math.min(...f.inputs.map(i => i in h ? h[i] : Infinity));
      if (best !== Infinity && !(f.type_id in h && h[f.type_id] <= best + 1)) { h[f.type_id] = best + 1; grew = true; } } }
  return h;
}
function renderTokens() {
  if (state.table) {
    $("#idcount").textContent = plural(state.table.rows, "table row");
    $("#idpreview").textContent = state.table.name;
  } else {
    const list = ids();
    $("#idcount").textContent = plural(list.length, "ID");
    $("#idpreview").textContent = list.length ? list.slice(0, 4).join(", ") + (list.length > 4 ? ", …" : "") : "paste or upload";
  }
  $("#as-word").textContent = state.table ? "with types from" : "as";
  $("#tok-type").textContent = state.table ? "the chosen columns" : (state.have || "choose a type");
  $("#tok-type").disabled = !!state.table;
  $("#through").innerHTML = state.traverse.map(token => { const r = FANS[token]; if (!r) return "";
    return `<span class="chip"><span class="dye" style="background:${dye(r.dom)}"></span>${esc(r.rel || r.cap)} <span class="muted" style="font-size:12px">${esc(srcLabel(r.w))}</span><button type="button" aria-label="Stop following ${esc(r.rel || r.cap)}" data-unthrough="${esc(token)}">${X}</button></span>`; }).join("");
  $("#tok-through").innerHTML = state.traverse.length ? "+ Follow another list" : `+ Follow a list <span class="note">optional</span>`;
  $("#chosen").innerHTML = state.want.map(t => { const f = BY_ID[t];
    return `<span class="chip"><span class="dye" style="background:${dye(f ? fieldDom(f) : "other")}"></span>${esc(t)}<button type="button" aria-label="Remove ${esc(t)}" data-remove="${esc(t)}">${X}</button></span>`; }).join("");
}
function renderTypes() {
  const q = $("#typeq").value.trim().toLowerCase();
  const others = FIELDS.filter(f => f.consumers > 0 && !STARTS.includes(f.type_id)).sort((a, b) => b.consumers - a.consumers || a.type_id.localeCompare(b.type_id));
  const all = [...STARTS.map(t => BY_ID[t] || { type_id: t, description: "" }), ...others]
    .filter(f => !q || (f.type_id + " " + f.description).toLowerCase().includes(q));
  const shown = q ? all : all.slice(0, Math.max(STARTS.length, 6));
  $("#types").innerHTML = shown.map(f => `<button type="button" class="typeopt" role="radio" aria-checked="${state.have === f.type_id}" data-type="${esc(f.type_id)}"><span class="dye" style="background:${dye(KEYDOM[f.type_id] || "other")}"></span><span class="tid">${esc(f.type_id)}</span><span class="desc">${esc(f.description || "")}</span></button>`).join("")
    + (!q && all.length > shown.length ? `<div class="empty note">Search to see all ${all.length} types.</div>` : "")
    + (!all.length ? `<div class="empty">No type matches.</div>` : "");
}
// Types a query works from: its inputs, plus the members of every list it follows.
function workingTypes() {
  const out = [...startTypes()];
  for (const token of state.traverse) { const r = FANS[token]; if (r) r.outs.forEach(i => out.push(LOOM.keys[i][0])); }
  return [...new Set(out)];
}
function renderMatches() {
  const q = $("#q").value.trim().toLowerCase(), h = hops(workingTypes()), starts = new Set(startTypes());
  const hits = FIELDS.filter(f => !starts.has(f.type_id) && (!q || (f.type_id + " " + f.description + " " + f.sources.map(srcLabel).join(" ")).toLowerCase().includes(q)));
  const groups = new Map();
  for (const f of hits) { const src = f.sources[0] || "other"; if (!groups.has(src)) groups.set(src, []); groups.get(src).push(f); }
  const order = [...groups.entries()].map(([src, fs]) => {
    fs.sort((a, b) => ((a.type_id in h) ? 0 : 1) - ((b.type_id in h) ? 0 : 1) || (h[a.type_id] || 0) - (h[b.type_id] || 0) || a.type_id.localeCompare(b.type_id));
    const near = Math.min(...fs.map(f => f.type_id in h ? h[f.type_id] : 99));
    return { src, fs, near };
  }).sort((a, b) => a.near - b.near || b.fs.length - a.fs.length);
  const limit = state.allGroups ? order.length : 4;
  $("#fieldsummary").textContent = `${hits.length} of ${FIELDS.length} fields${q ? ` match “${$("#q").value.trim()}”` : ""}`;
  $("#fieldscope").textContent = plural(groups.size, "source");
  $("#matches").innerHTML = order.slice(0, limit).map(({ src, fs }) => {
    const open = state.open[src], list = open ? fs : fs.slice(0, 4);
    return `<div class="group"><div class="ghead"><span class="dye" style="background:${dye(srcDom(src))}"></span><b>${esc(srcLabel(src))}</b><span class="muted">${plural(fs.length, "field")}</span></div>`
      + list.map(f => { const ok = f.type_id in h, on = state.want.includes(f.type_id);
        const tag = ok ? plural(h[f.type_id], "step") : `no route from ${esc(workingTypes().join(", "))}`;
        return `<label class="match${ok ? "" : " off"}"><input type="checkbox" data-field="${esc(f.type_id)}" ${on ? "checked" : ""} ${ok ? "" : "disabled"}><span style="min-width:0"><span class="tid">${esc(f.type_id)}</span><span class="desc" title="${esc(f.description || "")}">${esc(f.description || "")}</span></span><span class="tag">${tag}</span></label>`; }).join("")
      + (fs.length > 4 ? `<button type="button" class="morebtn" data-more-src="${esc(src)}">${open ? "Show fewer" : `Show ${fs.length - 4} more`}</button>` : "") + `</div>`;
  }).join("") + (order.length > limit ? `<div class="group" style="padding:8px 12px"><button type="button" class="btn small" id="allgroups">Show ${plural(order.length - limit, "more source")}</button></div>` : "")
    + (!hits.length ? `<div class="empty">No field matches. Try other words, or look through Sources.</div>` : "");
}

// ======================= pop-up cards =======================
const POPS = { "tok-ids": "pop-ids", "tok-type": "pop-type", "tok-through": "pop-through", "tok-add": "pop-fields" };
function closePops() { for (const [tok, pop] of Object.entries(POPS)) { $("#" + pop).hidden = true; $("#" + tok).setAttribute("aria-expanded", "false"); } }
function openPop(tok) {
  const pop = POPS[tok], was = !$("#" + pop).hidden; closePops(); if (was) return;
  $("#" + pop).hidden = false; $("#" + tok).setAttribute("aria-expanded", "true");
  if (pop === "pop-fields") { renderMatches(); $("#q").focus(); }
  if (pop === "pop-type") { renderTypes(); $("#typeq").focus(); }
  if (pop === "pop-through") renderThroughs();
  if (pop === "pop-ids") $("#ids").focus();
}
for (const tok of Object.keys(POPS)) $("#" + tok).addEventListener("click", () => openPop(tok));
document.addEventListener("click", e => {
  if (e.target.closest("[data-close]")) { closePops(); return; }
  if (!e.target.closest(".pop") && !e.target.closest(".tok") && !e.target.closest("[data-remove]") && !e.target.closest("[data-unthrough]")) closePops();
  if (!e.target.closest("#adv")) $("#adv").open = false;
});
document.addEventListener("keydown", e => { if (e.key === "Escape") { closePops(); $("#adv").open = false; } });

// ======================= route =======================
let planSeq = 0;
async function plan() {
  const seq = ++planSeq;
  state.routeOk = false; state.paramCaps = []; state.path = null;
  if (!(state.want.length || state.traverse.length) || !startTypes().length) { renderRoute(); renderRun(); return; }
  try {
    const r = await (await fetch("/api/plan", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ from_types: startTypes(), to_types: state.want, traverse: state.traverse, policy: $("#a-policy").value }) })).json();
    if (seq !== planSeq) return;
    state.routeOk = !!r.ok; state.path = r.ok ? r.path : null;
    state.paramCaps = r.ok ? (r.parameter_capabilities || []) : [];
    $("#problem").textContent = r.ok ? "" : r.error;
  } catch (e) { $("#problem").textContent = "Could not reach the server: " + e.message; }
  renderRoute(); renderOptions(); renderRun();
}
// A woven cell: warp down the middle, an optional weft across, a ring or square on top.
function weave(c, r, opts) {
  const { warp = "var(--warp)", warpW = 2, warpPart = "full", weft = null, weftPart = null, weftW = 2, halo = "var(--panel)", mark = "", over = (c + r) % 2 === 0 } = opts;
  const hp = { full: "center/100%", left: "left center/50%", right: "right center/50%" }, vp = { full: "center/", top: "center top/", bottom: "center bottom/" };
  const vh = warpPart === "full" ? "100%" : "50%";
  const V = `linear-gradient(${warp},${warp}) ${vp[warpPart]}${warpW}px ${vh} no-repeat`, Vh = `linear-gradient(${halo},${halo}) ${vp[warpPart]}${warpW + 4}px ${vh} no-repeat`;
  if (!weft || !weftPart) return { bg: V, mark };
  const H = `linear-gradient(${weft},${weft}) ${hp[weftPart]} ${weftW}px no-repeat`, Hh = `linear-gradient(${halo},${halo}) ${hp[weftPart]} ${weftW + 4}px no-repeat`;
  return { bg: over ? [H, Hh, V].join(",") : [V, Vh, H].join(","), mark };
}
const part = (i, lo, hi) => lo === hi ? null : i === lo ? "right" : i === hi ? "left" : (i > lo && i < hi ? "full" : null);
function markHTML(kind, color, fan) { return kind ? `<span class="${kind === "in" ? "ring" : "sq" + (fan ? " fan" : "")}" style="color:${color}"></span>` : ""; }
function renderRoute() {
  const path = state.path, box = $("#routeloom");
  if (!path && state.routeOk && state.traverse.length) {
    $("#routehead").textContent = `${plural(state.traverse.length, "list")} followed, then your fields for every member`;
    box.innerHTML = `<div style="display:grid; gap:6px">` + state.traverse.map((token, n) => { const r = FANS[token];
      return `<div class="step"><span class="muted" style="width:18px; font-size:12px">${n + 1}.</span><span class="dye" style="background:${dye(r.dom)}"></span><b style="font-weight:600">For each ${esc(r.rel || r.cap)}</b><span class="c mono muted" style="font-size:12px">${esc(srcLabel(r.w))} · ${esc(r.cap)} → ${esc(r.outs.map(i => LOOM.keys[i][0]).join(", "))}</span></div>`; }).join("")
      + (state.want.length ? `<div class="step"><span class="muted" style="width:18px; font-size:12px">${state.traverse.length + 1}.</span><span class="note">then ${esc(state.want.join(", "))}, planned from each member</span></div>` : "") + `</div>`;
    return;
  }
  if (!path) { box.innerHTML = ""; $("#routehead").textContent = state.want.length ? (state.routeOk ? "" : "Checking the route…") : "Choose IDs, their type and a field."; if ($("#problem").textContent) $("#routehead").textContent = "No route."; return; }
  const ops = (path.nodes || []).filter(n => n.kind === "op");
  const waveOf = {}; (path.waves || []).forEach((w, wi) => w.forEach(si => { waveOf["op:" + si] = wi; }));
  ops.sort((a, b) => (waveOf[a.id] || 0) - (waveOf[b.id] || 0));
  const keys = []; const add = k => { if (!keys.includes(k)) keys.push(k); };
  (path.from_types || []).forEach(add); ops.forEach(o => { o.input_types.forEach(add); o.output_types.forEach(add); });
  $("#routehead").textContent = `${plural(ops.length, "step")} · ${plural(new Set(ops.map(o => o.weaver)).size, "source")}`;
  if (!ops.length) { box.innerHTML = `<span class="note">Your input already holds these fields.</span>`; return; }
  const cols = `minmax(210px, auto) repeat(${keys.length}, 34px)`;
  let html = `<div style="display:grid; grid-template-columns:${cols}; width:max-content"><span></span>`
    + keys.map(k => `<span class="mono" title="${esc(k)}" style="writing-mode:vertical-rl; transform:rotate(180deg); font-size:11.5px; height:200px; overflow:hidden; padding:4px 0; justify-self:center; color:var(--muted)">${esc(k)}</span>`).join("");
  ops.forEach((o, r) => {
    const d = dye(srcDom(o.weaver)), touched = [...o.input_types, ...o.output_types].map(k => keys.indexOf(k)), lo = Math.min(...touched), hi = Math.max(...touched);
    html += `<span style="display:flex; align-items:center; gap:8px; height:28px; font-size:13px"><span class="n muted" style="width:16px">${r + 1}</span><span class="dye" style="background:${d}"></span><b style="font-weight:600">${esc(srcLabel(o.weaver))}</b><span class="mono muted" style="font-size:12px">${esc(o.capability)}</span></span>`;
    keys.forEach((k, c) => { const isIn = o.input_types.includes(k), isOut = o.output_types.includes(k);
      const w = weave(c, r, { weft: d, weftPart: part(c, lo, hi), weftW: 3, mark: markHTML(isOut ? "out" : isIn ? "in" : "", d, (o.set_outputs || []).includes(k)) });
      html += `<span class="wv" style="height:28px; background:${w.bg}">${w.mark}</span>`; });
  });
  box.innerHTML = html + `</div>`;
}
function renderOptions() {
  const fields = [];
  for (const cap of state.paramCaps) for (const p of cap.parameters) {
    const id = `p-${cap.capability}-${p.name}`, value = (state.params[cap.capability] || {})[p.name] ?? "";
    const control = p.enum && p.enum.length ? `<select id="${esc(id)}" data-cap="${esc(cap.capability)}" data-param="${esc(p.name)}"><option value="">Default${p.default !== null && p.default !== undefined ? ` (${esc(p.default)})` : ""}</option>${p.enum.map(v => `<option ${String(value) === String(v) ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>`
      : `<input type="text" id="${esc(id)}" data-cap="${esc(cap.capability)}" data-param="${esc(p.name)}" value="${esc(value)}" placeholder="${p.default !== null && p.default !== undefined ? "default " + esc(p.default) : "optional"}">`;
    fields.push(`<label for="${esc(id)}">${esc(p.name)} <span class="note">${esc(srcLabel(cap.weaver))} · ${esc(cap.capability)}</span>${control}<span class="note">${esc(p.description || "")}</span></label>`);
  }
  $("#options").innerHTML = fields.join("");
  $("#optionsbox").hidden = !fields.length;
  const set = state.paramCaps.reduce((n, c) => n + c.parameters.filter(p => String((state.params[c.capability] || {})[p.name] ?? "").trim() !== "").length, 0);
  $("#optionshead").textContent = `Options for this route (${fields.length}${set ? `, ${set} set` : ""})`;
}
function renderRun() {
  const n = state.table ? state.table.rows : ids().length, k = state.want.length, btn = $("#run");
  btn.textContent = state.running ? "Running…" : k && n ? `Get ${plural(k, "field")} for ${plural(n, state.table ? "row" : "ID")}` : "Get fields";
  btn.disabled = state.running || !(k && n && state.routeOk);
  if (!state.running && !state.result && !state.failed) $("#progress").textContent = !n ? "Paste IDs to start." : !k ? "Add at least one field to return." : state.routeOk ? "Ready." : ($("#problem").textContent ? "" : "Checking the route…");
}

// ======================= results =======================
function sizeText(s) { return s.complete ? `${s.shown}` : s.total === null ? `${s.shown}+` : `${s.shown} of ${s.total}`; }
function cell(value, size, key) {
  if (value === null || value === undefined) return `<td class="absent">—</td>`;
  if (Array.isArray(value)) {
    const first = value.slice(0, 5).map(valHTML).join(""), rest = value.length - 5;
    return `<td><div class="vals${value.some(x => / /.test(shown(x))) ? " prose" : ""}">${first}${rest > 0 ? `<button type="button" class="more" data-more="${esc(key)}">+${rest} more</button>` : ""}</div><span class="size">${size ? sizeText(size) : value.length} in total</span></td>`;
  }
  if (typeof value === "object") return `<td><code>${esc(JSON.stringify(value))}</code></td>`;
  return `<td>${esc(value)}</td>`;
}
// With "IDs as CURIEs" ticked, identifier columns show their standard prefix (the
// server sends each column's prefix); a value that already has it is left alone.
function asCurie(type, value) {
  const prefix = state.curies && (state.prefixes || {})[type];
  if (!prefix || value === null || value === undefined) return value;
  const one = x => (typeof x === "string" || typeof x === "number") && String(x) !== "" && !String(x).toLowerCase().startsWith(prefix.toLowerCase() + ":") ? `${prefix}:${x}` : x;
  return Array.isArray(value) ? value.map(one) : one(value);
}
function valHTML(x) { const t = shown(x); return / /.test(t) ? `<span>${esc(t)}</span>` : `<code>${esc(t)}</code>`; }
function whyMissing(reasons) {
  if (!reasons) return "";
  const grouped = {};
  for (const [field, reason] of Object.entries(reasons)) (grouped[reason] = grouped[reason] || []).push(field);
  return Object.entries(grouped).map(([reason, fields]) => `<div class="why">${esc(fields.join(", "))}: ${esc(reason)}</div>`).join("");
}
const STATUS_LABELS = { resolved: "resolved", review: "need review", unresolved: "unresolved", error: "errors" };
function reviewFor(table, row) { return (table.review || []).find(item => item.input === row.input && item.row === row.row); }
function reviewCells(item, span) {
  const chosen = state.decisions[item.key];
  const pressed = (action, index) => chosen && chosen.action === action && (index === undefined || chosen.candidate_index === index);
  const cands = item.candidates.map(c => `<div class="cand"><button type="button" class="choose" aria-pressed="${pressed("select", c.index)}" data-key="${esc(item.key)}" data-action="select" data-index="${c.index}">Choose</button>${Object.entries(c.values).map(([t, v]) => `<code>${esc(t)}</code> ${esc(Array.isArray(v) ? v.join("; ") : v)}`).join(" · ")} <span class="conf">confidence ${Number(c.confidence).toFixed(2)}</span></div>`).join("");
  const accept = item.ambiguous ? "" : `<button type="button" class="choose" aria-pressed="${pressed("accept")}" data-key="${esc(item.key)}" data-action="accept">Accept</button>`;
  const why = item.ambiguous ? `${esc(item.step)} found ${item.candidates.length} possible matches. Choose one, or reject the row.` : `${esc(item.step)} flagged this match for a check. Accept it, or reject the row.`;
  const notes = item.warnings.length ? `<span class="note">${item.warnings.map(esc).join(" · ")}</span>` : "";
  return `<td colspan="${span}"><div class="review"><span>${why}</span>${notes}${cands}<div class="cand">${accept}<button type="button" class="choose" aria-pressed="${pressed("reject")}" data-key="${esc(item.key)}" data-action="reject">Reject</button></div></div></td>`;
}
function renderResults(table) {
  state.result = table; $("#results").hidden = false;
  const counts = { resolved: 0, review: 0, unresolved: 0, error: 0 };
  table.rows.forEach(row => { counts[row.status] = (counts[row.status] || 0) + 1; });
  $("#counts").innerHTML = `<span class="muted" style="font-size:13.5px; margin-right:4px">${plural(table.rows.length, "row")}</span>` + Object.entries(STATUS_LABELS).filter(([s]) => counts[s]).map(([status, label]) =>
    `<button type="button" class="pill" aria-pressed="${state.filter === status}" data-filter="${status}">${counts[status]} ${label}</button>`).join("");
  const parent = table.columns.includes("parent");
  const head = `<thead><tr><th>Input</th>${parent ? "<th>From</th>" : ""}<th>Status</th>${table.want.map(t => `<th><code>${esc(t)}</code></th>`).join("")}<th>Missing</th><th title="Which backend of each source answered this row (local copy or api), and why it fell back">Answered by</th></tr></thead>`;
  const body = table.rows.map((row, i) => {
    if (state.filter && row.status !== state.filter) return "";
    const matched = row.matched ? `<div class="matched" title="What this input was matched to">${esc(Object.entries(row.matched).map(([k, v]) => `${k.split(".").pop()}: ${Array.isArray(v) ? v.join("; ") : v}`).join(" · "))}</div>` : "";
    const lead = `<td class="input">${esc(row.input)}${matched}</td>${parent ? `<td class="mono">${esc(row.parent || "")}</td>` : ""}<td><span class="status s-${esc(row.status)}">${esc(row.status === "review" ? "needs review" : row.status)}</span></td>`;
    const item = row.status === "review" ? reviewFor(table, row) : null;
    if (item) return `<tr class="review-row">${lead}${reviewCells(item, table.want.length + 2)}</tr>`;
    return `<tr>${lead}${table.want.map(t => cell(asCurie(t, row[t]), (table.sizes[i] || {})[t], i + ":" + t)).join("")}<td class="missing">${esc((row.missing || []).join(", "))}${whyMissing(row.why_missing)}</td><td class="mono" style="font-size:12px">${esc(row.sources || "")}</td></tr>`;
  }).join("");
  $("#table").innerHTML = head + `<tbody>${body}</tbody>`;
  const refs = table.references || [];
  $("#citecard").hidden = !refs.length;
  $("#cites").innerHTML = refs.map(r => `<div class="cite"><b>${esc(r.attribution || r.weaver_id)}</b>${r.license ? `<span class="lic">${esc(r.license)}</span>` : ""}${r.citation ? (/^https?:/.test(r.citation) ? `<a href="${esc(r.citation)}" target="_blank" rel="noopener">${esc(r.citation)}</a>` : `<span>${esc(r.citation)}</span>`) : ""}${r.source_url ? `<a href="${esc(r.source_url)}" target="_blank" rel="noopener">${esc(r.source_url)}</a>` : ""}</div>`).join("");
  renderResume();
}
function tally(counts) {
  if (!counts) return "did not run for these rows";
  const parts = [], st = counts.statuses || {};
  if (st.ok) parts.push(`${st.ok} found`);
  if (st.no_match) parts.push(`${st.no_match} no match`);
  if (st.skipped) parts.push(`${st.skipped} skipped (no input)`);
  if (counts.errors) parts.push(`<span class="bad">${counts.errors} failed</span>`);
  if (counts.recovered) parts.push(`${counts.recovered} rerouted after a failure`);
  const via = Object.keys(counts.backends || {});
  return (via.length ? `via ${via.map(esc).join(", ")} · ` : "") + (parts.join(" · ") || "no rows reached this step");
}
function hop(n, source, capability, io, counts, params) {
  const opts = Object.entries(params || {}).map(([k, v]) => `${esc(k)} = ${esc(v)}`).join(", ");
  return `<div class="hop"><span class="n">${n}</span><span class="dye" style="background:${dye(srcDom(source))}"></span><b style="font-weight:600">${esc(srcLabel(source))}</b><code class="muted">${esc(capability)}</code>${io ? `<span class="tally mono" style="font-size:12px">${io}</span>` : ""}<span class="tally">${tally(counts)}${opts ? ` · options: ${opts}` : ""}</span></div>`;
}
function renderRouteCard(done) {
  const outcomes = done.step_outcomes || {}, params = done.effective_params || {}, routes = done.planned_routes || [], blocks = [];
  routes.forEach(route => {
    const head = routes.length > 1 ? `<span class="note">Rows starting from ${esc(route.from_types.join(", "))}</span>` : "";
    blocks.push(head + route.steps.map((step, i) => hop(i + 1, step.weaver_id, step.capability_id,
      `${step.input_types.map(esc).join(", ")} → ${step.output_types.map(esc).join(", ")}`, outcomes[step.capability_id], params[step.capability_id])).join(""));
  });
  if (!routes.length && (done.traverse || []).length) blocks.push(done.traverse.map((cid, i) => hop(i + 1, "for each", cid, "", outcomes[cid], params[cid])).join(""));
  $("#routecard").hidden = !blocks.length;
  $("#route").innerHTML = blocks.join("");
}
function renderResume() {
  const paused = (state.result && state.result.review || []).length, decided = Object.keys(state.decisions).length;
  $("#resumebar").hidden = !paused;
  $("#resumetext").textContent = decided ? `${decided} of ${plural(paused, "paused row")} decided. Resume to finish ${decided === 1 ? "it" : "them"}; undecided rows stay paused.` : `${plural(paused, "row")} paused for your choice.`;
  $("#resume").disabled = !decided || state.running;
}
function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
// The run's report: one self-contained HTML file, built by the server.
async function downloadReport() {
  const r = await fetch("/api/report", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ token: state.exportToken }) });
  if (!r.ok) { const e = await r.json().catch(() => ({})); $("#progress").textContent = e.error || "Report failed."; return; }
  saveBlob(await r.blob(), "report.html");
}
// One file downloads as itself; several come as one .zip (the server builds both).
async function download() {
  const fmt = $("#exfmt").value, include = [...document.querySelectorAll(".expart:checked")].map(x => x.value);
  const curies = !!state.curies, crate = $("#excrate").checked;
  if (crate && fmt === "json") { $("#progress").textContent = "An RO-Crate holds CSV, TSV or Excel files; pick one of those."; return; }
  if (fmt === "json" && !curies && !crate) { if (state.exports) saveBlob(new Blob([state.exports.json], { type: "application/json;charset=utf-8" }), "results.json"); return; }
  if (fmt !== "json" && !include.length) { $("#progress").textContent = "Tick at least one part to download."; return; }
  const r = await fetch("/api/export", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ token: state.exportToken, fmt, include, curies, crate }) });
  if (!r.ok) { const e = await r.json().catch(() => ({})); $("#progress").textContent = e.error || "Download failed."; return; }
  const name = (/filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "") || [, "results"])[1];
  saveBlob(await r.blob(), name);
}
document.addEventListener("change", e => { if (e.target.id === "excurie") { state.curies = e.target.checked; if (state.result) renderResults(state.result); } });
document.addEventListener("change", e => { if (e.target.id === "exfmt") document.querySelectorAll(".expart").forEach(x => { x.disabled = e.target.value === "json"; }); });
function showOutcome(done) {
  state.exports = done.exports; state.prefixes = done.prefixes || {}; state.exportToken = done.export_token || null; state.token = done.review_token || null; state.decisions = {};
  if (done.run) state.saved = { run_id: done.run.run_id, persistence: (state.saved && state.saved.run_id === done.run.run_id) ? state.saved.persistence : { ...requestBody().persistence, run_id: done.run.run_id } };
  else state.saved = null;
  renderRouteCard(done); renderResults(done.table);
  $("#progress").textContent = done.table.summary;
}
async function resume() {
  state.running = true; renderRun(); renderResume();
  const progress = $("#progress"); progress.classList.remove("error"); progress.textContent = "Resuming the paused rows…";
  try {
    const decisions = Object.values(state.decisions).map(d => ({ version: 1, entity_key: d.key, action: d.action, candidate_index: d.candidate_index ?? null }));
    if (!state.saved && !state.token) throw new Error("this result has no paused rows to resume");
    const [endpoint, payload] = state.saved ? ["/api/resume", { run_id: state.saved.run_id, persistence: state.saved.persistence, decisions }]
      : ["/api/review", { token: state.token, decisions }];
    const r = await (await fetch(endpoint, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload) })).json();
    if (!r.ok) throw new Error(r.error);
    showOutcome(r);
  } catch (e) { state.failed = true; progress.classList.add("error"); progress.textContent = "Resume failed: " + e.message; }
  finally { state.running = false; renderRun(); renderResume(); }
}
function persistence() {
  const v = id => $("#" + id).value.trim();
  if (!(v("a-cache") || v("a-rundb"))) return undefined;
  return { version: 1, cache_db: v("a-cache") || null, run_db: v("a-rundb") || null, run_id: v("a-rundb") && v("a-runid") || null, lease_seconds: Number(v("a-lease") || 60) };
}
function requestBody() {
  const params = {};
  for (const [cap, values] of Object.entries(state.params)) {
    const kept = Object.fromEntries(Object.entries(values).filter(([, v]) => String(v).trim() !== ""));
    if (Object.keys(kept).length) params[cap] = kept;
  }
  const t = state.table, picks = t ? Object.fromEntries(Object.entries(t.picks).filter(([, v]) => v)) : null;
  const batch = t ? { text: t.text || "", data: t.data || null, format: t.format, sheet: t.sheet || null, columns: picks, name: t.name } : { text: ids().join("\n"), format: "lines", input_type: state.have };
  const v = id => $("#" + id).value.trim(), body = { have: {}, want: state.want, batch, params,
    policy: v("a-policy"), review_policy: v("a-review"), confidence_threshold: Number(v("a-conf") || 0),
    expand: v("a-expand"), k: Number(v("a-k") || 3), max_expansion: Number(v("a-max") || 10000) };
  // Following a list means every member, unless the settings ask for the first few.
  if (state.traverse.length) { body.traverse = state.traverse.slice(); if (body.expand === "top") body.expand = "all"; }
  const p = persistence(); if (p) body.persistence = p;
  return body;
}
async function run() {
  closePops();
  state.running = true; state.result = null; state.failed = false; renderRun();
  const progress = $("#progress"); progress.classList.remove("error"); progress.textContent = "Planning and starting…";
  try {
    const response = await fetch("/api/run/stream", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(requestBody()) });
    if (!response.ok) throw new Error(`the server rejected the request (${response.status})`);
    const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = "", done = null;
    while (!done) {
      const chunk = await reader.read();
      buffer = (buffer + decoder.decode(chunk.value || new Uint8Array(), { stream: !chunk.done })).replace(/\r\n/g, "\n");
      let at;
      while ((at = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, at); buffer = buffer.slice(at + 2);
        const data = frame.split("\n").filter(l => l.startsWith("data:")).map(l => l.slice(5).trim()).join("\n");
        if (!data) continue;
        const event = JSON.parse(data);
        if (event.event === "wave" && event.input_count) progress.textContent = `Looked up ${event.completed_inputs} of ${plural(event.input_count, "input")}…`;
        else if (event.event === "error") throw new Error(event.error);
        else if (event.event === "done") done = event;
      }
      if (chunk.done && !done) throw new Error("the run ended without a result");
    }
    if (!done.ok) throw new Error(done.error || "the run failed");
    state.filter = null; showOutcome(done);
  } catch (e) { state.failed = true; progress.classList.add("error"); progress.textContent = "Run failed: " + e.message; }
  finally { state.running = false; renderRun(); }
}

// ======================= recipes (saved queries) =======================
function loadRecipes() { try { return JSON.parse(localStorage.getItem(RECIPES_KEY) || "{}") || {}; } catch { return {}; } }
function storeRecipes(recipes) { try { localStorage.setItem(RECIPES_KEY, JSON.stringify(recipes)); return true; } catch { return false; } }
function recipeToExample(name, r) {
  if (!r || !Array.isArray(r.from) || r.from.length !== 1) return null;
  const have = r.from[0], batch = r.batch || null, text = batch && batch.text ? batch.text : (r.values || {})[have] || "";
  return { name, have: batch && batch.input_type || have, ids: String(text), want: r.want || [], traverse: r.traverse || [], params: r.params || {},
    advanced: { policy: r.policy, review_policy: r.review_policy, confidence_threshold: r.confidence_threshold, expand: r.expand, k: r.k, max_expansion: r.max_expansion }, saved: true };
}
function setAdvanced(a) {
  const set = (id, v) => { if (v !== undefined && v !== null && v !== "") $("#" + id).value = v; };
  set("a-policy", a.policy); set("a-review", a.review_policy); set("a-conf", a.confidence_threshold);
  set("a-expand", a.expand); set("a-k", a.k); set("a-max", a.max_expansion); renderChanged();
}
function loadExample(e) {
  state.table = null; $("#tablenote").hidden = $("#cleartable").hidden = true; $("#ids").disabled = false;
  $("#ids").value = e.ids; state.have = e.have; state.want = e.want.slice(); state.traverse = (e.traverse || []).slice(); state.params = JSON.parse(JSON.stringify(e.params || {}));
  setAdvanced(e.advanced || {}); $("#q").value = "";
  state.result = null; state.failed = false; $("#results").hidden = true;
  show("lookup", true); renderTokens(); plan();
  $("#progress").textContent = `Loaded “${e.name}”. Check the fields, then run.`;
  window.scrollTo({ top: 0 });
}
function saveExample(name) {
  const recipe = { version: 2, mode: "form", from: [state.have], want: state.want.slice(), values: {}, traverse: state.traverse.slice(),
    batch: { text: ids().join("\n"), format: "lines", input_type: state.have }, params: state.params,
    policy: $("#a-policy").value, review_policy: $("#a-review").value, confidence_threshold: Number($("#a-conf").value || 0),
    expand: $("#a-expand").value, k: Number($("#a-k").value || 3), max_expansion: Number($("#a-max").value || 10000) };
  const ok = storeRecipes({ ...loadRecipes(), [name]: recipe });
  $("#progress").textContent = ok ? `Saved “${name}”. Find it under Saved.` : "This browser does not allow saving queries.";
}

// ======================= settings =======================
const DEFAULTS = { "a-policy": "local_first", "a-review": "halt", "a-conf": "0", "a-expand": "top", "a-k": "3", "a-max": "10000", "a-cache": "", "a-rundb": "", "a-runid": "", "a-lease": "60" };
function renderChanged() {
  const n = Object.entries(DEFAULTS).filter(([id, v]) => $("#" + id).value.trim() !== v).length;
  $("#changed").hidden = !n; $("#changed").textContent = `${n} changed`;
}
$("#adv").addEventListener("input", renderChanged);
$("#adv").addEventListener("change", renderChanged);
$("#resetadv").addEventListener("click", () => { for (const [id, v] of Object.entries(DEFAULTS)) $("#" + id).value = v; renderChanged(); plan(); });

// ======================= look up: events =======================
$("#ids").addEventListener("input", () => { renderTokens(); renderRun(); });
$("#typeq").addEventListener("input", renderTypes);
$("#types").addEventListener("click", e => { const b = e.target.closest("[data-type]"); if (!b) return; state.have = b.dataset.type; renderTypes(); renderTokens(); plan(); });
$("#q").addEventListener("input", () => { state.open = {}; state.allGroups = false; renderMatches(); });
$("#matches").addEventListener("change", e => { const t = e.target.dataset.field; if (!t) return; state.want = e.target.checked ? [...state.want, t] : state.want.filter(x => x !== t); renderTokens(); plan(); });
$("#matches").addEventListener("click", e => {
  const m = e.target.closest("[data-more-src]"); if (m) { state.open[m.dataset.moreSrc] = !state.open[m.dataset.moreSrc]; renderMatches(); return; }
  if (e.target.id === "allgroups") { state.allGroups = true; renderMatches(); }
});
$("#chosen").addEventListener("click", e => { const b = e.target.closest("[data-remove]"); if (!b) return; state.want = state.want.filter(x => x !== b.dataset.remove); renderTokens(); if (!$("#pop-fields").hidden) renderMatches(); plan(); });
$("#throughs").addEventListener("change", e => { const t = e.target.dataset.through; if (!t) return;
  state.traverse = e.target.checked ? [...state.traverse, t] : state.traverse.filter(x => x !== t); renderTokens(); renderThroughs(); plan(); });
$("#through").addEventListener("click", e => { const b = e.target.closest("[data-unthrough]"); if (!b) return; state.traverse = state.traverse.filter(x => x !== b.dataset.unthrough); renderTokens(); if (!$("#pop-through").hidden) renderThroughs(); plan(); });
$("#options").addEventListener("input", e => { const c = e.target.dataset.cap; if (!c) return; (state.params[c] ||= {})[e.target.dataset.param] = e.target.value; });
$("#run").addEventListener("click", run);
$("#a-policy").addEventListener("change", plan);
$("#save").addEventListener("click", () => { $("#savename").hidden = $("#saveok").hidden = false; $("#save").hidden = true; $("#savename").focus(); });
function finishSave(keep = true) {
  const name = $("#savename").value.trim();
  if (keep && name) {
    if (state.table) $("#progress").textContent = "Uploaded tables are not saved as queries; paste the IDs instead.";
    else if ((state.want.length || state.traverse.length) && ids().length) saveExample(name);
    else $("#progress").textContent = "Add IDs and at least one field before saving.";
  }
  $("#savename").value = ""; $("#savename").hidden = $("#saveok").hidden = true; $("#save").hidden = false;
}
$("#saveok").addEventListener("click", () => finishSave());
$("#savename").addEventListener("keydown", e => { if (e.key === "Enter") finishSave(); if (e.key === "Escape") finishSave(false); });
$("#resume").addEventListener("click", resume);
$("#results").addEventListener("click", e => {
  const f = e.target.closest("[data-filter]");
  if (f) { state.filter = state.filter === f.dataset.filter ? null : f.dataset.filter; renderResults(state.result); return; }
  if (e.target.closest("#exgo")) { download(); return; }
  if (e.target.closest("#exreport")) { downloadReport(); return; }
  const d = e.target.closest("[data-action]");
  if (d) {
    const decision = { key: d.dataset.key, action: d.dataset.action, candidate_index: d.dataset.index !== undefined ? Number(d.dataset.index) : null };
    const same = state.decisions[decision.key];
    if (same && same.action === decision.action && same.candidate_index === decision.candidate_index) delete state.decisions[decision.key];
    else state.decisions[decision.key] = decision;
    renderResults(state.result); return;
  }
  const m = e.target.closest("[data-more]"); if (!m) return;
  const [i, t] = m.dataset.more.split(/:(.+)/), value = asCurie(t, state.result.rows[Number(i)][t]);
  m.parentElement.innerHTML = value.map(valHTML).join("");
});
// A table's sheet (Excel) and, per column, the type its values are; a header that
// already names a type is chosen for you. Columns left on "skip" are not read.
function renderTablePick() {
  const t = state.table, box = $("#tablepick");
  if (!t) { box.hidden = true; box.innerHTML = ""; return; }
  const sheet = t.sheets.find(x => x.name === t.sheet) || t.sheets[0], keys = LOOM.keys.map(k => k[0]);
  const sheetSel = t.sheets.length > 1 ? `<label>Sheet <select id="tpsheet">${t.sheets.map(x => `<option${x.name === sheet.name ? " selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>` : "";
  const cols = sheet.header.filter(Boolean).map(h => `<label class="tpcol">${esc(h)} <select data-col="${esc(h)}"><option value="">skip</option>${keys.map(k => `<option${t.picks[h] === k ? " selected" : ""}>${esc(k)}</option>`).join("")}</select></label>`).join("");
  const unsaved = Object.entries(sheet.unsaved || {}).filter(([h]) => t.picks[h]);
  const warn = unsaved.map(([h, cells]) => `<span class="note">${esc(h)}: ${plural(cells.length, "formula cell")} with no saved value (${esc(cells.slice(0, 5).join(", "))}${cells.length > 5 ? ", …" : ""}) will be read as blank. Open and save the file in Excel to keep them.</span>`).join("");
  box.innerHTML = sheetSel + `<span class="note">What does each column hold?</span>` + cols + warn; box.hidden = false;
}
function tableNote() { const t = state.table; $("#tablenote").textContent = `${t.name}${t.sheet ? ` (${t.sheet})` : ""}: ${plural(t.rows, "row")}`; }
function pickDefaults(header) {
  const keys = new Set(LOOM.keys.map(k => k[0]));
  return Object.fromEntries(header.filter(Boolean).map(h => [h, keys.has(h) ? h : ""]));
}
$("#tablepick").addEventListener("change", e => {
  const t = state.table; if (!t) return;
  if (e.target.id === "tpsheet") { const sh = t.sheets.find(x => x.name === e.target.value); t.sheet = sh.name; t.rows = sh.rows; t.picks = pickDefaults(sh.header); tableNote(); }
  else if (e.target.dataset.col) t.picks[e.target.dataset.col] = e.target.value;
  renderTablePick();
  renderTokens(); renderRun(); plan();
});
$("#file").addEventListener("change", async e => {
  const file = e.target.files[0]; if (!file) return;
  const name = file.name.toLowerCase(), format = name.endsWith(".xlsx") ? "xlsx" : name.endsWith(".csv") ? "csv" : name.endsWith(".tsv") ? "tsv" : null;
  if (!format) { $("#ids").value = await file.text(); e.target.value = ""; renderTokens(); renderRun(); plan(); return; }
  const bytes = new Uint8Array(await file.arrayBuffer());
  let bin = ""; for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  const data = btoa(bin), text = format === "xlsx" ? "" : new TextDecoder().decode(bytes);
  const reply = await fetch("/api/table/layout", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ data, fmt: format }) });
  const layout = await reply.json().catch(() => ({ ok: false, error: `Could not read ${file.name}.` }));
  if (!layout.ok) { $("#tablenote").textContent = layout.error; $("#tablenote").hidden = false; e.target.value = ""; return; }
  state.table = { name: file.name, format, text, data: format === "xlsx" ? data : null, sheets: layout.sheets, sheet: layout.sheets[0].name || null, picks: pickDefaults(layout.sheets[0].header), rows: layout.sheets[0].rows };
  tableNote();
  $("#tablenote").hidden = $("#cleartable").hidden = false; $("#ids").disabled = true;
  e.target.value = ""; renderTablePick(); renderTokens(); renderRun(); plan();
});
$("#cleartable").addEventListener("click", () => { state.table = null; $("#tablenote").hidden = $("#cleartable").hidden = true; $("#ids").disabled = false; renderTablePick(); renderTokens(); renderRun(); plan(); });

// ======================= sources: the loom =======================
const DOMAINS = [["all", "All"], ["org", "Organisms"], ["mic", "Microbiome"], ["dis", "Disease"], ["pro", "Genes & proteins"], ["str", "Structures"]];
const L = { mode: "thread", from: null, to: null, sel: null, q: "", dom: "all", fold: false, hv: null };
const KI = Object.fromEntries(LOOM.keys.map((k, i) => [k[0], i]));
const BASE = LOOM.rows.map(r => ({ id: r[0] + ":" + r[1], w: r[0], cap: r[1], dom: r[2], ins: r[3], outs: r[4], fan: r[5] }));
// The planner routes a capability when it has one input, or takes any one of several.
const ROUTABLE = LOOM.rows.map(r => r[3].length === 1 || r[6]);
// List-returning capabilities by their --for-each token. A list can only be followed
// from a capability with exactly one input (what the server's traversal accepts).
const FANS = Object.fromEntries(LOOM.rows.map((r, j) => [r, j]).filter(([r]) => r[5] && r[3].length === 1).map(([r, j]) => [r[7], { ...BASE[j], token: r[7], rel: r[8] }]));
function reachFrom(from) {
  const keyHop = {}, keyBy = {}, rowHop = {}, rowIn = {};
  const starts = (Array.isArray(from) ? from : [from]).filter(k => k in KI);
  if (!starts.length) return { keyHop, keyBy, rowHop, rowIn };
  starts.forEach(k => { keyHop[KI[k]] = 0; }); let changed = true;
  while (changed) { changed = false;
    BASE.forEach((r, j) => {
      if (!ROUTABLE[j]) return;
      const ins = r.ins.filter(i => i in keyHop); if (!ins.length) return;
      const bi = ins.reduce((a, b) => keyHop[a] <= keyHop[b] ? a : b), h = keyHop[bi] + 1;
      if (!(r.id in rowHop) || rowHop[r.id] > h) { rowHop[r.id] = h; rowIn[r.id] = bi; changed = true; }
      r.outs.forEach(o => { if (!(o in keyHop) || keyHop[o] > rowHop[r.id]) { keyHop[o] = rowHop[r.id]; keyBy[o] = r.id; changed = true; } });
    }); }
  return { keyHop, keyBy, rowHop, rowIn };
}
function routeTo(R, to) {
  const path = []; if (!(KI[to] in R.keyHop)) return path;
  let k = KI[to];
  while (R.keyBy[k] !== undefined && R.keyHop[k] > 0) { const rid = R.keyBy[k]; path.unshift({ row: rid, inKey: R.rowIn[rid], outKey: k }); k = R.rowIn[rid]; }
  return path;
}
function renderThroughs() {
  const R = reachFrom(workingTypes());
  const near = r => Math.min(...r.ins.map(i => i in R.keyHop ? R.keyHop[i] : 99));
  const fans = Object.values(FANS).map(r => ({ r, ok: r.ins.some(i => i in R.keyHop), d: near(r) }))
    .sort((a, b) => (b.ok - a.ok) || a.d - b.d || a.r.w.localeCompare(b.r.w) || a.r.cap.localeCompare(b.r.cap));
  $("#throughs").innerHTML = fans.map(({ r, ok, d }) => { const on = state.traverse.includes(r.token);
    return `<label class="thru${ok || on ? "" : " off"}"><input type="checkbox" data-through="${esc(r.token)}" ${on ? "checked" : ""} ${ok || on ? "" : "disabled"}><span class="dye" style="background:${dye(r.dom)}"></span><span class="what"><b style="font-weight:600">For each ${esc(r.rel || r.cap)}</b> <span class="mono muted" style="font-size:12px">${esc(srcLabel(r.w))} · ${esc(r.cap)}</span></span><span class="gives">${ok || on ? "gives a list of " + esc(r.outs.map(i => LOOM.keys[i][0]).join(", ")) + " · needs " + esc(r.ins.map(i => LOOM.keys[i][0]).join(" or ")) + (ok ? " · " + plural(d + 1, "step") + " away" : "") : "not reachable from " + esc(workingTypes().join(", "))}</span></label>`; }).join("")
    || `<div class="empty">None of the installed sources returns a list to follow.</div>`;
  $("#throughnote").textContent = state.traverse.length ? `Following ${plural(state.traverse.length, "list")}.` : "";
}
function loomModel() {
  const thread = L.mode === "thread", R = thread && L.from ? reachFrom(L.from) : { keyHop: {}, keyBy: {}, rowHop: {}, rowIn: {} };
  const target = L.to || (thread && L.from && L.hv && L.hv.c && !L.hv.r && KI[L.hv.c] in R.keyHop && L.hv.c !== L.from ? L.hv.c : null);
  const preview = !L.to && !!target;
  const path = thread && L.from && target && target !== L.from ? routeTo(R, target) : [];
  let view = BASE;
  if (L.fold) {
    const m = new Map();
    BASE.forEach(r => { if (!m.has(r.w)) m.set(r.w, { id: r.w + ":*", w: r.w, dom: r.dom, ins: new Set(), outs: new Set(), fan: 0, n: 0 });
      const g = m.get(r.w); r.ins.forEach(i => g.ins.add(i)); r.outs.forEach(i => g.outs.add(i)); g.fan = g.fan || r.fan; g.n++; });
    view = [...m.values()].map(g => ({ ...g, ins: [...g.ins].filter(i => !g.outs.has(i)), outs: [...g.outs], cap: plural(g.n, "capability", "capabilities") }));
  }
  const q = L.q.trim().toLowerCase();
  const rows = view.filter(r => (L.dom === "all" || r.dom === L.dom) && (!q || (r.w + " " + srcLabel(r.w) + " " + r.cap + " " + [...r.ins, ...r.outs].map(i => LOOM.keys[i][0]).join(" ")).toLowerCase().includes(q)));
  const cols = LOOM.keys.map((_, i) => i).filter(i => (L.dom === "all" && !q) || i === KI[L.from] || i === KI[L.to] || rows.some(r => r.ins.includes(i) || r.outs.includes(i)));
  return { thread, R, target, preview, path, view, rows, cols, noRoute: thread && L.from && L.to && L.to !== L.from && !path.length };
}
function renderLoom() {
  const M = loomModel(), { thread, R, path, rows, cols } = M;
  const vid = rid => L.fold ? rid.split(":")[0] + ":*" : rid;
  const pathRows = new Map(path.map((p, n) => [vid(p.row), { ...p, n }]));
  let litRows = null, litKeys = null;
  if (!thread && L.sel && L.sel.kind === "key") { const ki = KI[L.sel.id]; litKeys = new Set([ki]); litRows = new Set(M.view.filter(r => r.ins.includes(ki) || r.outs.includes(ki)).map(r => r.id)); }
  if (!thread && L.sel && L.sel.kind === "row") { const r = M.view.find(r => r.id === L.sel.id); if (r) { litRows = new Set([r.id]); litKeys = new Set([...r.ins, ...r.outs]); } }
  const rIdx = Object.fromEntries(rows.map((r, i) => [r.id, i])), vSpans = [];
  path.forEach((p, n) => { const here = rIdx[vid(p.row)]; if (here === undefined) return; const prev = n === 0 ? -1 : rIdx[vid(path[n - 1].row)]; vSpans.push([p.inKey, Math.min(prev, here), Math.max(prev, here)]); });
  const reachRowOf = r => !thread || !L.from || (L.fold ? BASE.some(b => b.w === r.w && b.id in R.rowHop) : r.id in R.rowHop);
  const passOf = r => L.fold ? Math.min(...BASE.filter(b => b.w === r.w && b.id in R.rowHop).map(b => R.rowHop[b.id])) : R.rowHop[r.id];

  // controls
  $("#modes").innerHTML = [["thread", "Thread a route"], ["explore", "Explore"]].map(([v, l]) => `<button type="button" role="radio" aria-checked="${L.mode === v}" data-mode="${v}">${l}</button>`).join("");
  $("#domains").innerHTML = DOMAINS.map(([k, l]) => `<button type="button" aria-pressed="${L.dom === k}" data-dom="${k}">${k === "all" ? "" : `<span class="dye" style="background:${dye(k)}"></span>`}${l}</button>`).join("");
  $("#lclear").hidden = !(L.q || L.dom !== "all" || (thread ? L.from : L.sel));
  const pill = (v, cls, empty) => `<span class="endpoint ${v ? cls : "empty"}">${esc(v || empty)}</span>`;
  $("#ends").innerHTML = thread ? `<span class="muted">From</span> ${pill(L.from, "", "click a key")} <span class="muted">→ to</span> ${pill(L.to || (M.preview ? M.target : null), M.preview ? "preview" : "", L.from ? "click a key" : "…")}${L.from && L.to ? ` <button type="button" class="btn small" id="swap">Swap</button>` : ""}` : `<span class="muted">Explore: click a key or a capability.</span>`;
  const presets = [["", "Choose…"], ...LOOM.presets.map(([f, t, l]) => [f + ">" + t, l])];
  $("#presets").innerHTML = presets.map(([v, l]) => `<option value="${esc(v)}" ${v === L.from + ">" + L.to ? "selected" : ""}>${esc(l)}</option>`).join("");

  // readout
  let readout;
  if (L.hv && L.hv.r && L.hv.c !== undefined && L.hv.c !== null) {
    const vr = M.view.find(r => r.id === L.hv.r), ki = KI[L.hv.c], who = srcLabel(vr.w) + (L.fold ? "" : " · " + vr.cap);
    readout = vr.outs.includes(ki) ? `${who} returns ${L.hv.c}${vr.fan ? " (can be a list)" : ""}` : vr.ins.includes(ki) ? `${who} needs ${L.hv.c}` : `${who} does not use ${L.hv.c}`;
  } else if (thread) {
    const nReach = Object.keys(R.keyHop).length - 1;
    readout = !L.from ? "Click the key you have." : M.preview ? `Preview, ${plural(path.length, "pass", "passes")}: ${path.map(p => srcLabel(p.row.split(":")[0])).join(" → ")}. Click the key to keep this route.`
      : !L.to ? `From ${L.from} you can reach ${plural(nReach, "key")}. Hover a key at the top to preview its route, or pick one from the list.`
      : M.noRoute ? `No route from ${L.from} to ${L.to}. Keys with a number above them are reachable.`
      : `${plural(path.length, "pass", "passes")}: ${path.map(p => srcLabel(p.row.split(":")[0])).join(" → ")}`;
  } else readout = "Click a key or a capability to see what connects to it.";
  if (L.q || L.dom !== "all") readout = `Showing ${new Set(rows.map(r => r.w)).size} of ${Object.keys(WEAVER).length} sources and ${cols.length} of ${LOOM.keys.length} keys. ` + readout;
  $("#readout").textContent = readout;

  // grid
  const colsCss = `232px repeat(${cols.length}, 20px)`;
  let h = `<div class="lgrid${L.fold ? " fold" : ""}" style="grid-template-columns:${colsCss}" id="lgrid">`;
  h += `<div class="lcorner"><ul class="legend" aria-label="Legend"><li><span class="slot"><span class="ring" style="color:var(--ink)"></span></span>needs this key</li><li><span class="slot"><span class="sq" style="color:var(--ink)"></span></span>returns this key</li><li><span class="slot"><span class="sq fan" style="color:var(--ink); width:7px; height:7px"></span></span>returns a list of them</li>${thread ? `<li><span class="slot num">2</span>passes from your key</li>` : ""}</ul>`
    + `<div class="seg" role="radiogroup" aria-label="Rows" style="align-self:flex-start"><button type="button" role="radio" aria-checked="${!L.fold}" data-fold="0">By capability</button><button type="button" role="radio" aria-checked="${L.fold}" data-fold="1">By source</button></div></div>`;
  for (const i of cols) {
    const [key, dom] = LOOM.keys[i], isFrom = thread && key === L.from, isTo = thread && key === L.to, hp = R.keyHop[i];
    const onPath = path.some(p => p.inKey === i || p.outKey === i), on = isFrom || isTo || onPath || (litKeys && litKeys.has(i));
    const reach = !thread || !L.from || hp !== undefined;
    const badge = isFrom ? `<span class="kb end">A</span>` : isTo ? `<span class="kb end">B</span>` : thread && hp !== undefined ? `<span class="kb hop">${hp}</span>` : `<span class="kb"></span>`;
    const title = key + (thread && L.from ? (hp === undefined ? ` — not reachable from ${L.from}` : hp === 0 ? " — start" : ` — ${plural(hp, "pass", "passes")} away`) : "") + (LOOM.keys[i][2] ? `\n${LOOM.keys[i][2]}` : "");
    h += `<button type="button" class="kh${on ? " on" : ""}${reach && (!litKeys || on) ? " reach" : ""}" data-key="${esc(key)}" data-c="${i}" title="${esc(title)}" aria-pressed="${on}"><span class="kn">${esc(key)}</span>${badge}<span class="kd" style="background:${dye(dom)}"></span></button>`;
  }
  let prevW = null;
  rows.forEach((r, ri) => {
    const pr = pathRows.get(r.id), reachRow = reachRowOf(r);
    const lit = pr ? true : thread ? (path.length ? false : reachRow) : (!litRows || litRows.has(r.id));
    const d = dye(r.dom), first = L.fold || prevW !== r.w, sep = ri > 0 && first ? " sep" : ""; prevW = r.w;
    const touched = [...r.ins, ...r.outs].map(i => cols.indexOf(i)).filter(x => x >= 0), lo = Math.min(...touched), hi = Math.max(...touched);
    const pa = pr ? cols.indexOf(pr.inKey) : -1, pb = pr ? cols.indexOf(pr.outKey) : -1, plo = Math.min(pa, pb), phi = Math.max(pa, pb);
    const capLabel = (pr ? `${pr.n + 1}. ` : (thread && L.from && !path.length && reachRow ? `${passOf(r)} · ` : "")) + r.cap;
    h += `<button type="button" class="rl${lit ? " lit" : ""}${pr || (litRows && litRows.has(r.id) && !thread) ? " on" : ""}${sep}" data-row="${esc(r.id)}" title="${esc(srcLabel(r.w) + " · " + r.cap)}"><span class="dye" style="background:${d}; height:16px; opacity:${lit ? 1 : 0.5}"></span><span class="w${first ? " first" : ""}">${esc(srcLabel(r.w))}</span><span class="c">${esc(capLabel)}</span></button>`;
    h += `<div class="rc${sep}" data-r="${esc(r.id)}" style="grid-column:2 / -1">`;
    cols.forEach((i, vi) => {
      const span = vSpans.find(([c, a, b]) => c === i && ri >= a && ri <= b);
      const rowBg = pr ? "var(--hi)" : "transparent", halo = pr ? "var(--hi)" : "var(--panel)";
      let weft = d, weftPart = touched.length ? part(vi, lo, hi) : null, weftW = 2;
      if (pr && plo !== phi && vi >= plo && vi <= phi) { weft = "var(--shuttle)"; weftPart = part(vi, plo, phi); weftW = 4; }
      const warpPart = span ? (ri === span[1] ? "bottom" : ri === span[2] ? "top" : "full") : "full";
      const isIn = r.ins.includes(i), isOut = r.outs.includes(i), mc = pr && (i === pr.inKey || i === pr.outKey) ? "var(--shuttle)" : d;
      const w = weave(vi, ri, { warp: span ? "var(--shuttle)" : "var(--warp)", warpW: span ? 4 : 2, warpPart, weft, weftPart, weftW, halo, over: span && pr ? true : (vi + ri) % 2 === 0,
        mark: markHTML(isOut ? "out" : isIn ? "in" : "", mc, r.fan) });
      const op = lit || span ? 1 : thread && reachRow ? 0.6 : 0.35;
      h += `<span class="cell" data-c="${i}" style="background:${w.bg}${rowBg !== "transparent" ? "," + rowBg : ""}; opacity:${op}">${w.mark}</span>`;
    });
    h += `</div>`;
  });
  h += `</div>`;
  $("#loom").innerHTML = h;
  renderSide(M, path);
}
function stepItem(rid, n) { const r = BASE.find(b => b.id === rid); return `<div class="step">${n !== undefined ? `<span class="muted" style="width:18px; font-size:12px">${n + 1}.</span>` : ""}<span class="dye" style="background:${dye(r.dom)}"></span><b style="font-weight:600">${esc(srcLabel(r.w))}</b><span class="c">${esc(r.cap)}</span></div>`; }
const keyPill = k => `<span class="keypill">${esc(k)}</span>`;
function renderSide(M, path) {
  const thread = M.thread, R = M.R, sec = (title, body) => `<div class="sec"><span>${title}</span>${body}</div>`;
  let h = "";
  if (thread && path.length && !M.preview) {
    h = `<div><span class="note">Route</span><h2>${esc(L.from)} → ${esc(L.to)}</h2></div>` + sec(plural(path.length, "pass", "passes"), path.map((p, n) => stepItem(p.row, n)).join(""))
      + sec("Keys carried", [L.from, ...path.map(p => LOOM.keys[p.outKey][0])].map(keyPill).join(""))
      + `<div class="actions"><button type="button" class="btn primary server" id="uselookup">Use in Look up</button><button type="button" class="btn" data-clearsel>Clear</button></div>`;
  } else if (thread && L.from && !L.to) {
    const byHop = {}; Object.entries(R.keyHop).forEach(([i, hp]) => { if (hp > 0) (byHop[hp] = byHop[hp] || []).push(LOOM.keys[i][0]); });
    h = `<div><span class="note">Start: ${esc(L.from)}</span><h2>Where you can go</h2><p class="note" style="margin:4px 0 0">Every key reachable from your start, nearest first. Pick one to draw its route.</p></div>`
      + Object.keys(byHop).sort((a, b) => a - b).map(hp => sec(`${plural(Number(hp), "pass", "passes")} · ${plural(byHop[hp].length, "key")}`, byHop[hp].sort().map(k => `<button type="button" class="keypill" data-pick="${esc(k)}"><span class="dye" style="background:${dye(KEYDOM[k])}; height:12px"></span>${esc(k)}</button>`).join(""))).join("")
      + (Object.keys(byHop).length ? "" : `<p class="note">Nothing is reachable from this key yet.</p>`)
      + `<div class="actions"><button type="button" class="btn" data-clearsel>Clear</button></div>`;
  } else if (thread) {
    h = `<div><span class="note">Thread a route</span><h2>${M.noRoute ? "No route" : "Pick the key you have"}</h2><p class="note" style="margin:4px 0 0">${M.noRoute ? `Nothing connects ${esc(L.from)} to ${esc(L.to)} yet.` : "Click a key’s name at the top of the grid. The first click sets where you start (A), the second where you want to end (B)."}</p></div>`
      + (L.from ? `<div class="actions"><button type="button" class="btn" data-clearsel>Clear</button></div>` : "");
  } else if (L.sel && L.sel.kind === "key") {
    const ki = KI[L.sel.id], mk = BASE.filter(r => r.outs.includes(ki)), us = BASE.filter(r => r.ins.includes(ki));
    h = `<div><span class="note">Shared key</span><h2 class="mono" style="font-size:15px">${esc(L.sel.id)}</h2><p class="note" style="margin:4px 0 0">${esc(LOOM.keys[ki][2] || "")}</p></div>`
      + sec(`Returned by ${mk.length}`, mk.length ? mk.map(r => stepItem(r.id)).join("") : `<span class="note">Nothing. You start from this key.</span>`)
      + sec(`Needed by ${us.length}`, us.length ? us.map(r => stepItem(r.id)).join("") : `<span class="note">Nothing yet.</span>`)
      + `<div class="actions"><button type="button" class="btn" data-clearsel>Clear</button></div>`;
  } else if (L.sel && L.sel.kind === "row" && M.view.find(r => r.id === L.sel.id)) {
    const r = M.view.find(x => x.id === L.sel.id), w = WEAVER[r.w] || {};
    h = `<div><span class="note">${esc(srcLabel(r.w))} · ${esc(w.license || "licence unknown")} · ${esc((w.backends || []).join(", "))}</span><h2>${esc(L.fold ? srcLabel(r.w) : r.cap)}</h2><p class="note" style="margin:4px 0 0">${esc(w.title || "")}</p></div>`
      + (L.fold ? sec(plural(BASE.filter(b => b.w === r.w).length, "capability", "capabilities"), BASE.filter(b => b.w === r.w).map(b => stepItem(b.id)).join("")) : "")
      + sec("Needs", r.ins.length ? r.ins.map(i => keyPill(LOOM.keys[i][0])).join("") : `<span class="note">Only keys it also returns</span>`)
      + sec(r.fan ? "Returns (lists)" : "Returns", r.outs.length ? r.outs.map(i => keyPill(LOOM.keys[i][0])).join("") : `<span class="note">Fields only</span>`)
      + `<div class="actions">${!L.fold && r.fan && FANS[LOOM.rows[BASE.indexOf(BASE.find(b => b.id === r.id))][7]] ? `<button type="button" class="btn primary server" data-follow="${esc(LOOM.rows[BASE.indexOf(BASE.find(b => b.id === r.id))][7])}">Follow each ${esc(r.outs.map(i => LOOM.keys[i][0]).join(", "))} in Look up</button>` : ""}<button type="button" class="btn" data-clearsel>Clear</button></div>`;
  } else {
    h = `<div><span class="note">Explore</span><h2>Click a key or a capability</h2><p class="note" style="margin:4px 0 0">Click a key at the top to see what returns and needs it. Click a row to see what a capability needs and returns.</p></div>`;
  }
  $("#side").innerHTML = h;
}
// Hover: a cheap crosshair by class, and a re-render only for a route preview.
function setHover(hv) {
  const same = (L.hv && hv && L.hv.r === hv.r && L.hv.c === hv.c) || (!L.hv && !hv);
  if (same) return;
  const previewChange = L.mode === "thread" && L.from && !L.to && ((L.hv && L.hv.c && !L.hv.r) || (hv && hv.c && !hv.r));
  L.hv = hv;
  if (previewChange) { renderLoom(); return; }
  document.querySelectorAll("#lgrid .hv").forEach(n => n.classList.remove("hv"));
  if (hv && hv.r) document.querySelectorAll(`#lgrid [data-r="${CSS.escape(hv.r)}"] .cell, #lgrid [data-row="${CSS.escape(hv.r)}"]`).forEach(n => n.classList.add("hv"));
  if (hv && hv.c) { const i = KI[hv.c]; document.querySelectorAll(`#lgrid .cell[data-c="${i}"], #lgrid .kh[data-c="${i}"]`).forEach(n => n.classList.add("hv")); }
  const M = loomModel();
  if (hv && hv.r && hv.c) {
    const vr = M.view.find(r => r.id === hv.r), ki = KI[hv.c], who = srcLabel(vr.w) + (L.fold ? "" : " · " + vr.cap);
    $("#readout").textContent = vr.outs.includes(ki) ? `${who} returns ${hv.c}${vr.fan ? " (can be a list)" : ""}` : vr.ins.includes(ki) ? `${who} needs ${hv.c}` : `${who} does not use ${hv.c}`;
  }
}
$("#loom").addEventListener("mouseover", e => {
  const kh = e.target.closest(".kh"); if (kh) { setHover({ r: null, c: kh.dataset.key }); return; }
  const cellEl = e.target.closest(".cell"), rowEl = e.target.closest("[data-r]");
  if (cellEl && rowEl) { setHover({ r: rowEl.dataset.r, c: LOOM.keys[Number(cellEl.dataset.c)][0] }); return; }
  const rl = e.target.closest(".rl"); if (rl) setHover({ r: rl.dataset.row, c: null });
});
$("#loom").addEventListener("mouseleave", () => { const had = L.hv; L.hv = null; if (had) renderLoom(); });
$("#loom").addEventListener("click", e => {
  const fold = e.target.closest("[data-fold]"); if (fold) { L.fold = fold.dataset.fold === "1"; L.sel = null; renderLoom(); return; }
  const kh = e.target.closest(".kh");
  if (kh) { const key = kh.dataset.key;
    if (L.mode === "thread") { if (!L.from || L.to) { L.from = key; L.to = null; } else if (key === L.from) L.from = null; else L.to = key; }
    else L.sel = L.sel && L.sel.kind === "key" && L.sel.id === key ? null : { kind: "key", id: key };
    L.hv = null; renderLoom(); return; }
  const rowEl = e.target.closest("[data-row], [data-r]");
  if (rowEl) { const id = rowEl.dataset.row || rowEl.dataset.r;
    if (L.mode === "thread") L.mode = "explore";
    L.sel = L.sel && L.sel.kind === "row" && L.sel.id === id ? null : { kind: "row", id }; renderLoom(); }
});
$("#side").addEventListener("click", e => {
  const p = e.target.closest("[data-pick]"); if (p) { L.to = p.dataset.pick; L.hv = null; renderLoom(); return; }
  if (e.target.closest("[data-clearsel]")) { if (L.mode === "thread") { L.from = L.to = null; } else L.sel = null; renderLoom(); return; }
  if (e.target.id === "uselookup") useInLookup();
  const fo = e.target.closest("[data-follow]");
  if (fo) { const r = FANS[fo.dataset.follow]; state.have = LOOM.keys[r.ins[0]][0]; state.traverse = [r.token]; state.table = null; $("#ids").disabled = false;
    show("lookup", true); renderTokens(); plan(); openPop("tok-add"); }
});
function useInLookup() {
  // Start from the route's first key and open the field picker on its last key.
  state.have = L.from; state.table = null; $("#ids").disabled = false; $("#tablenote").hidden = $("#cleartable").hidden = true;
  show("lookup", true); renderTokens(); plan();
  openPop("tok-add"); $("#q").value = L.to; renderMatches();
}
$("#modes").addEventListener("click", e => { const b = e.target.closest("[data-mode]"); if (!b) return; L.mode = b.dataset.mode; L.hv = null; renderLoom(); });
$("#domains").addEventListener("click", e => { const b = e.target.closest("[data-dom]"); if (!b) return; L.dom = b.dataset.dom; renderLoom(); });
$("#lq").addEventListener("input", e => { L.q = e.target.value; renderLoom(); });
$("#lclear").addEventListener("click", () => { L.q = ""; $("#lq").value = ""; L.dom = "all"; L.from = L.to = null; L.sel = null; renderLoom(); });
$("#ends").addEventListener("click", e => { if (e.target.id === "swap") { [L.from, L.to] = [L.to, L.from]; renderLoom(); } });
$("#presets").addEventListener("change", e => { const v = e.target.value; if (!v) return; const [f, t] = v.split(">"); L.mode = "thread"; L.from = f; L.to = t; renderLoom(); });

// ======================= saved: the pattern book =======================
const S = { q: "", shelf: "all", runs: null, runsError: null, runsFor: null };
// A swatch: columns are the types a query carries (input → … → fields); rows are passes.
function swatch(have, wants) {
  const h = {}, by = {}; h[have] = 0;
  let grew = true;
  while (grew) { grew = false;
    for (const f of FIELDS) { const best = f.inputs.filter(i => i in h).sort((a, b) => h[a] - h[b])[0];
      if (best !== undefined && !(f.type_id in h && h[f.type_id] <= h[best] + 1)) { h[f.type_id] = h[best] + 1; by[f.type_id] = best; grew = true; } } }
  const edges = [], cols = [have];
  for (const w of wants) { const chain = []; let t = w; while (t in by) { chain.unshift([by[t], t]); t = by[t]; }
    for (const [a, b] of chain) { if (!cols.includes(a)) cols.push(a); if (!cols.includes(b)) cols.push(b); if (!edges.some(e => e[0] === a && e[1] === b)) edges.push([a, b]); } }
  if (!edges.length) return `<div class="swatch"></div>`;
  let cells = "";
  edges.forEach(([a, b], r) => { const f = BY_ID[b], d = dye(f ? fieldDom(f) : "other"), ca = cols.indexOf(a), cb = cols.indexOf(b), lo = Math.min(ca, cb), hi = Math.max(ca, cb);
    cols.forEach((_, c) => { const w = weave(c, r, { weft: d, weftPart: part(c, lo, hi), weftW: 3, halo: "var(--bg)", mark: c === cb ? markHTML("out", d) : c === ca ? markHTML("in", d) : "" });
      cells += `<span class="wv" style="background:${w.bg}">${w.mark}</span>`; }); });
  return `<div class="swatch" aria-hidden="true" style="grid-template-columns:repeat(${cols.length}, minmax(0, 1fr)); grid-template-rows:repeat(${edges.length}, minmax(0, 1fr))">${cells}</div>`;
}
const wantLine = (from, wants, traverse) => `<div class="route-line"><span>${esc(from)}</span>${(traverse || []).map(t => FANS[t] ? `<span aria-hidden="true">→</span><span>for each <b style="font-weight:600">${esc(FANS[t].rel || FANS[t].cap)}</b></span>` : "").join("")}<span aria-hidden="true">→</span>${wants.map(t => { const f = BY_ID[t]; return `<span style="display:inline-flex; align-items:center; gap:5px"><span class="dye" style="background:${dye(f ? fieldDom(f) : "other")}; height:12px"></span><code>${esc(t)}</code></span>`; }).join("")}</div>`;
async function loadRuns() {
  const db = $("#a-rundb").value.trim();
  if (!db) { S.runs = null; S.runsError = null; S.runsFor = null; return; }
  if (S.runsFor === db && S.runs) return;
  try { const r = await (await fetch("/api/runs?run_db=" + encodeURIComponent(db))).json();
    S.runs = r.ok ? r.runs : []; S.runsError = r.ok ? null : r.error; S.runsFor = db; }
  catch (e) { S.runs = []; S.runsError = e.message; }
}
async function renderGallery() {
  await loadRuns();
  const db = $("#a-rundb").value.trim();
  $("#rundbnote").innerHTML = db ? `Runs are stored in <code>${esc(db)}</code>` : `Set a saved runs file in Settings to keep runs here.`;
  $("#shelves").innerHTML = [["all", "All"], ["runs", "Runs"], ["queries", "Queries"], ["examples", "Examples"]].map(([k, l]) => `<button type="button" role="radio" aria-checked="${S.shelf === k}" data-shelf="${k}">${l}</button>`).join("");
  const q = S.q.trim().toLowerCase(), match = s => !q || s.toLowerCase().includes(q);
  const mine = Object.entries(loadRecipes()).map(([n, r]) => recipeToExample(n, r)).filter(Boolean);
  state.examples = [...EXAMPLES.map(e => ({ ...e, saved: false })), ...mine];
  const card = (i, e, meta, action) => `<article class="card pattern">${swatch(e.have, e.want)}<div class="pbody"><h3>${esc(e.name)}</h3>${wantLine(e.ids.split(/[\n\r,;]+/).filter(Boolean).slice(0, 3).join(", ") + " as " + e.have, e.want, e.traverse)}<div class="pfoot"><span class="meta">${meta}</span><button type="button" class="btn small" data-example="${i}" style="font-weight:600">${action}</button>${e.saved ? `<button type="button" class="btn small" data-forget="${esc(e.name)}" aria-label="Delete ${esc(e.name)}">${X}</button>` : ""}</div></div></article>`;
  const shelf = (title, body, n) => `<section class="shelf"><h2>${title} <span class="muted" style="font-weight:400; font-size:13px">${n}</span></h2>${body}</section>`;
  let h = "";
  if (S.shelf === "all" || S.shelf === "runs") {
    const runs = (S.runs || []).filter(r => match(r.run_id + " " + r.status));
    const waiting = runs.filter(r => r.status === "review");
    const body = !db ? `<div class="card empty">No saved runs file is set. Set one under Settings → Saved runs file, then run a query.</div>`
      : S.runsError ? `<div class="card empty">${esc(S.runsError)}</div>`
      : !runs.length ? `<div class="card empty">No runs saved in this file yet.</div>`
      : `<div class="cards">${runs.map(r => `<article class="card pattern${r.status === "review" ? " waiting" : ""}"><div class="pbody"><h3 class="mono" style="font-size:14px">${esc(r.run_id)}</h3><div class="route-line">${esc(r.status === "review" ? "waiting for review" : r.status)} · ${plural(r.inputs, "input")}</div><div class="pfoot"><span class="meta"></span><button type="button" class="btn small${r.status === "review" ? " primary" : ""}" data-run="${esc(r.run_id)}">${r.status === "review" ? "Review" : r.status === "complete" ? "Open results" : "Continue"}</button></div></div></article>`).join("")}</div>`;
    h += shelf("Runs" + (waiting.length ? ` · ${waiting.length} waiting for you` : ""), body, runs.length || "");
  }
  if (S.shelf === "all" || S.shelf === "queries") {
    const items = state.examples.map((e, i) => [i, e]).filter(([, e]) => e.saved && match(e.name + " " + e.want.join(" ")));
    h += shelf("Your queries", items.length ? `<div class="cards">${items.map(([i, e]) => card(i, e, "Saved in this browser", "Open")).join("")}</div>` : `<div class="card empty">Queries you save from Look up appear here.</div>`, items.length);
  }
  if (S.shelf === "all" || S.shelf === "examples") {
    const items = state.examples.map((e, i) => [i, e]).filter(([, e]) => !e.saved && match(e.name + " " + e.want.join(" ")));
    if (items.length) h += shelf("Examples", `<div class="cards">${items.map(([i, e]) => card(i, e, "Built in", "Try it")).join("")}</div>`, items.length);
  }
  $("#gallery").innerHTML = h;
}
$("#sq").addEventListener("input", e => { S.q = e.target.value; renderGallery(); });
$("#shelves").addEventListener("click", e => { const b = e.target.closest("[data-shelf]"); if (!b) return; S.shelf = b.dataset.shelf; renderGallery(); });
$("#gallery").addEventListener("click", async e => {
  const f = e.target.closest("[data-forget]");
  if (f) { const all = loadRecipes(); delete all[f.dataset.forget]; storeRecipes(all); renderGallery(); return; }
  const c = e.target.closest("[data-example]"); if (c) { loadExample(state.examples[Number(c.dataset.example)]); return; }
  const r = e.target.closest("[data-run]");
  if (r) {
    // Reopen a saved run: resuming with no decisions returns its current table.
    state.saved = { run_id: r.dataset.run, persistence: { ...persistence(), run_id: r.dataset.run } };
    show("lookup", true); state.running = true; renderRun(); $("#progress").textContent = "Opening the saved run…";
    try { const out = await (await fetch("/api/resume", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ run_id: r.dataset.run, persistence: state.saved.persistence, decisions: [] }) })).json();
      if (!out.ok) throw new Error(out.error); showOutcome(out); }
    catch (err) { $("#progress").classList.add("error"); $("#progress").textContent = "Could not open the run: " + err.message; }
    finally { state.running = false; renderRun(); }
  }
});

// ======================= boot =======================
renderTokens(); renderRun(); renderChanged();
if (STATIC) {
  document.body.classList.add("static");
  if (ROUTE && ROUTE[0]) { L.from = ROUTE[0]; L.to = ROUTE[1] || null; }
  show("sources", false);
} else show(VIEWS[location.pathname] || "lookup", false);
</script>
</body>
</html>
"""


# Colour groups for the source grid, by key prefix. Purely presentational: a key with no
# matching prefix is drawn in the neutral colour, so a new domain never breaks the page.
_DOMAIN_PREFIXES = (
    ("disease.", "dis"),
    ("structure.", "str"),
    ("pdb.", "str"),
    ("microbe.", "mic"),
    ("metagenome.", "mic"),
    ("culture.", "mic"),
    ("reaction.vmh.", "mic"),
    ("ncbi.taxon.", "org"),
    ("organism.", "org"),
    ("gtdb.", "org"),
    ("wikidata.", "org"),
    ("wikipedia.", "org"),
    ("genome.", "org"),
    ("protein.", "pro"),
    ("gene.", "pro"),
    ("go.", "pro"),
    ("pathway.", "pro"),
    ("reaction.", "pro"),
    ("string.", "pro"),
    ("nucleotide.", "pro"),
    ("refseq.", "pro"),
)
_DOMAIN_ORDER = ("org", "mic", "dis", "pro", "str", "other")

# Example routes offered on the Sources view, shown only when both ends are installed.
_ROUTE_PRESETS = (
    ("organism.name", "disease.mondo.id", "Microbe → diseases"),
    ("protein.query", "pdb.id", "Protein → structures"),
    ("protein.query", "pathway.reactome.id", "Protein → pathways"),
    ("organism.name", "wikipedia.title", "Organism → Wikipedia"),
)


def key_domain(key: str) -> str:
    """The colour group a key is drawn in (``other`` when no prefix matches)."""
    for prefix, domain in _DOMAIN_PREFIXES:
        if key.startswith(prefix):
            return domain
    return "other"


def loom_data(registry: BraidRegistry) -> dict:
    """The source grid: shared keys (columns) and capabilities (rows).

    ``keys`` are ``[key, domain, description]``; ``rows`` are ``[weaver, capability,
    domain, input key indexes, output key indexes, fans out, consumes any, for-each token,
    relationship name]``. Only keys a
    capability consumes or produces as a join key appear (descriptive leaf fields stay
    in the Look up field picker).
    """
    from weaverkit.keys import SHARED_KEYS
    from weaverkit.view import _type_node

    manifests = sorted(registry.manifests(), key=lambda m: m.weaver_id)
    used: set[str] = set()
    for manifest in manifests:
        for cap in manifest.capabilities:
            used.update(cap.consumes)
            used.update(k for k in cap.produces if k in SHARED_KEYS)
    order = {d: i for i, d in enumerate(_DOMAIN_ORDER)}
    keys = sorted(used, key=lambda k: (order[key_domain(k)], k))
    index = {k: i for i, k in enumerate(keys)}
    weavers, rows = {}, []
    for manifest in manifests:
        doms = Counter(
            key_domain(k)
            for cap in manifest.capabilities
            for k in [*cap.consumes, *(p for p in cap.produces if p in SHARED_KEYS)]
            if key_domain(k) != "other"
        )
        dom = doms.most_common(1)[0][0] if doms else "other"
        prov = manifest.provenance
        backends = sorted({b for cap in manifest.capabilities for b in cap.backends})
        weavers[manifest.weaver_id] = {
            "label": manifest.weaver_id,
            "title": manifest.title or "",
            "license": prov.license if prov else "",
            "backends": backends,
            "dom": dom,
        }
        for cap in manifest.capabilities:
            outs = sorted(index[k] for k in cap.produces if k in index and k in SHARED_KEYS)
            rows.append(
                [
                    manifest.weaver_id,
                    cap.id.removeprefix(manifest.weaver_id + "."),
                    dom,
                    sorted(index[k] for k in cap.consumes if k in index),
                    outs,
                    bool(set(cap.set_outputs) & set(cap.produces)),
                    bool(cap.consumes_any),
                    # the --for-each token (unambiguous) and its relationship noun
                    cap.id if "." in cap.id else f"{manifest.weaver_id}.{cap.id}",
                    relationship_name(cap.id) if cap.set_outputs else "",
                ]
            )
    rows.sort(key=lambda r: (order[r[2]], r[0]))
    described = [[k, key_domain(k), _type_node(k).get("description", "")] for k in keys]
    presets = [[f, t, label] for f, t, label in _ROUTE_PRESETS if f in index and t in index]
    return {"keys": described, "rows": rows, "weavers": weavers, "presets": presets}


# Runnable starting points. Each is shown only when the installed sources can answer it,
# so a minimal install never offers an example that cannot run.
EXAMPLES = [
    {
        "name": "Structures and pathways for cancer genes",
        "have": "protein.query",
        "ids": "P04637\nBRCA1\nEGFR",
        "want": ["protein.name", "structure.pdb.ids", "pathway.reactome.names"],
        "params": {"resolve_protein": {"organism": "9606"}},
    },
    {
        "name": "Biological processes of human genes",
        "have": "protein.query",
        "ids": "TP53\nBRCA1\nMYC",
        "want": ["protein.name", "go.biological_process"],
        "params": {"resolve_protein": {"organism": "9606"}},
    },
    {
        "name": "AlphaFold confidence for a protein",
        "have": "protein.uniprot.accession",
        "ids": "P04637",
        "want": ["structure.alphafold.mean_plddt"],
        "params": {},
    },
    {
        "name": "Ecological functions of a microbe",
        "have": "organism.name",
        "ids": "Methylococcus",
        "want": ["microbe.ecology.functional_groups"],
        "params": {},
    },
    {
        "name": "Taxonomy of an organism",
        "have": "organism.name",
        "ids": "Escherichia coli",
        "want": ["ncbi.taxon.id", "ncbi.taxon.lineage"],
        "params": {},
    },
]


def runnable_examples(catalog, examples: list[dict] | None = None) -> list[dict]:
    """The examples (built-in by default) whose input is accepted and fields reachable."""
    out = []
    for example in EXAMPLES if examples is None else examples:
        have = catalog.get(example["have"])
        if have is None or not have.consumers:
            continue
        reached, grew = {example["have"]}, True
        while grew:
            grew = False
            for type_id, info in catalog.items():
                if type_id not in reached and any(i in reached for i in info.inputs):
                    reached.add(type_id)
                    grew = True
        if all(field in reached for field in example["want"]):
            out.append(example)
    return out


def page_data(registry: BraidRegistry) -> tuple[list, list[str]]:
    """The field catalogue as compact rows, and the types queries usually start from."""
    catalog = field_catalog(registry)
    rows = [
        [info.type_id, info.description, list(info.sources), list(info.inputs), info.consumers]
        for info in catalog.values()
    ]
    produced = {type_id for type_id, info in catalog.items() if info.inputs}
    # Most widely accepted first: the first card is the default choice.
    starts = sorted(
        (t for t, info in catalog.items() if info.consumers and t not in produced),
        key=lambda t: (-catalog[t].consumers, t),
    )
    return rows, starts


def _script_json(value) -> str:
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


def render_lookup_page(
    registry: BraidRegistry,
    *,
    examples: list[dict] | None = None,
    notice: str | None = None,
    static: bool = False,
    route: tuple[str | None, str | None] | None = None,
) -> str:
    """The app page with this registry's fields, start types and source grid injected.

    ``examples`` replaces the built-in example cards (still filtered by reachability);
    ``notice`` is shown as a banner above the form. ``static=True`` renders the offline
    copy (``weaverkit view``): Sources only, opened on ``route`` (start, end) if given.
    """
    rows, starts = page_data(registry)
    examples = runnable_examples(field_catalog(registry), examples)
    banner = f'<p class="notice" role="status">{html.escape(notice)}</p>' if notice else ""
    return (
        PAGE.replace("__NOTICE__", banner)
        .replace("__CATALOG__", _script_json(rows))
        .replace("__STARTS__", _script_json(starts))
        .replace("__EXAMPLES__", _script_json(examples))
        .replace("__LOOM__", _script_json(loom_data(registry)))
        .replace("__STATIC__", "true" if static else "false")
        .replace("__ROUTE__", _script_json(list(route) if route else None))
    )

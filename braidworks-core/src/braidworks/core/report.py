"""A run as a report: one self-contained HTML file (or Markdown) for people (#445).

The layout and every sentence pattern follow the approved template in
``docs/superpowers/specs/assets/2026-12-14-run-report-template.dc.html``. Sentences are
fixed patterns filled from the run: counts, names and dates, nothing the run cannot
know. Fields are profiled by the shape of their values, never by their name, so core
stays domain-neutral.
"""

from __future__ import annotations

import base64
import html
import json
import platform
import re
import statistics
from collections import Counter
from datetime import datetime
from importlib import metadata
from typing import TYPE_CHECKING, Any

from braidworks.core.excel_output import braidworks_version
from braidworks.core.references import used_sources

if TYPE_CHECKING:
    from braidworks._result import Result

REPOSITORY = "https://github.com/rafaelmdc/braidworks"
DETAILED_FIELDS = 8  # fields beyond this go to the "Remaining fields" table
CATEGORY_LIMIT = 20  # at most this many distinct values makes a field a category
PAGE_ROWS = 100
_OUTCOMES = (
    ("resolved", "Matched", "One match"),
    ("review", "Needs review", "More than one candidate"),
    ("unresolved", "Not matched", "No candidate"),
    ("error", "Error", "A source did not answer"),
)


# --- facts -----------------------------------------------------------------------------


def _count(n: int, noun: str) -> str:
    """``1 input`` / ``2 inputs``."""
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _were(n: int) -> str:
    return "was" if n == 1 else "were"


_BACKEND_PHRASES = {"local": "a local copy", "api": "its web service"}


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}" if whole else "0.0"


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "not recorded"
    if seconds < 60:
        return f"{seconds:.0f} s" if seconds >= 1 else f"{seconds:.1f} s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s"


def _parse_time(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp)
    except ValueError:
        return None


def _present(value: Any) -> bool:
    return value not in (None, "", [], {})


def _item_label(item: Any) -> str:
    if isinstance(item, dict):
        return str(item.get("name") or item.get("id") or item.get("label") or item)
    return str(item)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _hierarchy(values: list[list[dict]]) -> dict[str, Any] | None:
    """Levels chosen by rank: ranks in most paths, once per path, with >1 value."""
    paths = [[e for e in v if isinstance(e, dict) and e.get("name")] for v in values]
    paths = [p for p in paths if p]
    if not paths or not all("rank" in e for p in paths for e in p):
        return None
    present: Counter = Counter()
    repeated: set[str] = set()
    positions: dict[str, list[int]] = {}
    for path in paths:
        ranks = [e["rank"] for e in path]
        for rank, n in Counter(ranks).items():
            if n > 1:
                repeated.add(rank)
        for i, rank in enumerate(dict.fromkeys(ranks)):
            present[rank] += 1
            positions.setdefault(rank, []).append(i)
    levels = [
        rank
        for rank in present
        if rank not in repeated
        and present[rank] >= 0.8 * len(paths)
        and len({e["name"] for p in paths for e in p if e["rank"] == rank}) > 1
    ]
    levels.sort(key=lambda r: statistics.mean(positions[r]))
    levels = levels[:3]
    if len(levels) < 2:
        return None

    def at(path: list[dict], rank: str) -> str | None:
        return next((e["name"] for e in path if e["rank"] == rank), None)

    first, second = levels[0], levels[1]
    third = levels[2] if len(levels) > 2 else None
    top: Counter = Counter()
    seconds: Counter = Counter()
    below: dict[str, Counter] = {}
    for p in paths:  # one pass over the paths
        if (name := at(p, first)) is not None:
            top[name] += 1
        if (group := at(p, second)) is not None:
            seconds[group] += 1
            if third and (child := at(p, third)) is not None:
                below.setdefault(group, Counter())[child] += 1
    groups = [
        (name, count, below.get(name, Counter()).most_common(3))
        for name, count in seconds.most_common()
    ]
    return {
        "view": "hierarchy",
        "levels": [str(level) for level in levels],
        "top": top.most_common(),
        "groups": groups,
    }


def profile_field(type_id: str, values: list[Any], *, prefix: str) -> dict[str, Any]:
    """How a field's values look: the view the report gives it, chosen by value shape."""
    present = [v for v in values if _present(v)]
    base = {"type": type_id, "with_value": len(present), "prefix": prefix}
    if not present:
        return {**base, "view": "empty"}
    if all(isinstance(v, list) for v in present):
        if all(all(isinstance(e, dict) for e in v) for v in present):
            tree = _hierarchy(present)
            if tree is not None:
                return {**base, **tree}
        sizes = [len(v) for v in present]
        members = Counter(_item_label(e) for v in present for e in v)
        return {
            **base,
            "view": "list",
            "median": statistics.median(sizes),
            "range": (min(sizes), max(sizes)),
            "common": members.most_common(3),
        }
    if prefix:
        return {**base, "view": "identifier", "distinct": len({str(v) for v in present})}
    if all(_is_number(v) for v in present):
        return {
            **base,
            "view": "number",
            "min": min(present),
            "median": statistics.median(present),
            "max": max(present),
        }
    counts = Counter(_item_label(v) for v in present)
    if len(counts) <= CATEGORY_LIMIT and len(counts) < max(2, len(present) / 2 + 1):
        return {**base, "view": "category", "counts": counts.most_common()}
    common = counts.most_common(1)[0]
    return {**base, "view": "identifier", "distinct": len(counts), "common": common}


def _step_rows(result: Result) -> list[dict[str, Any]]:
    """Each step of the route, in order, with what it returned across the final rows."""
    order = []
    for braid in result.route:
        for step in braid.steps:
            key = f"{step.weaver_id}.{step.capability_id}"
            if key not in order:
                order.append(key)
    counts: dict[str, Counter] = {key: Counter() for key in order}
    backends: dict[str, Counter] = {key: Counter() for key in order}
    for record in result._records:
        for done in record["completion"]:
            key = f"{done.get('weaver_id')}.{done['capability_id']}"
            counts.setdefault(key, Counter())[done["status"]] += 1
            if done.get("backend"):
                backends.setdefault(key, Counter())[done["backend"]] += 1
    for item in result.review:
        key = next((k for k in counts if k.endswith(f".{item.step}")), item.step)
        counts.setdefault(key, Counter())["review"] += 1
    # Errors come from the rows' step records only: the run's error list describes the
    # same failures again (sometimes once per branch), so adding it would count twice.
    rows = []
    for key, c in counts.items():
        weaver, _, capability = key.partition(".")
        rows.append(
            {
                # a capability id may already start with its weaver's id (ncbi.resolve_name)
                "step": capability if capability.startswith(f"{weaver}.") else key,
                "backend": ", ".join(f"{b} {n}" for b, n in backends[key].most_common()) or "",
                "asked": c["ok"] + c["no_match"] + c["review"] + c["error"],
                "found": c["ok"],
                "nothing": c["no_match"],
                "review": c["review"],
                "errors": c["error"],
                "skipped": c["skipped"],
                "seconds": result.raw.step_seconds.get(key),
            }
        )
    return rows


def _error_messages(raw: Any) -> list[tuple[str, int]]:
    """Errors that were not recovered, grouped by message (first 160 characters)."""
    counts = Counter(
        (error.message or "no message")[:160] for error in raw.errors if not error.recovered
    )
    return counts.most_common()


def _producers(result: Result) -> dict[str, str]:
    """Which source produced each requested type, from the route."""
    out: dict[str, str] = {}
    for braid in result.route:
        for step in braid.steps:
            for type_id in step.output_types:
                out.setdefault(type_id, step.weaver_id)
    return out


def _descriptions(result: Result) -> dict[str, str]:
    registry = getattr(result._session, "_registry", None)
    if registry is None:
        return {}
    from braidworks.core.catalog import field_catalog

    return {t: info.description for t, info in field_catalog(registry).items()}


def _bib_fields(entry: str) -> dict[str, str]:
    fields = {}
    for name in ("author", "title", "journal", "year", "doi"):
        match = re.search(rf"\b{name}\s*=\s*[{{\"](.+?)[}}\"]\s*,?\s*\n", entry, re.IGNORECASE)
        if match:
            fields[name] = re.sub(r"[{}]", "", match.group(1)).strip()
    return fields


def _reference_text(ref: Any) -> tuple[str, str]:
    """``(text, link)`` for one source's reference, from its BibTeX when it has one."""
    bib = _bib_fields(ref.bibtex) if getattr(ref, "bibtex", "") else {}
    link = f"https://doi.org/{bib['doi']}" if bib.get("doi") else ref.citation
    if bib.get("title"):
        authors = bib.get("author", "").split(" and ")
        first = authors[0].split(",")[0].strip() if authors and authors[0] else ""
        lead = f"{first} et al. " if len(authors) > 1 else (f"{first}. " if first else "")
        tail = ". ".join(x for x in (bib.get("journal", ""), bib.get("year", "")) if x)
        return f"{lead}{bib['title']}. {tail}.".replace("..", "."), link
    name = (ref.attribution or ref.weaver_id).split(" — ")[0]
    return f"{name}.", link


def _source_name(ref: Any, weaver_id: str) -> str:
    if ref is not None and ref.attribution:
        return ref.attribution.split(" — ")[0].split(";")[0].strip()
    return weaver_id


def report_facts(result: Result) -> dict[str, Any]:
    """Everything the report states, computed once; the renderers only format it."""
    raw = result.raw
    rows = result.rows
    want = list(result.want)
    standards = result.standards
    have = sorted({t for braid in result.route for t in braid.from_types})
    inputs = len(result._prepared.request.inputs)
    outcomes = {key: 0 for key, _, _ in _OUTCOMES}
    for row in rows:
        outcomes[row["status"]] = outcomes.get(row["status"], 0) + 1
    matched = [row for row in rows if row["status"] == "resolved"]
    started, finished = _parse_time(raw.started_at), _parse_time(raw.finished_at)
    seconds = (finished - started).total_seconds() if started and finished else None

    producers = _producers(result)
    descriptions = _descriptions(result)
    references = {ref.weaver_id: ref for ref in raw.references}
    exported = result.export_rows(curies=True)
    by_row = {row["row"]: row for row in exported}
    fields = []
    for type_id in want:
        standard = standards.get(type_id)
        prefix = standard.prefix if standard is not None and not standard.text else ""
        values = [by_row[row["row"]].get(type_id) for row in matched if row["row"] in by_row]
        fields.append(profile_field(type_id, values, prefix=prefix))

    warnings: Counter = Counter()
    for record in result._records:
        for message in record.get("warnings", []):
            warnings[message] += 1
    incomplete = sum(
        1
        for record in result._records
        for strand in record.get("strands", {}).values()
        if isinstance(strand, dict) and strand.get("complete") is False
    )

    used = used_sources(raw, result.route)
    numbered = [w for w in dict.fromkeys(u.weaver_id for u in used) if w in references]
    sources = []
    for u in used:
        ref = references.get(u.weaver_id)
        sources.append(
            {
                "weaver": u.weaver_id,
                "name": _source_name(ref, u.weaver_id),
                "backend": u.backend,
                "version": u.fingerprint or "not recorded",
                "licence": ref.license if ref else "",
                "number": numbered.index(u.weaver_id) + 1 if u.weaver_id in numbered else None,
            }
        )
    reference_list = [_reference_text(references[w]) for w in numbered]
    reference_list.append((f"Braidworks, version {braidworks_version()} (software).", REPOSITORY))

    packages = {}
    for ep in metadata.entry_points(group="braidworks.weavers"):
        if ep.name in {u.weaver_id for u in used} and ep.dist is not None:
            packages[ep.dist.name] = ep.dist.version
    options = result._prepared.request.options
    return {
        "title": f"{', '.join(have) or 'inputs'} → {', '.join(want)}",
        "have": have,
        "want": want,
        "inputs": inputs,
        "rows": len(rows),
        "run_id": result.run_id,
        "started": raw.started_at,
        "finished": raw.finished_at,
        "date": f"{(finished or started).day} {(finished or started):%B %Y}"
        if (finished or started)
        else "",
        "noun": "input" if len(rows) == inputs else "row",
        "backends": result.backends,
        "fallbacks": Counter(
            step["fallback"]
            for record in result._records
            for step in record.get("completion", [])
            if step.get("fallback")
        ).most_common(),
        "paused": options.review_policy.value == "halt",
        "seconds": seconds,
        "outcomes": outcomes,
        "matched": len(matched),
        "requested": [
            {
                "type": t,
                "source": producers.get(t, ""),
                "description": descriptions.get(t, ""),
            }
            for t in want
        ],
        "steps": _step_rows(result),
        "fields": fields,
        "warnings": warnings.most_common(),
        "errors": _error_messages(raw),
        "incomplete_lists": incomplete,
        "sources": sources,
        "references": reference_list,
        "settings": [
            ("Braidworks", f"braidworks-core {braidworks_version()}"),
            (
                "Source packages",
                ", ".join(f"{n} {v}" for n, v in sorted(packages.items())) or "not recorded",
            ),
            (
                "Backends",
                "; ".join(f"{s['weaver']}: {s['backend']}" for s in sources) or "none",
            ),
            ("Backend policy", options.backend_policy.value.replace("_", " ")),
            ("Inputs with several candidates", options.review_policy.value.replace("_", " ")),
            ("Python", f"{platform.python_version()}, {platform.system()}"),
        ],
        "standards": {t: s.prefix for t, s in standards.items() if s.prefix and not s.text},
        "exported": exported,
    }


# --- sentences -------------------------------------------------------------------------


def summary_text(f: dict[str, Any]) -> str:
    o, n, noun = f["outcomes"], f["rows"], f.get("noun", "input")
    parts = [f"{_count(f['inputs'], 'input')} {_were(f['inputs'])} submitted."]
    if noun == "row":
        parts[0] = (
            f"{_count(f['inputs'], 'input')} {_were(f['inputs'])} submitted, giving {_count(n, 'row')}."
        )
    parts.append(
        f"{o['resolved']} ({_pct(o['resolved'], n)}%) {_were(o['resolved'])} matched, "
        f"{o['review']} ({_pct(o['review'], n)}%) need review, and "
        f"{o['unresolved']} ({_pct(o['unresolved'], n)}%) {_were(o['unresolved'])} not matched."
    )
    step_errors = sum(step.get("errors", 0) for step in f.get("steps", []))
    if o["error"]:
        parts.append(f"{_count(o['error'], noun)} ended with an error.")
    elif step_errors:
        parts.append(
            f"No {noun} ended with an error, but {_count(step_errors, 'lookup')} "
            f"returned an error and left a field empty (Table 3)."
        )
    else:
        parts.append("No step returned an error.")
    filled = [
        f"{field['type']} {field['with_value']} ({_pct(field['with_value'], f['matched'])}%)"
        for field in f["fields"]
    ]
    if f["matched"] and filled:
        parts.append(
            f"Among the {_count(f['matched'], 'matched ' + noun)}, values were found for: "
            f"{', '.join(filled)}."
        )
    return " ".join(parts)


def field_sentence(field: dict[str, Any]) -> str:
    n = field["with_value"]
    view = field["view"]
    if view == "empty":
        return "No input has a value."
    if view == "category":
        total = sum(c for _, c in field["counts"])
        parts = ", ".join(f"{v} {c} ({_pct(c, total)}%)" for v, c in field["counts"])
        return f"{n} inputs have a value. {parts}."
    if view == "list":
        low, high = field["range"]
        common = ", ".join(f"{v} ({c})" for v, c in field["common"])
        return (
            f"{n} inputs have at least one value: median {field['median']:g} per input, "
            f"range {low}–{high}. Most frequent: {common}."
        )
    if view == "hierarchy":
        top = ", ".join(f"{name} {count}" for name, count in field["top"])
        return f"{str(field['levels'][0]).capitalize()}: {top}."
    if view == "number":
        return (
            f"{n} inputs have a value: minimum {field['min']:g}, median "
            f"{field['median']:g}, maximum {field['max']:g}."
        )
    return f"{n} inputs have a value; {field.get('distinct', n)} distinct."


def methods_text(f: dict[str, Any]) -> str:
    o, noun = f["outcomes"], f.get("noun", "input")
    have = ", ".join(f["have"]) or "inputs"
    bw_ref = len(f["references"])
    when = f" on {f['date']}" if f["date"] else ""
    text = [
        (
            f"Inputs of type {have} (n = {f['inputs']}) were processed with Braidworks "
            f"{braidworks_version()} [{bw_ref}]{when}."
        )
    ]
    by_source: dict[str, list[str]] = {}
    for field in f["requested"]:
        if field["source"]:
            by_source.setdefault(field["source"], []).append(field["type"])
    reads: dict[str, list[str]] = {}  # one sentence per source, however many backends
    for source in f["sources"]:
        phrase = _BACKEND_PHRASES.get(source["backend"], f"its {source['backend']} backend")
        if source["backend"] == "local" and source["version"] != "not recorded":
            phrase += f" (version {source['version']})"
        reads.setdefault(source["weaver"], [])
        if phrase not in reads[source["weaver"]]:
            reads[source["weaver"]].append(phrase)
    for source in {s["weaver"]: s for s in f["sources"]}.values():
        types = by_source.get(source["weaver"])
        if not types:
            continue
        ref = f" [{source['number']}]" if source["number"] else ""
        how = " and ".join(reads[source["weaver"]])
        text.append(
            f"{', '.join(types)} {_were(len(types))} retrieved from {source['name']}{ref} "
            f"through {how}."
        )
    text.append(f"{_count(o['resolved'], noun)} {_were(o['resolved'])} matched.")
    if o["review"]:
        text.append(
            f"{o['review']} matched more than one candidate and {_were(o['review'])} left "
            "for review."
        )
    text.append("The run record is provided as an RO-Crate (Supplementary File S1).")
    return " ".join(text)


def limitation_texts(f: dict[str, Any]) -> list[str]:
    out = []
    noun = f.get("noun", "input")
    review = f["outcomes"]["review"]
    if review:
        out.append(
            f"{_count(review, noun)} {'awaits' if review == 1 else 'await'} a choice and "
            f"{'is' if review == 1 else 'are'} excluded from Section 3. Their candidates are "
            "listed in Appendix A."
        )
    mixed = {s: by for s, by in f.get("backends", {}).items() if len(by) > 1}
    for source, by in sorted(mixed.items()):
        parts = ", ".join(f"{n} from {backend}" for backend, n in sorted(by.items()))
        out.append(
            f"{source} answered {parts}, so this run mixes its local copy with live data. "
            "The sources column of each row says which answered it, and why it fell back."
        )
    skipped = sum(step["skipped"] for step in f["steps"])
    if skipped:
        out.append(
            f"Some steps were not run for {_count(skipped, noun)} because an earlier step "
            "found nothing to pass on (Table 3, Not run). Their missing values say nothing "
            "about those sources."
        )
    out.append(
        "Otherwise a missing value means the source holds no record for the input. It is "
        "not a lookup failure; failures are counted as errors in Table 3."
        if skipped
        else "A missing value means the source holds no record for the input. It is not a "
        "lookup failure; failures are counted as errors in Table 3."
    )
    if f["incomplete_lists"]:
        n = f["incomplete_lists"]
        out.append(
            f"{_count(n, 'list')} {'is' if n == 1 else 'are'} incomplete: the source returned "
            "fewer items than it reports. They are marked in the data with the number "
            "returned and the total."
        )
    return out


# --- HTML ------------------------------------------------------------------------------

_CSS = """
body{margin:0;background:#ECECE8}
a{color:#1A4F7A}a:hover{color:#0F3352}
article{max-width:760px;margin:40px auto 80px;background:#fff;padding:64px 72px;
font-family:'Source Serif 4',Georgia,'Times New Roman',serif;font-size:16px;line-height:1.6;
color:#141414;display:flex;flex-direction:column;gap:22px}
section{display:flex;flex-direction:column;gap:14px}
.t{border-collapse:separate;border-spacing:0;width:100%;
font-family:'Source Sans 3','Helvetica Neue',Arial,sans-serif;font-size:13.5px}
.t th,.t td{padding:5px 8px;text-align:left;vertical-align:top}
.t thead th{font-weight:600;border-top:1.5px solid #111;border-bottom:1px solid #111}
.t tbody tr:last-child td{border-bottom:1.5px solid #111}
.n{text-align:right!important}
code{font-family:'Source Code Pro',Menlo,Consolas,monospace;font-size:12.5px}
h1{margin:0;font-size:30px;line-height:1.2;font-weight:600}
h2{font-size:21px;font-weight:600;margin:0}
h3{font-size:16.5px;font-weight:600;font-style:italic;margin:0}
p{margin:0;text-align:justify;hyphens:auto}
.cap,.meta{font-family:'Source Sans 3','Helvetica Neue',Arial,sans-serif;font-size:13px;
line-height:1.45;color:#333;text-align:left}
.summary{border-top:1px solid #111;border-bottom:1px solid #111;padding:16px 0;gap:10px}
.label{font-family:'Source Sans 3',Arial,sans-serif;font-size:12px;letter-spacing:.06em;
text-transform:uppercase;color:#555;text-align:left}
.methods{background:#F5F5F2;padding:16px 18px}
.route{display:flex;flex-wrap:wrap;align-items:center;gap:6px;
font-family:'Source Sans 3',Arial,sans-serif;font-size:13px}
.route span.s{border:1px solid #555;padding:4px 8px}
.tools{display:flex;gap:10px;align-items:center;flex-wrap:wrap;
font-family:'Source Sans 3',Arial,sans-serif;font-size:14px}
.tools input,.tools select{height:36px;border:1px solid #999;font:inherit;padding:0 8px}
@media (max-width:720px){article{padding:32px 20px;margin:0}}
@media print{body{background:#fff}article{padding:0;margin:0;max-width:none}
section.page{break-before:page}.noprint{display:none!important}
a[href^="http"]::after{content:" <" attr(href) ">";font-size:11px;color:#555}}
"""

_SCRIPT = """
(function(){
var data=JSON.parse(document.getElementById('rows').textContent);
var cols=data.cols,rows=data.rows,prefixes=data.prefixes,per=PAGE_ROWS,page=0;
var body=document.getElementById('rowsbody'),q=document.getElementById('q'),
st=document.getElementById('st'),info=document.getElementById('pageinfo');
function esc(s){return String(s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function one(t,v){var s=(v&&typeof v==='object')?(v.name||v.id||JSON.stringify(v)):String(v);
 return prefixes[t]&&s.indexOf(':')>0?'<a href="https://bioregistry.io/'+encodeURIComponent(s)+'"><code>'+esc(s)+'</code></a>':esc(s);}
function cell(t,v){if(v===null||v===undefined||v==='')return '';
 if(Array.isArray(v)){var h=v.slice(0,2).map(function(x){return one(t,x);}).join(', ');
  return v.length>2?h+' (+'+(v.length-2)+')':h;}return one(t,v);}
function shown(){var text=q.value.toLowerCase(),s=st.value;
 return rows.filter(function(r){return (!s||r.status===s)&&(!text||JSON.stringify(r).toLowerCase().indexOf(text)>=0);});}
function draw(){var list=shown(),start=page*per,end=Math.min(start+per,list.length);
 body.innerHTML=list.slice(start,end).map(function(r){return '<tr>'+cols.map(function(c){return '<td>'+cell(c,r[c])+'</td>';}).join('')+'</tr>';}).join('');
 info.textContent=list.length?'Rows '+(start+1)+'–'+end+' of '+list.length:'No rows';
 document.getElementById('prev').disabled=page===0;document.getElementById('next').disabled=end>=list.length;}
q.oninput=st.onchange=function(){page=0;draw();};
document.getElementById('prev').onclick=function(){page--;draw();};
document.getElementById('next').onclick=function(){page++;draw();};
var copy=document.getElementById('copy');if(copy)copy.onclick=function(){
 navigator.clipboard.writeText(document.getElementById('methods').textContent);copy.textContent='Copied';};
draw();})();
""".replace("PAGE_ROWS", str(PAGE_ROWS))


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _table(caption: str, head: list[tuple[str, str, bool]], body: list[list[str]]) -> str:
    """A numbered three-rule table; ``head`` is ``(label, width%, numeric)``; cells are HTML."""
    ths = "".join(
        f'<th scope="col" style="width:{w}"{' class="n"' if num else ""}>{_e(label)}</th>'
        for label, w, num in head
    )
    trs = "".join(
        "<tr>"
        + "".join(
            f"<td{' class="n"' if head[i][2] else ''}>{cell}</td>" for i, cell in enumerate(row)
        )
        + "</tr>"
        for row in body
    )
    return (
        f'<p class="cap">{caption}</p><div style="overflow-x:auto"><table class="t">'
        f"<thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table></div>"
    )


def _link_curie(value: str, prefixes: set[str]) -> str:
    if ":" in value and value.split(":", 1)[0] in prefixes:
        return f'<a href="https://bioregistry.io/{_e(value)}"><code>{_e(value)}</code></a>'
    return _e(value)


def _completeness_svg(f: dict[str, Any]) -> str:
    fields, matched = f["fields"], max(f["matched"], 1)
    height = 30 * len(fields) + 40
    bars = []
    for i, field in enumerate(fields):
        y = 10 + 30 * i
        width = round(400 * field["with_value"] / matched)
        bars.append(
            f'<text x="190" y="{y + 12}" text-anchor="end">{_e(field["type"])}</text>'
            f'<rect x="200" y="{y}" width="{width}" height="16" fill="#1A4F7A"></rect>'
            f'<rect x="{200 + width}" y="{y}" width="{400 - width}" height="16" fill="#D3DEE8"></rect>'
            f'<text x="606" y="{y + 12}">{field["with_value"]}</text>'
        )
    axis = height - 22
    label = "; ".join(f"{x['type']} {_pct(x['with_value'], matched)}%" for x in fields)
    return (
        f'<svg viewBox="0 0 660 {height}" role="img" aria-label="Inputs with a value per field: '
        f'{_e(label)}" style="width:100%;height:auto;font-family:Arial,sans-serif;font-size:12px">'
        + "".join(bars)
        + f'<line x1="200" y1="{axis}" x2="600" y2="{axis}" stroke="#888"></line>'
        f'<g fill="#555" text-anchor="middle"><text x="200" y="{axis + 16}">0</text>'
        f'<text x="400" y="{axis + 16}">50%</text><text x="600" y="{axis + 16}">100%</text></g></svg>'
    )


def _payload_json(data: Any) -> str:
    """JSON for a ``<script type="application/json">``: no ``<`` can open a tag."""
    return json.dumps(data, ensure_ascii=False, default=str).replace("<", "\\u003c")


def _hierarchy_html(field: dict[str, Any], number: int, prefixes: set[str]) -> str:
    """A hierarchy field: its first level in a sentence, its second level in a table."""
    levels = [str(level) for level in field["levels"]]
    level2 = levels[1]
    third = levels[2] if len(levels) > 2 else ""
    shown = field["groups"][:10]
    text = (
        f"<p>{_e(field_sentence(field))} Table {number} lists each {_e(level2)} with the most "
        "inputs" + (f" and its largest {_e(third)} values" if third else "") + ".</p>"
    )
    return text + _table(
        f"<strong>Table {number}.</strong> Inputs per {_e(level2)} "
        f"(top {len(shown)} of {len(field['groups'])}).",
        [
            (level2.capitalize(), "38%", False),
            ("Inputs", "14%", True),
            (f"Largest {third}".strip(), "48%", False),
        ],
        [
            [_e(name), str(count), _e(", ".join(f"{c} {k}" for c, k in children))]
            for name, count, children in shown
        ],
    )


def _data_uri(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def render_html(result: Result, f: dict[str, Any] | None = None) -> str:
    """The report as one self-contained HTML page: no network, scripts inline."""
    from braidworks.core.excel_output import bibtex_text
    from braidworks.core.ro_crate import crate_zip

    f = f or report_facts(result)
    o, n = f["outcomes"], f["rows"]
    prefixes = set(f["standards"].values())
    tables = iter(range(1, 100))
    figures = iter(range(1, 100))
    out: list[str] = []
    add = out.append

    when = f"{(f['started'] or '')[11:19]}–{(f['finished'] or '')[11:19]} UTC"
    run = f"Run <code>{_e(f['run_id'])}</code>, " if f["run_id"] else ""
    add(
        f'<header style="display:flex;flex-direction:column;gap:12px">'
        f'<p class="meta">Braidworks run report, {_e(f["date"])}</p><h1>{_e(f["title"])}</h1>'
        f'<p class="meta">{f["inputs"]} inputs. {run}{_e(when)}.</p></header>'
    )
    add(
        f'<section class="summary"><p class="label">Summary</p><p>{_e(summary_text(f))}</p></section>'
    )

    t1 = next(tables)
    add(
        f"<section><h2>1. Query</h2><p>The input consisted of {f['inputs']} values of type "
        f"<code>{_e(', '.join(f['have']))}</code>. {len(f['want'])} fields were requested. "
        f"Table {t1} lists each field with the source that supplies it.</p>"
        + _table(
            f"<strong>Table {t1}.</strong> Requested fields.",
            [("Field", "30%", False), ("Source", "20%", False), ("Description", "50%", False)],
            [
                [f"<code>{_e(r['type'])}</code>", _e(r["source"]), _e(r["description"])]
                for r in f["requested"]
            ],
        )
        + "</section>"
    )

    t2, t3 = next(tables), next(tables)
    skipped = any(step["skipped"] for step in f["steps"])
    fig1 = next(figures)
    parts = [
        (
            f'<section class="page"><h2>2. Run results</h2><p>The run took {_duration(f["seconds"])}. '
            f"Table {t2} gives the outcome for each input."
            + (
                " Inputs with more than one candidate were paused at that step and not "
                "passed to later steps."
                if f["paused"]
                else ""
            )
            + "</p>"
        ),
        _table(
            f"<strong>Table {t2}.</strong> Outcome per input.",
            [
                ("Outcome", "30%", False),
                ("Inputs", "14%", True),
                ("%", "12%", True),
                ("Definition", "44%", False),
            ],
            [[label, str(o[key]), _pct(o[key], n), meaning] for key, label, meaning in _OUTCOMES],
        ),
        (
            f"<p>Table {t3} lists the steps in the order they ran. Found: the source returned a "
            "value. Nothing found: the source answered and holds no record for the input. "
            "Review: more than one candidate.</p>"
        ),
        _table(
            f"<strong>Table {t3}.</strong> Results per step.",
            [
                ("Step", "30%", False),
                ("Asked", "10%", True),
                ("Found", "10%", True),
                ("Nothing found", "13%", True),
                ("Review", "10%", True),
                ("Errors", "8%", True),
                *([("Not run", "9%", True)] if skipped else []),
                ("Time", "10%", True),
            ],
            [
                [
                    f"{_e(s['step'])}" + (f" ({_e(s['backend'])})" if s["backend"] else ""),
                    str(s["asked"]),
                    str(s["found"]),
                    str(s["nothing"]),
                    str(s["review"]),
                    str(s["errors"]),
                    *([str(s["skipped"])] if skipped else []),
                    _duration(s["seconds"]),
                ]
                for s in f["steps"]
            ],
        ),
        (
            f"<p>Figure {fig1} shows the completeness of each requested field among the "
            f"{f['matched']} matched inputs.</p>"
        ),
        (
            f'<figure style="margin:0;display:flex;flex-direction:column;gap:8px">{_completeness_svg(f)}'
            f'<figcaption class="cap"><strong>Figure {fig1}.</strong> Inputs with a value per field '
            f"(n = {f['matched']} matched inputs). Dark: value present. Light: source holds no "
            "record. Inputs awaiting review are not included.</figcaption></figure>"
        ),
    ]
    if f["warnings"]:
        t4 = next(tables)
        parts.append(
            f"<p>{len(f['warnings'])} warning types were recorded (Table {t4}). Values not "
            "affected by a warning are kept.</p>"
            + _table(
                f"<strong>Table {t4}.</strong> Warnings.",
                [("Warning", "82%", False), ("Inputs", "18%", True)],
                [[_e(message), str(count)] for message, count in f["warnings"][:20]],
            )
        )
    if f["errors"]:
        te = next(tables)
        parts.append(
            f"<p>Table {te} lists the errors sources returned, grouped by message.</p>"
            + _table(
                f"<strong>Table {te}.</strong> Errors.",
                [("Message", "82%", False), ("Lookups", "18%", True)],
                [[_e(message), str(count)] for message, count in f["errors"][:20]],
            )
        )
    add("".join(parts) + "</section>")

    section3 = [
        (
            f'<section class="page"><h2>3. Data summary</h2><p>Values in this section are '
            f"computed over the {f['matched']} matched inputs.</p>"
        )
    ]
    detailed, rest = f["fields"][:DETAILED_FIELDS], f["fields"][DETAILED_FIELDS:]
    for i, field in enumerate(detailed, 1):
        section3.append(f"<h3>3.{i} <code>{_e(field['type'])}</code></h3>")
        sentence = field_sentence(field)
        if field["view"] == "hierarchy":
            section3.append(_hierarchy_html(field, next(tables), prefixes))
        elif field["view"] == "list" and field["prefix"]:
            head, _, _ = sentence.partition(" Most frequent: ")
            common = ", ".join(f"{_link_curie(v, prefixes)} ({c})" for v, c in field["common"])
            section3.append(f"<p>{_e(head)} Most frequent: {common}.</p>")
        else:
            section3.append(f"<p>{_e(sentence)}</p>")
    if rest:
        tn = next(tables)
        section3.append(
            f"<h3>3.{len(detailed) + 1} Remaining fields</h3><p>Fields beyond the first "
            f"{DETAILED_FIELDS} are summarised in Table {tn}.</p>"
            + _table(
                f"<strong>Table {tn}.</strong> Remaining fields.",
                [
                    ("Field", "36%", False),
                    ("Inputs with a value", "22%", True),
                    ("Summary", "42%", False),
                ],
                [
                    [f"<code>{_e(x['type'])}</code>", str(x["with_value"]), _e(field_sentence(x))]
                    for x in rest
                ],
            )
        )
    add("".join(section3) + "</section>")

    add(
        "<section><h2>4. Limitations</h2>"
        + "".join(f"<p>{_e(text)}</p>" for text in limitation_texts(f))
        + "</section>"
    )

    fig2, t_src, t_set = next(figures), next(tables), next(tables)
    route = '<span aria-hidden="true">→</span>'.join(
        [f'<span class="s">{_e(", ".join(f["have"]))}</span>']
        + [f'<span class="s">{_e(s["step"])}</span>' for s in f["steps"]]
    )
    add(
        f'<section class="page"><h2>5. Provenance</h2><p>The route in Figure {fig2} was planned '
        "from the requested fields. Sources read from a local copy return the same values "
        "when the run is repeated against that copy; sources read from a web service can "
        f"change between runs. Table {t_src} gives the version of each source and Table "
        f"{t_set} the software and settings.</p>"
        f'<figure style="margin:0;display:flex;flex-direction:column;gap:8px"><div class="route">{route}</div>'
        f'<figcaption class="cap"><strong>Figure {fig2}.</strong> Route of the run. Results per '
        f"step are in Table {t3}.</figcaption></figure>"
        + _table(
            f"<strong>Table {t_src}.</strong> Sources read.",
            [
                ("Source", "24%", False),
                ("Version read", "40%", False),
                ("Licence", "16%", False),
                ("Reference", "20%", False),
            ],
            [
                [
                    _e(s["name"]),
                    f"{_e(s['backend'])}: <code>{_e(s['version'])}</code>",
                    _e(s["licence"]),
                    f"[{s['number']}]" if s["number"] else "",
                ]
                for s in f["sources"]
            ],
        )
        + _table(
            f"<strong>Table {t_set}.</strong> Software and settings.",
            [("Setting", "40%", False), ("Value", "60%", False)],
            [[_e(k), _e(v)] for k, v in f["settings"]],
        )
        + "</section>"
    )

    bib = bibtex_text(result).encode("utf-8")
    add(
        f'<section><h2>6. Methods text</h2><p class="methods" id="methods">{_e(methods_text(f))}</p>'
        f'<p class="meta noprint"><button type="button" id="copy">Copy text</button> '
        f'<a download="results.bib" href="{_data_uri(bib, "application/x-bibtex")}">Download BibTeX</a></p></section>'
    )
    add(
        '<section id="ref"><h2>References</h2><ol style="margin:0;padding-left:28px;font-size:14.5px">'
        + "".join(
            f'<li>{_e(text)} <a href="{_e(link)}">{_e(link)}</a></li>'
            if str(link).startswith(("https://", "http://"))
            else f"<li>{_e(text)} {_e(link or '')}</li>".replace(" </li>", "</li>")
            for text, link in f["references"]
        )
        + "</ol></section>"
    )

    cols = ["input", "status", *f["want"]]
    payload = _payload_json(
        {
            "cols": cols,
            "rows": [{c: row.get(c) for c in cols} for row in f["exported"]],
            "prefixes": dict(f["standards"].items()),
        }
    )
    options = "".join(
        f'<option value="{key}">{label} ({o[key]})</option>'
        for key, label, _ in _OUTCOMES
        if o[key]
    )
    review_rows = "".join(
        f"<tr><td>{_e(item.input)}</td><td>"
        + _e(
            "; ".join(
                ", ".join(f"{k}={v}" for k, v in c["values"].items()) for c in item.candidates
            )
        )
        + "</td></tr>"
        for item in result.review
    )
    candidates = (
        '<p>Inputs that need review and their candidates:</p><table class="t"><thead><tr>'
        '<th scope="col" style="width:30%">Input</th><th scope="col" style="width:70%">Candidates</th>'
        f"</tr></thead><tbody>{review_rows}</tbody></table>"
        if review_rows
        else ""
    )
    head = "".join(f'<th scope="col">{_e(c)}</th>' for c in cols)
    add(
        '<section class="page" style="border-top:1px solid #111;padding-top:20px">'
        f"<h2>Appendix A. Results per input</h2><p>One row per input, {PAGE_ROWS} per page. "
        "Identifiers link to their record. The complete table is in the RO-Crate (Appendix B).</p>"
        f"{candidates}"
        '<div class="tools noprint"><label for="q">Search</label><input id="q" type="search">'
        f'<label for="st">Show</label><select id="st"><option value="">All ({n})</option>{options}</select>'
        '<button type="button" id="prev">Previous</button><span id="pageinfo"></span>'
        '<button type="button" id="next">Next</button></div>'
        f'<div style="overflow-x:auto"><table class="t"><thead><tr>{head}</tr></thead>'
        '<tbody id="rowsbody"></tbody></table></div>'
        f'<script type="application/json" id="rows">{payload}</script>'
    )
    crate = crate_zip(result)
    add(
        "<h2>Appendix B. Files</h2><p>The "
        f'<a download="results.crate.zip" href="{_data_uri(crate, "application/zip")}">'
        "RO-Crate</a> (RO-Crate 1.3, Process Run Crate 0.6) holds the data as CSV, the "
        "sources and the references, with a description of the run. References only: "
        f'<a download="results.bib" href="{_data_uri(bib, "application/x-bibtex")}">BibTeX</a>.'
        "</p></section>"
    )
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_e(f['title'])}: Braidworks run report</title><style>{_CSS}</style></head>"
        f"<body><article>{''.join(out)}</article><script>{_SCRIPT}</script></body></html>\n"
    )


# --- Markdown --------------------------------------------------------------------------


def _md_table(head: list[str], rows: list[list[str]]) -> str:
    def clean(cell: str) -> str:
        return str(cell).replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(clean(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def render_markdown(result: Result, f: dict[str, Any] | None = None) -> str:
    """The report as Markdown: the same sections, without the per-input appendix."""
    f = f or report_facts(result)
    o, n = f["outcomes"], f["rows"]
    out = [f"# {f['title']}", "", f"Braidworks run report, {f['date']}.", "", summary_text(f), ""]
    out += [
        "## 1. Query",
        "",
        _md_table(
            ["Field", "Source", "Description"],
            [[r["type"], r["source"], r["description"]] for r in f["requested"]],
        ),
        "",
    ]
    out += [
        "## 2. Run results",
        "",
        f"The run took {_duration(f['seconds'])}.",
        "",
        _md_table(
            ["Outcome", "Inputs", "%"],
            [[label, str(o[k]), _pct(o[k], n)] for k, label, _ in _OUTCOMES],
        ),
        "",
        _md_table(
            ["Step", "Asked", "Found", "Nothing found", "Review", "Errors", "Time"],
            [
                [
                    s["step"],
                    s["asked"],
                    s["found"],
                    s["nothing"],
                    s["review"],
                    s["errors"],
                    _duration(s["seconds"]),
                ]
                for s in f["steps"]
            ],
        ),
        "",
    ]
    if f["warnings"]:
        out += [_md_table(["Warning", "Inputs"], [[m, str(c)] for m, c in f["warnings"][:20]]), ""]
    out += ["## 3. Data summary", ""]
    for i, field in enumerate(f["fields"], 1):
        out += [f"### 3.{i} {field['type']}", "", field_sentence(field), ""]
    out += ["## 4. Limitations", "", *[f"{t}\n" for t in limitation_texts(f)]]
    out += [
        "## 5. Provenance",
        "",
        _md_table(
            ["Source", "Version read", "Licence", "Reference"],
            [
                [
                    s["name"],
                    f"{s['backend']}: {s['version']}",
                    s["licence"],
                    f"[{s['number']}]" if s["number"] else "",
                ]
                for s in f["sources"]
            ],
        ),
        "",
        _md_table(["Setting", "Value"], [list(x) for x in f["settings"]]),
        "",
    ]
    out += ["## 6. Methods text", "", methods_text(f), "", "## References", ""]
    out += [f"{i}. {text} {link}".rstrip() for i, (text, link) in enumerate(f["references"], 1)]
    return "\n".join(out) + "\n"

# Wikipedia: capability matrix (#463, #478)

Checked 2026-12-25. Every call, with its decision and reason, is in
[`weavers/wikipedia_weaver/upstream.toml`](../../../../weavers/wikipedia_weaver/upstream.toml).

## Calls

Wikimedia's Analytics API publishes no definition; its endpoints are listed by hand from
its [reference](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/),
by the names it gives them (the paths are inside interactive widgets): **13 calls**,
1 used, 2 later, 10 skip. Local data: monthly page view dumps (`braidworks setup wikipedia`).

| Decision | What |
| --- | --- |
| used | page views for a page |
| later | page counts from before 2015; edits per page |
| skip | project totals, rankings, editor statistics, media files, Commons |

No add: page views for a page are what this source is for. ToolUniverse has Wikipedia
search, summary and content tools (prose, not measurements); a page summary is not
planned here.

## Add list for #478

None.

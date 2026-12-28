# Use the browser

Task recipes for the browser interface. New to it? Work through
[your first query in the browser](../tutorials/first-query-in-the-browser.md) first.
You need the [browser extra installed](install.md#start-the-browser) with the sources
you use; their API or local-data prerequisites still apply.

## Start the browser

From the checkout, run `uv run braidworks serve` and open the address it prints.

If the port is taken (often an earlier server still running), `serve` says so and
exits without printing an address. Stop the other one with `make serve-stop`, or pass
another port: `uv run braidworks serve --port 8766`.

## Run a query

The browser has three views, listed at the top: **Look up**, **Sources** and **Saved**.
On **Look up**, the query reads as a sentence: "Look up *your IDs* as *their type* and
return *fields*". Click each part to fill it in.

1. Click the IDs button (it reads **0 IDs** at first) and paste your IDs, one per line.
   Commas and semicolons also separate IDs; spaces do not, so names such as
   `Escherichia coli` stay one ID. Click **Done**.
2. Click the type button and choose the input type. The most widely accepted one is
   preselected; search the list to see every type.
3. Click **+ Add field**, search for fields in plain words and tick them. Results are
   grouped by source, nearest first, and each field says how many steps it takes. Fields
   no route reaches from your type are greyed out with "no route from …".
4. Under **Route**, check the steps the query will take. If the route has options, such
   as UniProt's `organism` for gene symbols, open **Options for this route** and set
   them.
5. Click **Get fields** (it reads, for example, **Get 3 fields for 3 IDs**).

Each row of the table is one ID, labelled by what you pasted, with its status, each
value (lists show their size, such as "321 in total" or "25 of 312"), and the fields
still **Missing**. Read [what a lookup result establishes](../explanation/result-meaning.md)
before drawing conclusions from an `unresolved` row.

## Look up fields for every member of a list

Some sources return a list for one ID, such as every ortholog of a gene, every child
taxon or every AlphaFold model of a protein. To get your fields for each member:

1. Click **+ Follow a list** on the "for each" line. The card lists the lists the
   installed sources can return, nearest first; ones your input type cannot reach are
   greyed out.
2. Tick one (you can follow more than one, in order), then click **Done**.
3. Add fields as usual. They are searched from the list's members, so the field card
   shows what each member can give.
4. Click **Get fields**. Each member becomes its own row, and the **From** column shows
   the ID it came from.

Following a list fetches every member unless **Settings** → **When a step returns a
list** is set to **Follow the first few**. It is the same as `--for-each` on the
[command line](follow-related-entities.md). On **Sources**, a capability that returns a
list has a **Follow each … in Look up** button that sets this up for you.

## Process a batch from a file

Open the IDs card and click **Upload a list or a table**:

- A `.txt` file with one ID per line fills the box.
- A `.csv`, `.tsv` or Excel `.xlsx` file is used as a table. Choose the sheet (Excel),
  then for each column the field it holds; columns left on **skip** are not read, and a
  header that already names a field is chosen for you. Rows can start from different
  fields, empty cells are absent inputs, and gene symbols Excel turned into dates are
  read as Excel shows them. A formula cell Excel never calculated has no value to read:
  the column picker names those cells, and they are read as blank unless you open and
  save the file in Excel first. Click **Use pasted IDs instead** to go back.

Duplicate rows stay separate rows. Batches follow the same rules as the
[command line](process-a-batch.md).

## Review paused matches

A row whose match was ambiguous (or that a source flagged for a check) is shown as
`review`, with its candidates and their confidence.

1. For each paused row, click **Choose** on a candidate, **Accept** a flagged match, or
   **Reject** the row.
2. Click **Resume**. Only the rows you decided continue; undecided rows stay paused, so
   you can decide them later.

The server keeps paused results while it runs (the most recent 32). After a restart,
run the query again, or save a resumable run (below) to keep paused rows on disk.

## Filter, download and cite the results

- Click a status count, such as **1 unresolved**, to show only those rows; click it
  again to show all.
- To download, choose a format (CSV, TSV, Excel or JSON) and tick the parts: **Results**
  (the table), **Sources** (when it ran, the route, each source's version, the
  references) and **Citations (BibTeX)**. One part downloads as that file; several come
  as one `.zip`. Excel keeps Results and Sources as two sheets. The files are what
  `result.save(...)` writes in Python and `braidworks get --out ... --include ...` on the
  command line, for the same query.
- Tick **IDs as CURIEs** to show and download identifiers with their standard prefix
  (`NCBITaxon:9606`); see [standard identifiers](../reference/standard-identifiers.md).
- Tick **As an RO-Crate** to download the chosen parts as one `.zip` with a standard
  description of the run: what was asked, when, and each source's version, licence and
  citation. It is what `result.to_crate()` writes in Python and `--crate` on the command
  line.
- **Report** downloads a report of the run as one HTML page: what was asked, what came
  back, the sources and a methods paragraph. It is what `result.to_report()` writes in
  Python and `--report` on the command line.
- **Sources to cite** lists each source the results drew on, with its licence and
  citation.
- **How this was answered** shows the route that ran, step by step, with how many rows
  each step found, did not match, skipped or failed. [How routes are planned](../explanation/how-routes-are-planned.md)
  explains it.

## Change settings

Click **Settings** at the top right. When a setting differs from its default, the button
shows how many have changed. Use it to:

| To | Set |
|---|---|
| Use only local databases, or only web APIs | **Where to look** |
| Take the best candidate instead of pausing | **Ambiguous matches** → Take the best match (the row stays marked) |
| Pause low-scoring matches for review | **Minimum confidence** |
| Get a row for every member of a list a later step needs | **When a step returns a list** → Follow every member (or the first few, with **How many to follow**) |
| Cap a large expansion | **Most rows in one run** |

## Cache lookups and keep resumable runs

Under **Settings**, set **Lookup cache file** (for example `data/lookups.sqlite`) to
reuse earlier answers, and **Saved runs file** (for example `data/runs.sqlite`,
optionally with a **Run name**) to keep each run on disk. A saved run's paused rows
resume from that file when you click **Resume**.

Paths are on the server's disk and must stay inside its data directory: the folder
`braidworks serve` was started in, or the one given with `--data-dir`. Paths outside it
are refused. Saved runs are listed under **Saved**; click **Review**, **Open results** or
**Continue** on one to load it into **Look up**. You can also use the
[command line](cache-and-resume.md). For cache lifetimes, leases and retention, see the
[storage reference](../reference/persistence.md).

## Save and reuse queries

1. Set up a query, click **Save query** and type a name.
2. It appears under **Saved** → **Your queries** in this browser, with its IDs, fields,
   options and settings. Click **Open** to load it; × deletes it.

**Saved** also lists the built-in examples (only those the installed sources can
answer) under **Examples**; click **Try it** to load one. Each card shows a small woven
picture of its route: each row is a step, each column a type it carries.

## Find a route between two keys

**Sources** shows every installed source as a grid. Columns are shared keys; rows are
what each source can do. A ring means the row needs that key; a filled square means it
returns it (a square with an outline returns a list).

In **Thread a route** (the default):

1. Click the name of the key you have at the top of the grid. It is marked **A**.
   Every key you can reach from it shows how many steps away it is, rows you cannot
   reach fade, and the panel on the right lists every reachable key, nearest first.
2. Hover over a key to preview its route, or click it (in the grid or in the list) to
   choose it. It is marked **B**, and the route is drawn as one thick thread through
   the grid.
3. Click **Use in Look up** to start a query from that key.

**Explore** shows what connects to a key or a capability instead: click one to see what
returns it and what needs it. Use the filter box and the domain buttons to narrow the
grid, **By source** to show one row per source, and **Clear** to reset. The old address
`/explore` opens this view.

## Add or remove a source

**Published sources**, at the top of **Sources**, lists every source Braidworks can
install: the core set and the add-ons, each with its licence and attribution rule.
**Add** installs one into the environment the server runs in, the same as
`braidworks sources add`, and **Remove** uninstalls it; the page then reloads with the
new set. A restricted licence (AGORA2's CC BY-NC 4.0) needs its box ticked first. A
source with local data still needs **Local data** › **Set up** afterwards.

A server reachable from other machines (`--host` other than localhost) installs
nothing: the panel shows the command to run on it instead.

For integrations that call the server over HTTP, use [the endpoint reference](../reference/browser.md).

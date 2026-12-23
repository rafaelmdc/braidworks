# Maintain a weaver

Look after one source once it is built: answer the issues the weekly watch opens, keep
its baselines current, and retire it if its provider shuts down. To build a new source,
see [implement a weaver](implement-a-weaver.md).

## Take on a source

Each source has an owner in [`.github/CODEOWNERS`](../../.github/CODEOWNERS). GitHub asks
the owner to review every pull request that changes the source. To take one on, open a
pull request that puts your GitHub name on its line.

Issues sized for one source are labelled
[`good first issue`](https://github.com/rafaelmdc/braidworks/labels/good%20first%20issue).

## Keep the list of the provider's calls

`upstream.toml`, beside the spec, lists every call the provider offers and what was
decided about it: `used` (and by which capability), `add`, `skip` (with a reason) or
`later`. It also says when it was last compared with the provider (`checked`).

<!-- run: skip: real network, and the reader's own source -->
```bash
uv run weaverkit upstream --source <source>   # from the provider's API definition
```

The command keeps the decisions already made and marks new calls undecided; `verify`
fails until each one has a decision, and warns when the list is more than six months
old. For a provider without an API definition, list its calls by hand from its
documentation. The weekly watch logs calls the provider has added since.

## Answer the weekly watch

Every Monday the live workflow asks each source a few questions it knows the answers
to, and compares what came back with the source's recorded baseline in
`weavers/<source>_weaver/watch/`. When something has changed, it opens one issue per
source and keeps it up to date:

| Label | What happened | What to do |
| --- | --- | --- |
| `upstream-break` | a known answer failed, a download is gone, or the source has been unreachable for three weeks | fix the source, or retire it |
| `upstream-notice` | the answers changed shape, or the provider announced a shutdown, but answers still hold | fix it before it breaks |
| `upstream-release` | a newer release than the one this repository names | move the source to it |

The issue says what changed, field by field, and how to reproduce it. Start there:

<!-- run: skip: real network, and the reader's own source -->
```bash
make watch SOURCE=<source>
BRAIDWORKS_RUN_LIVE=1 make -C weavers/<source>_weaver test-live
```

The issue closes itself after two working weeks.

## Update the baselines after a change

When the source's answers change on purpose (you fixed it, or the provider added fields),
record new baselines and review them in a pull request:

<!-- run: skip: real network -->
```bash
make watch-record SOURCE=<source>
git diff weavers/<source>_weaver/watch/
```

Baselines hold field names and types, never values. A field that disappears from the
diff is one that answers no longer have.

## Retire a source

A provider sometimes shuts a service down for good. The watch then calls the source
**gone** after three unreachable weeks, and its issue proposes retiring it. A maintainer
decides, after checking the provider's own announcements
([where providers announce changes](../internal/upstream-notices.md)).

Add a `[[retired]]` table to the source's `weaver.spec.toml`:

```toml
[[retired]]
since = "2027-01-31"          # when it stopped working
reason = "the provider shut its API down"
backends = ["api"]            # leave out to retire the whole source
replacement = "other_source"  # optional: what covers it now
```

Then regenerate `vocab.py` ([safe regeneration](../../weaverkit/docs/safe-regeneration.md)),
patch-bump the source's version and run `make verify-weaver`. After the release:

- Routes leave the retired part out. A query that needs it says no source provides it.
- `braidworks doctor` shows when it retired, why, and what replaces it.
- A local copy keeps working when only the API retired, so set-up data and published
  snapshots stay usable.

Keep the source in the repository: results and archives that name it stay readable.
Retiring is a change in behaviour, so it goes in the source's changelog through the pull
request title, for example "Retire the PDBe API: the provider shut it down".

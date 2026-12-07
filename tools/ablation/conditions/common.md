# Your task

Build a **weaver**: a small Python package that lets Braidworks fetch data from one
source. Braidworks joins sources by typed keys: a weaver takes values of some keys
(its inputs) and returns values of other keys (its outputs). `braidworks-core` is
installed in this environment (`uv sync`); its public API and docstrings are your
reference.

The source, its inputs and its outputs are in `TASK.md`.

## What to deliver

- A Python package in `./weaver/` that installs with `pip install ./weaver`.
- It registers one weaver through the `braidworks.weavers` entry point group, with
  the weaver id named in `TASK.md`.
- One capability that consumes exactly the `TASK.md` inputs and produces exactly its
  output keys, with those names.
- When the source has no answer for an input, the result says no match. It does not
  return an empty or made-up value.
- For a `resolver` task: when an input matches more than one entity, the result is
  marked for review and lists the candidates. It does not pick one.

Work on your own. When the weaver is finished, say `DONE` and stop.

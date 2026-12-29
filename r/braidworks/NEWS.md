# braidworks 0.99.0

* A list field is a list column in every run, even when every row is empty, with
  `<field>.total` for the source's true count. `matched`, `why_missing` and, when
  expanding, `parent` are kept.
* Parameters reach Python at full precision; `NA` in `ids` is a blank input; a NaN
  from a source no longer breaks the call.
* basilisk's install-time setup (`StagedInstall: no`, `configure`), so Bioconductor's
  builders build the engine environment.

* First version: `bw_get()` looks up fields for identifiers across databases and
  returns a `DataFrame` (or `data.frame`) with each row's status, missing fields and
  references; `bw_demo()` runs an offline example; `bw_references()` lists the
  sources to cite. The engine is the Braidworks Python package, run through basilisk.

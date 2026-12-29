# braidworks for R

Look up fields for biological identifiers across databases, from R: the R client
for [Braidworks](https://github.com/rafaelmdc/braidworks). It returns a Bioconductor
`DataFrame` with one row per input, keeping whether each row resolved, was sent for
review or failed, which fields came back empty, and the sources to cite.

```r
# install.packages("remotes")
remotes::install_github("rafaelmdc/braidworks", subdir = "r/braidworks")

library(braidworks)
res <- bw_get(c("TP53", "BRCA1"), have = "protein.query",
              want = c("structure.pdb.ids", "go.term", "pathway.reactome.names"),
              organism = "9606")
```

The engine is the Braidworks Python package. basilisk installs it, with Python, the
first time it is needed, from the published release this version pins
(`braidworks==0.2.1`). **That release is not on PyPI yet**: until it is, set
`BRAIDWORKS_PYTHON` to the interpreter of a Python where braidworks is installed, such
as a development checkout's `.venv/bin/python`.

Each field that holds a list is a list column with `<field>.total`, the source's true
count when it gave more than came back. `matched` says what each input resolved to,
and `why_missing` why a field is empty. Review rows come back with status `"review"`;
deciding them from R is not offered yet.

The vignette, `vignette("braidworks")`, walks through the example.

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
first time it is needed. To use a Python where braidworks is already installed (for
example a development checkout), set `BRAIDWORKS_PYTHON` to its interpreter.

The vignette, `vignette("braidworks")`, walks through the example.

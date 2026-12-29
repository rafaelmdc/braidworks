## Through the Python engine: BRAIDWORKS_PYTHON, or basilisk's own environment.
## BRAIDWORKS_SKIP_ENGINE=true skips these (no engine on this machine).

skip_without_engine <- function() {
    skip_if(identical(Sys.getenv("BRAIDWORKS_SKIP_ENGINE"), "true"),
        "BRAIDWORKS_SKIP_ENGINE is set")
}

test_that("the offline demo comes back through JSON intact", {
    skip_without_engine()
    res <- bw_demo("proteins", as = "data.frame")
    expect_identical(res$input, c("TP53", "NOTAGENE"))
    expect_identical(res$status, c("resolved", "unresolved"))
    expect_true("structure.pdb.ids" %in% names(res))
    expect_gt(length(bw_references(res)), 0)
})

test_that("an unknown field is an error with Braidworks' explanation", {
    skip_without_engine()
    expect_error(bw_get("TP53", have = "protein.query", want = "no.such.field"),
                 "no.such.field")
})

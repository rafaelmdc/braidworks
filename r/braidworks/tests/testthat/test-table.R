## The table built from a result's JSON: pure R, no Python needed.

result <- list(
    summary = "2 inputs · 1 resolved · 1 unresolved · 0 need review · 0 errors",
    want = list("protein.name", "structure.pdb.ids"),
    rows = list(
        list(input = "TP53", row = 1L, status = "resolved",
             protein.name = "Cellular tumor antigen p53",
             structure.pdb.ids = list("2ahi", "1tup"), missing = list(),
             sources = "uniprot: api; pdbe: api"),
        list(input = "NOTAGENE", row = 2L, status = "unresolved",
             protein.name = NULL, structure.pdb.ids = NULL,
             missing = list("protein.name", "structure.pdb.ids"))
    ),
    references = list(
        list(source = "uniprot", citation = "doi:10.1093/nar/gkae1010")
    )
)

test_that("one row per input, in input order, with status and missing fields", {
    df <- braidworks:::.as_table(result, "data.frame")
    expect_s3_class(df, "data.frame")
    expect_identical(df$input, c("TP53", "NOTAGENE"))
    expect_identical(df$row, c(1L, 2L))
    expect_identical(df$status, c("resolved", "unresolved"))
    expect_identical(df$missing[[2]], c("protein.name", "structure.pdb.ids"))
    expect_identical(df$missing[[1]], character(0))
})

test_that("a single-valued field is a vector; a list field is a list column", {
    df <- braidworks:::.as_table(result, "data.frame")
    expect_identical(df[["protein.name"]], c("Cellular tumor antigen p53", NA))
    expect_true(is.list(df[["structure.pdb.ids"]]))
    expect_identical(df[["structure.pdb.ids"]][[1]], c("2ahi", "1tup"))
    expect_identical(df[["structure.pdb.ids"]][[2]], character(0))
})

test_that("a DataFrame keeps the summary, references and full result", {
    table <- braidworks:::.as_table(result, "DataFrame")
    expect_s4_class(table, "DataFrame")
    expect_identical(S4Vectors::metadata(table)$summary, result$summary)
    expect_identical(bw_references(table), result$references)
    plain <- braidworks:::.as_table(result, "data.frame")
    expect_identical(bw_references(plain), result$references)
})

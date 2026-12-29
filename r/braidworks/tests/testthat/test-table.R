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


## --- #441 review ---------------------------------------------------------

listed <- list(
    summary = "s", want = list("structure.pdb.ids", "protein.name"),
    list_fields = list("structure.pdb.ids"),
    list_totals = list(
        list(structure.pdb.ids = 321L), list(structure.pdb.ids = NULL)
    ),
    rows = list(
        list(input = "TP53", row = 1L, status = "resolved",
             matched = list(protein.uniprot.accession = "P04637"),
             structure.pdb.ids = list("2ahi", "1tup"), protein.name = "p53",
             missing = list(), sources = "pdbe: api"),
        list(input = "X", row = 2L, status = "unresolved",
             structure.pdb.ids = NULL, protein.name = NULL,
             missing = list("structure.pdb.ids", "protein.name"),
             why_missing = list(structure.pdb.ids = "no match"))
    ),
    references = list()
)

test_that("a list field is a list column even when every row is empty", {
    empty <- listed
    empty$rows <- list(listed$rows[[2]])
    empty$list_totals <- list(list(structure.pdb.ids = NULL))
    df <- braidworks:::.as_table(empty, "data.frame")
    expect_true(is.list(df[["structure.pdb.ids"]]))
    expect_identical(lengths(df[["structure.pdb.ids"]]), 0L)
})

test_that("a list's true total comes as <field>.total", {
    df <- braidworks:::.as_table(listed, "data.frame")
    expect_identical(df[["structure.pdb.ids.total"]], c(321L, NA))
    expect_identical(lengths(df[["structure.pdb.ids"]]), c(2L, 0L))
})

test_that("what each input matched, and why a field is missing, are kept", {
    df <- braidworks:::.as_table(listed, "data.frame")
    expect_identical(df$matched[[1]]$protein.uniprot.accession, "P04637")
    expect_identical(df$why_missing[[2]]$structure.pdb.ids, "no match")
    expect_true(is.na(df$sources[[2]]))
})

test_that("an all-empty single-valued field is a character NA column", {
    one <- listed
    one$rows <- list(listed$rows[[2]])
    df <- braidworks:::.as_table(one, "data.frame")
    expect_identical(df[["protein.name"]], NA_character_)
})

test_that("expanded rows keep their parent", {
    fanned <- listed
    fanned$rows[[1]]$parent <- "TP53"
    fanned$rows[[2]]$parent <- "TP53"
    df <- braidworks:::.as_table(fanned, "data.frame")
    expect_identical(df$parent, c("TP53", "TP53"))
})

test_that("the query keeps full precision and NA as null", {
    text <- braidworks:::.query_json(c(1, NA), "x", "y", NULL, "halt",
                                     list(min_score = 0.123456789))
    q <- jsonlite::fromJSON(text, simplifyVector = FALSE)
    expect_identical(q$parameters$min_score, 0.123456789)
    expect_null(q$ids[[2]])
})

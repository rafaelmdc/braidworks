#' Look up fields for identifiers across databases
#'
#' The R form of Python's `braidworks.get`: give the identifiers you have
#' and the fields you want, and Braidworks finds a route through the installed
#' sources.
#'
#' @param ids A character vector of identifiers (or a list).
#' @param have The field the identifiers are, for example `"protein.query"`
#'   for gene symbols or `"protein.uniprot.accession"`.
#' @param want A character vector of fields to return, for example
#'   `c("structure.pdb.ids", "go.term")`.
#' @param ... Per-query parameters, passed by name to every step that declares
#'   them, for example `organism = "9606"`.
#' @param sources Limit the lookup to these sources (a character vector), or
#'   `NULL` for all installed sources.
#' @param review `"halt"` (default) to send ambiguous matches for review, or
#'   `"allow_continue"` to take the best candidate and keep the flag.
#' @param as `"DataFrame"` (default) for an `S4Vectors::DataFrame`, or
#'   `"data.frame"` for a base data frame.
#'
#' @return One row per input, in input order: `input`, `row`, `status`
#'   (`"resolved"`, `"review"`, `"unresolved"` or `"error"`), each wanted field
#'   (a list column when a field holds several values), `missing` (the wanted
#'   fields that came back empty) and `sources`. A `DataFrame`'s `metadata()`,
#'   or a `data.frame`'s attributes, hold the `summary`, the `references` to
#'   cite and the full result as `json`.
#'
#' @examples
#' if (nzchar(Sys.getenv("BRAIDWORKS_PYTHON"))) {
#'     res <- bw_get(c("TP53", "BRCA1"), have = "protein.query",
#'                   want = "protein.uniprot.accession", organism = "9606")
#'     res[, c("input", "status", "protein.uniprot.accession")]
#' }
#' @export
bw_get <- function(ids, have, want, ..., sources = NULL, review = "halt",
    as = c("DataFrame", "data.frame")) {
    as <- match.arg(as)
    stopifnot(is.character(have), length(have) == 1L, is.character(want))
    review <- match.arg(review, c("halt", "allow_continue"))
    query <- list(
        ids = as.list(ids), have = have, want = as.list(want),
        sources = if (is.null(sources)) NULL else as.list(sources),
        review = review, parameters = .named(list(...))
    )
    text <- .in_python(.python_get, query = jsonlite::toJSON(
        query, auto_unbox = TRUE, null = "null"
    ))
    .as_table(jsonlite::fromJSON(text, simplifyVector = FALSE), as)
}

## An empty list that serialises as a JSON object ({}), not an array ([]).
.named <- function(x) {
    if (length(x) == 0L) {
        return(structure(list(), names = character(0)))
    }
    if (is.null(names(x)) || any(!nzchar(names(x)))) {
        stop("parameters in ... must be named, for example organism = \"9606\"")
    }
    x
}

## Runs in Python's process: the query and the answer cross as JSON text only.
.python_get <- function(query) {
    code <- paste(
        "import json, braidworks as bw",
        "def braidworks_r_get(text):",
        "    q = json.loads(text)",
        "    result = bw.get(q['ids'], have=q['have'], want=q['want'],",
        "                    sources=q['sources'], review=q['review'],",
        "                    **q['parameters'])",
        "    return json.dumps(result.to_json(), default=str)",
        sep = "\n"
    )
    main <- reticulate::py_run_string(code, convert = FALSE)
    reticulate::py_to_r(main$braidworks_r_get(as.character(query)))
}

#' Run an example query offline
#'
#' Runs one of Braidworks' canned examples on small samples bundled with the
#' sources, without the network: useful to check the installation.
#'
#' @param name `"proteins"` (TP53 across six sources, plus a deliberate miss),
#'   `"microbe"` or `"taxon"`.
#' @inheritParams bw_get
#' @return As [bw_get()].
#' @examples
#' if (nzchar(Sys.getenv("BRAIDWORKS_PYTHON"))) {
#'     bw_demo("proteins")
#' }
#' @export
bw_demo <- function(name = c("proteins", "microbe", "taxon"),
    as = c("DataFrame", "data.frame")) {
    name <- match.arg(name)
    as <- match.arg(as)
    text <- .in_python(.python_demo, name = name)
    .as_table(jsonlite::fromJSON(text, simplifyVector = FALSE), as)
}

.python_demo <- function(name) {
    code <- paste(
        "import json, braidworks as bw",
        "def braidworks_r_demo(name):",
        "    return json.dumps(bw.demo(name).to_json(), default=str)",
        sep = "\n"
    )
    main <- reticulate::py_run_string(code, convert = FALSE)
    reticulate::py_to_r(main$braidworks_r_demo(name))
}

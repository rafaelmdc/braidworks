#' Look up fields for identifiers across databases
#'
#' The R form of Python's `braidworks.get`: give the identifiers you have
#' and the fields you want, and Braidworks finds a route through the installed
#' sources.
#'
#' @param ids A character vector of identifiers (or a list). `NA` is a blank
#'   input: it comes back as an unresolved row.
#' @param have The field the identifiers are, for example `"protein.query"`
#'   for gene symbols or `"protein.uniprot.accession"`.
#' @param want A character vector of fields to return, for example
#'   `c("structure.pdb.ids", "go.term")`.
#' @param ... Per-query parameters, passed by name to every step that declares
#'   them, for example `organism = "9606"`. Python's other options of
#'   `braidworks.get` are passed by name too: `expand` (`"top"`, `"top:3"`,
#'   `"all"`), `for_each` and `min_confidence`.
#' @param sources Limit the lookup to these sources (a character vector), or
#'   `NULL` for all installed sources.
#' @param review `"halt"` (default) leaves an ambiguous match unresolved with
#'   status `"review"` and its candidates in the result's JSON;
#'   `"allow_continue"` takes the best candidate and keeps the flag. Deciding
#'   review rows from R is not offered yet: use Python or the browser.
#' @param as `"DataFrame"` (default) for an `S4Vectors::DataFrame`, or
#'   `"data.frame"` for a base data frame.
#'
#' @return One row per input, in input order (one per member when `expand`
#'   follows a list, with the input in `parent`): `input`, `row`, `status`
#'   (`"resolved"`, `"review"`, `"unresolved"` or `"error"`), each wanted field,
#'   `matched` (what the input resolved to), `missing` (the wanted fields that
#'   came back empty), `why_missing` and `sources`. A field that holds a list is
#'   a list column, with `<field>.total`: the source's true count when it gave
#'   more than came back, else `NA`. A `DataFrame`'s `metadata()`, or a
#'   `data.frame`'s `"braidworks"` attribute, hold the `summary`, the
#'   `references` to cite and the full result as `json`.
#'
#' @examples
#' res <- bw_get(c("TP53", "BRCA1"), have = "protein.query",
#'     want = "protein.uniprot.accession", organism = "9606")
#' res[, c("input", "status", "protein.uniprot.accession")]
#' @export
bw_get <- function(ids, have, want, ..., sources = NULL, review = "halt",
    as = c("DataFrame", "data.frame")) {
    as <- match.arg(as)
    stopifnot(is.character(have), length(have) == 1L, is.character(want),
        length(want) > 0L)
    review <- match.arg(review, c("halt", "allow_continue"))
    query <- .query_json(ids, have, want, sources, review, list(...))
    text <- .in_python(.python_get, query = query)
    .as_table(jsonlite::fromJSON(text, simplifyVector = FALSE), as)
}

## The query as JSON: full numeric precision, NA as null (a blank input).
.query_json <- function(ids, have, want, sources, review, parameters) {
    query <- list(
        ids = as.list(ids), have = have, want = as.list(want),
        sources = if (is.null(sources)) NULL else as.list(sources),
        review = review, parameters = .named(parameters)
    )
    jsonlite::toJSON(query, auto_unbox = TRUE, null = "null", na = "null",
        digits = NA)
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

## Python's side of every call: JSON text in, JSON text out. A non-finite number
## (NaN, Infinity) in a result becomes null; JSON has no such values.
.python_code <- paste(
    "import json, math, braidworks as bw",
    "def _finite(x):",
    "    if isinstance(x, float) and not math.isfinite(x):",
    "        return None",
    "    if isinstance(x, dict):",
    "        return {k: _finite(v) for k, v in x.items()}",
    "    if isinstance(x, (list, tuple)):",
    "        return [_finite(v) for v in x]",
    "    return x",
    "def braidworks_r_out(result):",
    "    return json.dumps(_finite(result.to_json()), default=str,",
    "                      allow_nan=False)",
    "def braidworks_r_get(text):",
    "    q = json.loads(text)",
    "    result = bw.get(q['ids'], have=q['have'], want=q['want'],",
    "                    sources=q['sources'], review=q['review'],",
    "                    **q['parameters'])",
    "    return braidworks_r_out(result)",
    "def braidworks_r_demo(name):",
    "    return braidworks_r_out(bw.demo(name))",
    sep = "\n"
)

## Runs in Python's process: only namespaced calls, as basilisk requires.
.python_get <- function(query) {
    main <- reticulate::py_run_string(.python_code, convert = FALSE)
    reticulate::py_to_r(main$braidworks_r_get(as.character(query)))
}

.python_demo <- function(name) {
    main <- reticulate::py_run_string(.python_code, convert = FALSE)
    reticulate::py_to_r(main$braidworks_r_demo(name))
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
#' bw_demo("proteins")
#' @export
bw_demo <- function(name = c("proteins", "microbe", "taxon"),
    as = c("DataFrame", "data.frame")) {
    name <- match.arg(name)
    as <- match.arg(as)
    text <- .in_python(.python_demo, name = name)
    .as_table(jsonlite::fromJSON(text, simplifyVector = FALSE), as)
}

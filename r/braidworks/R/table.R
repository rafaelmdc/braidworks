## The rows of a result's JSON as a table (one row per input).

## `x`, or `otherwise` when it is NULL.
.or <- function(x, otherwise) {
    if (is.null(x)) otherwise else x
}

.scalar <- function(x) {
    is.null(x) || (length(x) == 1L && !is.list(x))
}

## One column: a plain vector when every value is a single value, else a list.
.column <- function(values) {
    if (all(vapply(values, .scalar, logical(1)))) {
        filled <- Filter(Negate(is.null), values)
        empty <- NA
        if (length(filled)) {
            empty <- methods::as(NA, class(filled[[1]])[1])
        }
        return(unlist(lapply(values, function(v) if (is.null(v)) empty else v)))
    }
    lapply(values, function(v) if (is.null(v)) character(0) else unlist(v))
}

.as_table <- function(result, as) {
    rows <- result$rows
    want <- unlist(result$want)
    get <- function(name) lapply(rows, function(r) r[[name]])
    columns <- list(
        input = .column(get("input")),
        row = as.integer(unlist(lapply(get("row"), .or, NA))),
        status = .column(get("status"))
    )
    for (field in want) {
        columns[[field]] <- .column(get(field))
    }
    columns$missing <- lapply(get("missing"), function(v) {
        as.character(unlist(v))
    })
    columns$sources <- .column(lapply(get("sources"), .or, ""))
    info <- list(
        summary = result$summary,
        references = result$references,
        json = result
    )
    frame <- data.frame(row.names = seq_along(rows))
    for (name in names(columns)) {
        value <- columns[[name]]
        frame[[name]] <- if (is.list(value)) I(value) else value
    }
    if (as == "data.frame") {
        attr(frame, "braidworks") <- info
        return(frame)
    }
    table <- S4Vectors::DataFrame(frame, check.names = FALSE)
    S4Vectors::metadata(table) <- info
    table
}

#' The references to cite for a result
#'
#' @param result A table returned by [bw_get()] or [bw_demo()].
#' @return A list of references, one per source that answered: each with the
#'   source, its citation and its licence.
#' @examples
#' if (nzchar(Sys.getenv("BRAIDWORKS_PYTHON"))) {
#'     bw_references(bw_demo("proteins"))
#' }
#' @export
bw_references <- function(result) {
    info <- if (methods::is(result, "DataFrame")) {
        S4Vectors::metadata(result)
    } else {
        attr(result, "braidworks")
    }
    info$references
}

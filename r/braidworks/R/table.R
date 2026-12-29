## The rows of a result's JSON as a table: one row per input (one per member
## when a query expands a list), in input order.

## `x`, or `otherwise` when it is NULL.
.or <- function(x, otherwise) {
    if (is.null(x)) otherwise else x
}

.scalar <- function(x) {
    is.null(x) || (length(x) == 1L && !is.list(x))
}

## A single-valued field: a plain vector, NA where a row has no value. A field
## empty in every row is character NA, so its type does not depend on the run.
.single <- function(values) {
    filled <- Filter(Negate(is.null), values)
    if (!length(filled)) {
        return(rep(NA_character_, length(values)))
    }
    empty <- methods::as(NA, class(filled[[1]])[1])
    unlist(lapply(values, .or, empty))
}

## One value of a list field: a character (or numeric) vector, or a list when
## its items are themselves records; never NULL.
.items <- function(value) {
    if (is.null(value) || !length(value)) {
        return(character(0))
    }
    if (all(vapply(value, .scalar, logical(1)))) {
        return(unlist(lapply(value, .or, NA)))
    }
    value
}

## Every column of the table, by name.
.columns <- function(result) {
    rows <- result$rows
    want <- unlist(result$want)
    lists <- unlist(result$list_fields)
    totals <- result$list_totals
    get <- function(name) lapply(rows, function(r) r[[name]])
    columns <- list(
        input = as.character(unlist(lapply(get("input"), .or, NA))),
        row = as.integer(unlist(lapply(get("row"), .or, NA))),
        status = as.character(unlist(lapply(get("status"), .or, NA)))
    )
    if (any(!vapply(get("parent"), is.null, logical(1)))) {
        columns$parent <- as.character(unlist(lapply(get("parent"), .or, NA)))
    }
    for (field in want) {
        values <- get(field)
        listed <- field %in% lists ||
            !all(vapply(values, .scalar, logical(1)))
        if (listed) {
            columns[[field]] <- lapply(values, .items)
            columns[[paste0(field, ".total")]] <- as.integer(unlist(lapply(
                seq_along(rows), function(i) .or(totals[[i]][[field]], NA)
            )))
        } else {
            columns[[field]] <- .single(values)
        }
    }
    columns$matched <- lapply(get("matched"), .or, list())
    columns$missing <- lapply(get("missing"), function(v) {
        as.character(unlist(v))
    })
    columns$why_missing <- lapply(get("why_missing"), .or, list())
    columns$sources <- as.character(unlist(lapply(get("sources"), .or, NA)))
    columns
}

.as_table <- function(result, as) {
    columns <- .columns(result)
    info <- list(
        summary = result$summary,
        references = result$references,
        json = result
    )
    frame <- data.frame(row.names = seq_along(result$rows))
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
#' bw_references(bw_demo("proteins"))
#' @export
bw_references <- function(result) {
    info <- if (methods::is(result, "DataFrame")) {
        S4Vectors::metadata(result)
    } else {
        attr(result, "braidworks")
    }
    info$references
}

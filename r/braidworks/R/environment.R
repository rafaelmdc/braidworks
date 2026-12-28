#' The Python environment the engine runs in
#'
#' Braidworks' engine is the `braidworks` Python package. basilisk installs it,
#' with Python, into an environment of its own the first time it is needed.
#'
#' To use a Python you already have (a development checkout, or an
#' environment where braidworks is installed), set the environment variable
#' `BRAIDWORKS_PYTHON` to its interpreter before the first call; basilisk is
#' then not used.
#'
#' @keywords internal
#' @noRd
braidworksEnv <- basilisk::BasiliskEnvironment(
    envname = "braidworks_env",
    pkgname = "braidworks",
    packages = "python=3.12",
    pip = "braidworks==0.2.1"
)

.external_python <- function() {
    Sys.getenv("BRAIDWORKS_PYTHON", unset = "")
}

## Run `fun` in Python: in basilisk's environment, or in BRAIDWORKS_PYTHON.
.in_python <- function(fun, ...) {
    python <- .external_python()
    if (nzchar(python)) {
        reticulate::use_python(python, required = TRUE)
        return(fun(...))
    }
    basilisk::basiliskRun(env = braidworksEnv, fun = fun, ...)
}

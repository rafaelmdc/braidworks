## The Python environment the engine runs in (basilisk). basilisk's configure
## step (configure, configure.win) sources this file to build the environment
## at install time when BASILISK_USE_SYSTEM_DIR is set, as on Bioconductor's
## builders.
##
## The pins name a published release: keep them equal to the braidworks
## meta-package and braidworks-core versions in this repository
## (tools/tests/test_r_client.py checks it). Until that release is on PyPI,
## set BRAIDWORKS_PYTHON instead.
braidworksEnv <- basilisk::BasiliskEnvironment(
    envname = "braidworks_env",
    pkgname = "braidworks",
    packages = "python=3.12",
    pip = c("braidworks==0.2.1", "braidworks-core==0.65.5")
)

.external_python <- function() {
    Sys.getenv("BRAIDWORKS_PYTHON", unset = "")
}

## Run `fun` in Python: in BRAIDWORKS_PYTHON, or in basilisk's environment.
.in_python <- function(fun, ...) {
    python <- .external_python()
    if (!nzchar(python)) {
        return(basilisk::basiliskRun(env = braidworksEnv, fun = fun, ...))
    }
    if (reticulate::py_available(initialize = FALSE)) {
        bound <- normalizePath(reticulate::py_config()$python, mustWork = FALSE)
        if (!identical(bound, normalizePath(python, mustWork = FALSE))) {
            stop("this R session already uses Python ", bound, " through ",
                "reticulate, not BRAIDWORKS_PYTHON (", python, "): restart R, ",
                "or unset BRAIDWORKS_PYTHON to run the engine in basilisk's ",
                "own process")
        }
    } else {
        reticulate::use_python(python, required = TRUE)
    }
    fun(...)
}

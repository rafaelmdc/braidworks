# Braidworks developer tasks.
# Tests are per-package and the working directory matters (ncbi_weaver tests
# import `from tests....`), so each target cd's into the right package.
#
# Weavers are auto-discovered from weavers/* (matching the `members = ["weavers/*"]`
# workspace glob), so a newly scaffolded weaver is tested and linted with no edit here.

PHONY_DOCS = docs-site docs-serve changelog
.PHONY: $(PHONY_DOCS) api-docs capability-docs cli-docs docs-check links-check docs-run readme-example quickstart-check help sync test floors-check test-tools test-core test-kit test-weavers new-weaver verify-weaver watch watch-record index view serve serve-stop lint fmt clean tags tags-check

# Every weaver package directory (each has its own Makefile + src/ + tests/).
WEAVER_DIRS := $(sort $(dir $(wildcard weavers/*/Makefile)))

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

sync:  ## Create/refresh the workspace venv with all extras
	uv sync --all-extras

test: test-data-reset test-tools test-core test-kit test-arq test-weavers  ## Run every package's test suite

test-data-reset:
	@rm -rf "$(TEST_DATA)" && mkdir -p "$(TEST_DATA)"

# Tests never read or write your real local data: every test target gets a fresh, empty
# data folder unless you set BRAIDWORKS_DATA_DIR yourself (#446).
TEST_DATA := $(CURDIR)/.test-data
test test-tools test-core test-kit test-arq test-weavers: export BRAIDWORKS_DATA_DIR ?= $(TEST_DATA)
test test-tools test-core test-kit test-arq test-weavers: export BRAIDWORKS_RETRY_WAIT_SCALE ?= 0

floors-check:  ## Check each package loads with the oldest braidworks-core it declares
	uv run python tools/check_core_floors.py

test-tools:  ## Check package release selection
	uv run python -m unittest discover -s tools/tests

test-core:  ## Run the braidworks-core suite
	cd braidworks-core && uv run --extra test python -m pytest -q

test-kit:  ## Run the weaverkit suite (delegates to weaverkit/Makefile)
	$(MAKE) -C weaverkit test

test-arq:  ## Run the braidworks-arq suite (inline; no Redis needed)
	cd braidworks-arq && uv run --extra test python -m pytest -q

test-weavers:  ## Run every weaver suite under weavers/* (KEEP_GOING=1: run all, fail at the end)
	@failed=""; for d in $(WEAVER_DIRS); do echo "== $$d =="; \
	  $(MAKE) -C $$d test || { [ -n "$(KEEP_GOING)" ] || exit 1; failed="$$failed $$d"; }; \
	done; if [ -n "$$failed" ]; then echo "failed:$$failed"; exit 1; fi

# Real network. Re-record the watch baselines (#456) from the live tests and the golden
# probes, then review the diff under weavers/*/watch/ in a PR. SOURCE=pdbe for one.
WATCH_OBS := $(abspath .live-data/observations)
API_WEAVERS := $(patsubst %/weaver.spec.toml,%,$(shell grep -l '^\[backend\.' weavers/*/weaver.spec.toml))
watch-record:  ## Re-record upstream watch baselines from live answers (SOURCE=x for one)
	rm -rf $(WATCH_OBS)
	@for d in $(if $(SOURCE),weavers/$(SOURCE)_weaver,$(API_WEAVERS)); do echo "== $$d =="; \
	  BRAIDWORKS_RUN_LIVE=1 BRAIDWORKS_OBSERVE_DIR=$(WATCH_OBS) $(MAKE) -C $$d test-live || true; \
	done
	BRAIDWORKS_DATA_DIR=$(abspath .live-data) uv run weaverkit watch --record \
	  --observations $(WATCH_OBS) $(if $(SOURCE),--source $(SOURCE))

watch:  ## Probe API sources live and compare with their baselines (SOURCE=x for one)
	BRAIDWORKS_DATA_DIR=$(abspath .live-data) uv run weaverkit watch $(if $(SOURCE),--source $(SOURCE))

new-weaver:  ## Scaffold a weaver: make new-weaver SPEC=path/weaver.spec.toml DEST=weavers/foo_weaver
	$(MAKE) -C weaverkit new SPEC=$(abspath $(SPEC)) DEST=$(abspath $(DEST))

verify-weaver:  ## Verify a weaver: make verify-weaver SPEC=path PACKAGE=foo_weaver
	$(MAKE) -C weaverkit verify SPEC=$(abspath $(SPEC)) PACKAGE=$(PACKAGE)

index:  ## Build the cross-weaver index -> docs/reference/weavers-index.tsv + docs/reference/keys-index.md
	uv run weaverkit index --root . --out docs/reference/weavers-index.tsv --keys-out docs/reference/keys-index.md

# Where `make view` writes the offline Sources page; override with VIEW_OUT=path.html.
VIEW_OUT ?= docs/network/braidworks-network.html
# The route the page opens threaded on: a microbe's name -> the diseases it is linked to,
# across three sources. Both ends must be shared keys (columns of the grid).
# Override with FROM=.. TO=...
VIEW_FROM ?= organism.name
VIEW_TO ?= disease.mondo.id
view:  ## Write the offline Sources page -> $(VIEW_OUT) (VIEW_OUT=.. to override; FROM=.. TO=.. sets the route)
	uv run weaverkit view --out $(VIEW_OUT) \
		$(foreach k,$(or $(FROM),$(VIEW_FROM)),--from $(k)) \
		$(foreach k,$(or $(TO),$(VIEW_TO)),--to $(k))

serve:  ## Run the interactive GUI (braidworks serve; needs the [serve] extra: fastapi+uvicorn)
	uv run --with fastapi --with uvicorn braidworks serve $(if $(PORT),--port $(PORT))

serve-stop:  ## Stop a running `make serve` (frees the port; PORT=.. to override 8765)
	@port=$(or $(PORT),8765); \
	pid=$$(lsof -ti tcp:$$port 2>/dev/null || true); \
	if [ -n "$$pid" ]; then kill $$pid 2>/dev/null; echo "stopped serve on port $$port (pid $$pid)"; \
	elif command -v fuser >/dev/null 2>&1 && fuser -k $$port/tcp >/dev/null 2>&1; then echo "stopped serve on port $$port"; \
	elif pkill -f "(braidworks|weaverkit) serve" 2>/dev/null; then echo "stopped serve"; \
	else echo "nothing to stop on port $$port"; fi

# Lint every package and its tests. Weaver src/tests are derived from WEAVER_DIRS,
# so a new weaver is linted automatically.
WEAVER_LINT_PATHS := $(foreach d,$(WEAVER_DIRS),$(d)src $(d)tests)
LINT_PATHS = braidworks-core/src braidworks-core/tests weaverkit/src weaverkit/tests \
	braidworks-arq/src braidworks-arq/tests \
	tools/agentlog.py tools/check_artifacts.py tools/check_links.py tools/check_quickstart.py tools/stage_release.py tools/benchmark_weaver_work.py tools/benchmark_speed.py tools/benchmark_backends.py tools/benchmark_names.py tools/benchmark_gene_symbols.py tools/benchmark_drift.py tools/live_log.py tools/benchmark_source_cost.py tools/benchmark_silent.py tools/silent_inject.py tools/silent_run.py tools/gen_python_api.py tools/gen_cli_docs.py tools/changelog.py tools/ablation tools/mkdocs tools/tests \
	$(WEAVER_LINT_PATHS)

RUFF_VERSION := 0.16.10
IMPORT_LINTER_VERSION := 2.18

lint:  ## Lint all packages and tests with pinned ruff, then check the import contracts
	uvx ruff==$(RUFF_VERSION) check $(LINT_PATHS)
	uv run --no-sync --with import-linter==$(IMPORT_LINTER_VERSION) lint-imports

fmt:  ## Auto-format with ruff
	uvx ruff==$(RUFF_VERSION) format $(LINT_PATHS)

clean:  ## Remove caches and build artifacts
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache

links-check:  ## Check that relative Markdown links and heading anchors resolve
	python3 tools/check_links.py

docs-run:  ## Run the docs' code blocks offline (LIVE=1 for real; PAGES=docs/how-to/x.md for some)
	uv run python tools/run_docs.py $(if $(LIVE),--live) $(PAGES)

readme-example:  ## Rewrite the README's example table from a real run of its example
	uv run python tools/gen_readme_example.py

quickstart-check:  ## Run the README quickstart offline (LIVE=1 runs the real queries)
	python3 tools/check_quickstart.py $(if $(LIVE),--live)

tags-check:  ## List release tags missing for current package versions (nonzero if any)
	@python tools/release_tags.py missing

changelog:  ## Regenerate every package's CHANGELOG.md and the root one (CI does this on merge)
	python tools/changelog.py write

tags:  ## Create + push any missing <name>-v<version> release tags (CI does this on merge)
	python tools/release_tags.py create

capability-docs:  ## Regenerate marked source capability tables
	uv run weaverkit capability-docs --root .

api-docs:  ## Regenerate docs/reference/python-api.md from the public docstrings
	uv run python tools/gen_python_api.py

cli-docs:  ## Regenerate docs/reference/cli/ from `braidworks --help`
	uv run python tools/gen_cli_docs.py

MKDOCS = NO_MKDOCS_2_WARNING=1 uvx --with mkdocs-material==9.8.1 mkdocs

docs-site:  ## Build the documentation site into site/ (strict: broken links fail)
	$(MKDOCS) build --strict --site-dir site

docs-serve:  ## Preview the documentation site at http://127.0.0.1:8000 with live reload
	$(MKDOCS) serve

docs-check:  ## Reject capability, Python API and CLI documentation drift without writing
	uv run weaverkit capability-docs --root . --check
	uv run python tools/gen_python_api.py --check
	uv run python tools/gen_cli_docs.py --check

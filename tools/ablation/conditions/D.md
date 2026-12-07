# Real data

- `source_sample` must be pasted from a response or file you fetched from the source
  during this task, not written from memory or from documentation.
- `weaver/tests/test_e2e_live.py` must test a real input whose answer you checked on
  the source, against the real source: the live API, or the real downloaded file for a
  download source (write the file if the scaffold did not create it). Run it with
  `BRAIDWORKS_RUN_LIVE=1 uv run --directory weaver --extra test python -m pytest tests/test_e2e_live.py`.
  It must pass before you are done.

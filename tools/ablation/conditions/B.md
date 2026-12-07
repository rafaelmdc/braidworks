# Spec and scaffold

Build the weaver with `weaverkit`:

1. Write `weaver.spec.toml`: the weaver's metadata, its capability (consumes,
   produces in output groups), its backends, and a real snippet of the source data in
   `source_sample`. Input keys that `TASK.md` lists under "New keys" go in the spec's
   `[keys]` table with their descriptions.
2. Scaffold the package: `weaverkit new --spec weaver.spec.toml --dest weaver`.
3. Fill in the places marked `TODO`: each backend's `fetch` and `fingerprint`.

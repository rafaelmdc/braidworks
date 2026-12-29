# Checks

The scaffold includes tests and a checker. The weaver is finished only when both pass:

- `make -C weaver test`
- `weaverkit verify --spec weaver/weaver.spec.toml --package <package> --strict`

Read `docs/implementing-backends.md` (what each `TODO` must do) and `docs/PITFALLS.md`
(mistakes that recur) before implementing the backends.

The weaver lives outside the Braidworks repository, so the worklist's step that adds it
to the repository's meta-package and catalogue does not apply here.

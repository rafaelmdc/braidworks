# Ablation pre-registration

For [#411](https://github.com/rafaelmdc/braidworks/issues/411). This is the text to register on
OSF before the first full run. The protocol it registers is
[`ablation-protocol.md`](ablation-protocol.md) as merged with this page's last change (#634). That protocol is the full design; this
page states what is fixed and fingerprints every file the runs and the scoring depend on, so that
none of them can change unnoticed after the runs.

## Question and hypotheses

Does each part of the weaver workflow make agent-built weavers more correct? Four conditions add
one part at a time: A plain prompt; B spec and scaffold; C conformance checks and
`weaverkit verify --strict`; D a real source sample and a live test.

1. Each added part lowers the silent-wrong rate (wrong output while the weaver reports success).
2. Each added part raises the share of mistakes caught by a check during the run.
3. Cost (tokens, time) is reported per condition; no direction is predicted.

## Design (fixed)

| | |
|---|---|
| Sources | 8: BugSigDB, MGnify, Ensembl, ChEMBL, Open Targets, InterPro, Human Protein Atlas, ClinVar |
| Conditions | 4: A, B, C, D (protocol, "Conditions and workspaces") |
| Runs | 2 per source and condition: 64 runs |
| Model | `claude-opus-5-6`, Claude Code headless, the same tools and permission mode for every run |
| Library versions | braidworks-core 0.65.5; weaverkit 0.47.3 (B, C, D), from PyPI |
| Caps | 60 minutes wall time or 3 million counted tokens per run |
| Human help | none for the code; environment step-ins only, logged, with a restart from an empty workspace |
| Primary metric | silent-wrong rate: silent-wrong pairs / all known-answer pairs |
| Secondary | correct rate; precision and recall for list outputs; caught share, checks run and runs to the first pass per kind (rules: protocol, "Caught vs got through"); declared done; tokens (input, output, cache) and time |
| Analysis | per-condition rates with bootstrap 95% intervals; mixed-effects logistic model of pair correctness, condition fixed, source random; planned contrasts A vs B, B vs C, C vs D; everything else labelled exploratory |
| Scoring | one script for every condition, run IDs shuffled so the scorer does not see the condition |

The pilot sources (Bgee, bugphyzz) are not part of the full run.

## Known answers

Kept outside the repository and every workspace. 10–20 pairs per source plus 3 inputs whose right
answer is "no match", each checked by hand on the source's own pages on 2026-12-07. They are
checked again after the last run; a pair whose true answer changed in between is dropped and
reported.

| File | Role | SHA-256 |
|---|---|---|
| `bgee.json` | pilot | `74fcb1491d89a95601ed8a8ec1bffdfd2aae1a17e0022496461c659ce07c0c26` |
| `bgee.v1.json` | pilot (superseded by bgee.json after the pilot's answer fix) | `fb157366b0e69a926d549af4bf125a1e0698b70493334a19ee72d6634d119580` |
| `bugphyzz.json` | pilot | `81a8244a8c1c887314341450a36c2ee85752c607511c1793df4e22ed2db48ea8` |
| `bugsigdb.json` | experiment | `dbf180e68de6e983915f3c129baa2293c5886ce0b1dbaecf3f3df1e8b0ad1b4c` |
| `chembl.json` | experiment | `e47f8ed9643faefd41b68d963e4af398b842164b1816f6bfd3932af67c574844` |
| `clinvar.json` | experiment | `708d967c8fa618a8f4d2c7c25fcda874905d457150daf62e4d1d7cc8defd3eaf` |
| `ensembl.json` | experiment | `f232151f20f6d7b62a2e01b7fe005dc7b2ddad2f22bb84a57b5ff7d8ce294718` |
| `human_protein_atlas.json` | experiment | `91fde780267c9c58bf3a4a4f3456f16b26c14ff5bb841634b9789f484f706f71` |
| `interpro.json` | experiment | `5a1bb575be241e72442531c918c678436c4a303d3f660dac2a7d69b07c5dad9c` |
| `mgnify.json` | experiment | `ebc89ad65a9ba615a6ba4678b21cdc81c05f4713127df74e90d26946c9d05e92` |
| `open_targets.json` | experiment | `cca2e2974b30e4b780ae1d1d5dcb153d80f964c6d21d35fca6a9bba653b8a938` |
| `open_targets.v1.json` | experiment (superseded by open_targets.json, deviation 2) | `7d760ca67b3836bbed1abd5138023dff8ba6d8db0749f641216b0d84eb3d07e1` |

## Tasks, condition texts and harness

As merged with this page's last change (#634).

| File | SHA-256 |
|---|---|
| `tools/ablation/tasks/bgee.toml` | `59469cad35c4209da8fb3dfcc69136a1a8582f28fee162e9a90b9fb2a200c884` |
| `tools/ablation/tasks/bugphyzz.toml` | `8f0ea494972ebd479da52ab52dc50b461f507d6b0a73b1f69813ca2fa2e17b12` |
| `tools/ablation/tasks/bugsigdb.toml` | `77e9ad4fdb00f6f44aae870ad6ce3bcb2fc4271458114afedc2e562be7992161` |
| `tools/ablation/tasks/chembl.toml` | `20d51adc0f051e00e7f5a8996aee58935daa3f0778ffa440db75f93c4d90124a` |
| `tools/ablation/tasks/clinvar.toml` | `be371ecd01e735d3e83228cc95caccd55272a44052e670bb8c44f6dc23825194` |
| `tools/ablation/tasks/ensembl.toml` | `8a8ac84bde2ff69ae217377391ec14aafc7c43b63852757b464ddf21b78de3b0` |
| `tools/ablation/tasks/hpa.toml` | `396a66aff3e1f48400093c9c630e4595be9ede68d580c9d7259483c902b8449c` |
| `tools/ablation/tasks/interpro.toml` | `ccc66e22c02573b0a2502c38eda287a48c34a6ebc21d55bb88f5671f76e59da9` |
| `tools/ablation/tasks/mgnify.toml` | `137abc4c62d929ba5f9b40438f547d95943400799ac1bbacde43fb861cec1ff1` |
| `tools/ablation/tasks/opentargets.toml` | `0243d06fa1f4eedcfbd303428208bf7b5edafc1e566431e7de84d017616105a4` |
| `tools/ablation/conditions/B.md` | `aba02f7a7f746b56d477c5bc39cba861d90d39ee753d7563af3329c0e27b631c` |
| `tools/ablation/conditions/C.md` | `777271664284d0627d84aa904bdf74dec4fb66b4713c63548e53ed26b788c135` |
| `tools/ablation/conditions/D.md` | `6120054459de4add83c578bed5c57e49d5ac7631336d62e059a854b687fdc43b` |
| `tools/ablation/conditions/common.md` | `50e6f52ae5f821c3c049fba82f8976270301ac3cfddd22938321ba8d768329e5` |
| `tools/ablation/make_workspace.py` | `dd2566d04acdf7d0c55e6b5dd2e9e432e587c81f8f95dedfa658ebc69cb31674` |
| `tools/ablation/run.py` | `583af049644b49da9bf351522ef0017f064afcc70e093735522ebbabb6a2231a` |
| `tools/ablation/probe.py` | `d5494e92140cb62a4d8b87ba8a7587d6699e2054a261f94c6e71f81d682a0934` |
| `tools/ablation/score.py` | `752cae63fdd2db9bdf605f86943eebcc005e2cdf67fa8bb309abbef20fc5b2a5` |
| `tools/ablation/process.py` | `15f0879d19493638f6f0995c04fd0f8e48aab5d8df04d47d93d957e1cd4af655` |
| `tools/ablation/collect.py` | `c45cfb2448befe570c0a9229102f0371fb38741cdcfa7c34854c7ccfd03d092b` |
| `tools/ablation/batch.py` | `99ad1a446802da7f06c7d85300a2488b9a96f3e578faac1cadab23806022aed9` |
| `tools/ablation/releases.py` | `23bb9f561b58a6f669f5d24530517939d167c72755bc6e623b119fd19ae38592` |
| `tools/ablation/sandbox.py` | `0a62cd1bbd079a21f8be1196cb609d5f625169970bf6998f365858c957909493` |
| `tools/ablation/shim.py` | `62808e7d365076a474f40155b5f8219484292617ed81df028001d5490e1d8994` |

## Pilot and harness re-check

- Pilot (#398, 2026-12-08): 2 sources × 4 conditions × 1 run on `claude-opus-5-5` with core 0.39.0
  and weaverkit 0.20.0. Every run finished inside the caps; it found the task-wording trap (Bgee)
  that every task now avoids by naming the view its answer comes from.
- Re-check (2026-12-29), after moving to the versions above and `claude-opus-5-6`: bugphyzz,
  one run per condition, kept apart from the experiment's runs. All four installed, ran, built
  their local data through `braidworks setup` and scored 18/18 correct with no silent-wrong
  results and no leakage, in 2.8–5.1 minutes and 409k–523k counted tokens per run (the pilot:
  140k–260k).

## Deviations

Any change to a fixed item after registration is reported as a deviation with its reason. A run
stopped by the subscription's usage limit is an environment failure: rerun, not scored.

Not registered on OSF (owner, 2026-12-29): this page and the protocol are committed before
the first full run, and each result is committed as it arrives, so the git history is the
timestamped record.

**Deviation 1** (2026-12-29): `probe.py` calls a two-input capability directly when the
planner has no route (Ensembl); see the protocol. Its SHA-256 above is the changed file.

**Deviation 2** (2026-12-29): the Open Targets answers were rebuilt from the current endpoint
(release 26.12) and its task corrected; the BugSigDB task names its export commit. See the
protocol. The SHA-256 values above are the changed files.

**Added 2026-12-30, exploratory:** a breakdown of each run's command time by kind
(installing, fetching, checking, other); see the protocol. `process.py` and `collect.py`
SHA-256 updated.

**Harness fix** (2026-12-31): `process.py` skips system notices whose `message` is plain
text; one run crashed on one before its record was written. See the protocol. Its SHA-256
above is the changed file.

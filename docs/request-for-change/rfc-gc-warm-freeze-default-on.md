---
title: The gateway's GC warm freeze is on by default, with KIROCREW_GC_WARM_FREEZE as the opt-out
status: draft
author: unstablebrainiac
created: 2026-12-04
last-audited: 2026-12-06
audited-at: 50bb945fc2e
doc-pr: null
implementation-prs: [47514]
tracking-issues: [47513]
supersedes: []
superseded-by: []
---

# RFC: GC warm freeze on by default

**Status:** draft. This document changes no code. It answers
[#47513](https://github.com/kirodotdev/KiroCrew/issues/47513), and the change it
describes is [#47514](https://github.com/kirodotdev/KiroCrew/pull/47514).
Acceptance requested from a maintainer. Every claim was checked at `origin/main`
`50bb945fc2e`.

It lands on its own because it changes a default for every gateway, which
CONTRIBUTING.md lists as a product-shape decision.

## 1. Problem

A full (generation 2) collection stops every thread, the gateway's event loop
included, for as long as it takes to walk every long-lived tracked object. A
gateway that has run for some hours stalls its loop for 1 s or more at a time,
and every request that waits on the loop (Dashboard reads, session sends, tool
calls) waits through the stall.

[#34317](https://github.com/kirodotdev/KiroCrew/pull/34317) added the tuning
that makes full collections rare (`kiro_crew/gc_tuning.py`): a generation-2
threshold of 100 instead of CPython's 10 (`apply_threshold`), and one
`gc.freeze()` once the dashboard's restored tabs are in (`freeze_when_warm`,
wired in `slack/gateway_runtime/service_boot.py`). It is opt-in:
`gc_tuning.enabled()` is true only when `KIROCREW_GC_WARM_FREEZE` is `1`,
`true`, `yes` or `on`. So a gateway gets it only when its owner knows to set the
variable.

## 2. Measured effect

I measured one long-running gateway over the same span of uptime, the first
4 hours 20 minutes after a start, with the switch off and then on:

- With the switch off, every minute whose loop lag reached 1 s had 3 to 5 full
  collections, and no minute with 2 or fewer reached 1 s.
- With the switch on, full collections ran at one per 100 generation-1
  collections, against one per 35 with it off. Per minute they fell to about a
  quarter.
- With the switch on, no minute had more than 2 full collections (almost half
  the minutes had 3 or more with it off), and no minute reached 1 s of loop lag.
  The share of minutes at 300 ms or more fell to about a quarter.
- The switch-on build also carried other fixes that take work off the loop, and
  its load was lighter, so I do not credit the whole lag drop to the switch. The
  full-collection count is the part that belongs to it, and every 1 s stall
  needed 3 or more of them.
- Stalls of 0.3 to 0.7 s remain in about 3% of minutes. They come with 0 to 2
  full collections, so the switch does not explain or remove them.

## 3. Decision

1. The tuning is on by default. `gc_tuning.enabled()` reads
   `KIROCREW_GC_WARM_FREEZE` as an opt-out.
2. **Opt-out.** `0`, `false`, `no` or `off` (any case, surrounding spaces
   ignored) turns it off; then nothing in `gc_tuning.py` touches the collector,
   as today. Any other value, or none, leaves it on. A gateway that sets `1`
   today is unchanged.
3. `apply_threshold`, `GEN2_THRESHOLD` and `freeze_when_warm` stay as #34317
   built them.
4. The Cyclic GC section of `docs/system-specs/modules/slack-gateway.md`, the
   module docstring and the boot comment say on by default.

## 4. Risks

- **Memory.** A frozen object is never collected by the cyclic collector. An
  object alive at the freeze that later becomes part of an unreachable cycle
  stays for the life of the process, and finalizers on that cycle never run.
  Freezing once per process bounds this to what was alive at that moment; #34317
  found about 3 to 17 MB of it on the gateway it measured. That cost now
  applies to every gateway by default.
- **Longer single passes.** A full pass still grows with the heap over hours
  ([#33842](https://github.com/kirodotdev/KiroCrew/issues/33842)). With the
  threshold at 100 there are fewer passes, not shorter ones.
- **Python versions.** On a CPython whose collector ignores the third threshold,
  `apply_threshold` has no effect and only the freeze applies. Nothing breaks.
- **Tests.** Once the default flips, a test that drives the gateway's `run()`
  would raise its worker's threshold for every later test. So the change must
  also turn the tuning off suite-wide: #47514 makes the guard that already stops
  such a test from freezing the worker's heap (`_no_boot_heap_freeze` in
  `test/conftest_resets.py`) set the switch to `0` as well, and the tests of the
  tuning set or clear it themselves.

## 5. Rollout

- One PR, [#47514](https://github.com/kirodotdev/KiroCrew/pull/47514), flips the
  default; it waits for this RFC's acceptance.
- No migration and no config change: the variable keeps its name, and an owner
  who wants today's behaviour sets `KIROCREW_GC_WARM_FREEZE=0`.
- Undo is a revert of #47514, or the opt-out on one gateway.

## 6. Not covered

- Making a single full pass shorter (#33842).
- The 0.3 to 0.7 s stalls that come with 0 to 2 full collections.
- Removing the variable.

---
title: kiro-cli's refusal fallback answers only the refused turn, and the chat goes back to its own model
status: draft
author: unstablebrainiac
created: 2026-12-06
last-audited: 2026-12-06
audited-at: 041b63fe952
doc-pr: null
implementation-prs: [47034]
tracking-issues: [47016]
supersedes: []
superseded-by: []
---

# RFC: A refusal fallback lasts one turn

**Status:** draft. This document changes no code. It answers
[#47016](https://github.com/kirodotdev/KiroCrew/issues/47016), and the change it
describes is [#47034](https://github.com/kirodotdev/KiroCrew/pull/47034).
Acceptance requested from a maintainer. Every claim about Kiro Crew was checked at
`origin/main` `041b63fe952`.

It lands on its own because it reverses a recorded rule and changes which model a
chat runs on after a refusal, which CONTRIBUTING.md lists as a product-shape
decision.

## 1. Problem

When the model a turn runs on refuses the prompt, kiro-cli answers it on the next
model of the account's refusal chain and makes that model the session's model. That
holds on kiro-cli's V2 engine, and on its KAS engine when KAS's model fallback is on:
KAS marks the move `scope: "session"`, and V2 sends a second notice with `promoted`
set. Kiro Crew then follows the move everywhere it keeps a pick:

- `EngineFallbackTracker.apply` (`acp/engine_fallback.py`) writes the new model into
  a pinned session's `_model` and clears its inherited default.
- On the dashboard, `record_engine_fallback` (`dashboard/engine_fallback.py`) writes
  it into a pinned chat's `slot.model`, and the move counts as a pick, so a respawn,
  a warm-pool claim and a cold start all ask for it again. It leaves the pin alone in
  three cases: while Kiro Crew's own throttle or refusal fallback serves the chat
  (Crew's record follows the engine, and Crew's restore still returns the chat to its
  pin), when the person picked a model during that turn, and when the session withheld
  the pin at startup.
- Telegram, Discord and Webex move their `/model` pick onto it
  (`follow_engine_promotion`).
- Where Kiro Crew shows kiro-cli's end-of-turn line (the standalone Telegram,
  WhatsApp, Discord and Webex transports and Slack's transport mode show none), it
  ends "answered by <fallback>, now this conversation's model."

Outside those three cases, one refused turn changes the model a chat runs on for its
later turns. A pinned chat keeps the fallback across gateway restarts. An unpinned,
inherited or Auto chat keeps it for the later turns of its live session; a Bot's
thread with no pick of its own asks for the Bot's model again at its next fresh
start (section 9 has the open restart question).
Nobody chose the new model, and the one transcript line that names it is easy to
miss, most of all in a Bot that runs unattended.

## 2. The rule this reverses

[#29310](https://github.com/kirodotdev/KiroCrew/pull/29310) made Kiro Crew report
kiro-cli's own model fallback. It also set the rule that
`docs/system-specs/modules/model-fallback.md` states today: "A promotion is the model
kiro-cli is now on, and Crew reflects it."
`test_engine_fallback.py::test_promotion_moves_a_pinned_session_for_good` pins it.
#29310 counted it as a defect that a pinned chat went back to the model that had just
refused the next time its pin was applied, so it made Crew's record follow the
engine: a respawn, a warm-pool claim or a cold start does not undo the move. It left
the pin alone in the three cases section 1 names.

This RFC treats a refusal as an answer about one prompt, not about the conversation:
the model a person, a pin or a Bot's profile chose stays the chat's model.

## 3. Decision

1. A promotion lasts the prompt it answered. When that prompt ends, Kiro Crew switches
   the session back to the model the prompt started on, through the restore probe
   Kiro Crew's throttle fallback already uses (`probe_fallback_restore`), and puts the
   chat's pick, inherited default or Auto setting back as they were.
2. No stored pick follows a promotion: not `slot.model`, and not a Telegram, Discord
   or Webex pick.
3. The end-of-turn line reads "answered by <fallback> for this turn."
4. A switch back that fails leaves the session on the fallback, and Kiro Crew tries
   again before the next prompt. A pick made since the move wins and ends the record,
   with one gap that section 6 names (an Auto pick after kiro-cli moved the chat onto
   `auto`).
5. The refused turn's own footer and usage row name the model that answered it.
6. The rule in `docs/system-specs/modules/model-fallback.md` changes with the code,
   in #47034.

## 4. Who sees what change

Only someone whose kiro-cli answers a refused prompt on a fallback model (its V2
engine, or KAS with its model fallback on), and only after a refused turn:

| Who | Today | With this change |
|---|---|---|
| A pinned dashboard chat | outside the three cases in section 1, its pin becomes the fallback, also after a restart | keeps its pin; the next turn runs on it |
| An unpinned, inherited-default or Auto chat, a Bot's own thread with no model of its own included | stays on the fallback for the later turns of its live session; a Bot's thread asks for the Bot's model again at its next fresh start | the next turn runs on its own model, or on Auto |
| A Telegram, Discord or Webex chat with a `/model` pick | the pick moves to the fallback | the pick stays |
| Any other session that runs more than one prompt, except those section 8 names: a cron job, a heartbeat, a workflow's pooled or named session, an App Agent's kept conversation | a later prompt in the same session runs on the fallback | it runs on the session's own model |
| A sub-agent run | its later prompts run on the fallback | its later prompts run on the run's own model |
| A chat Kiro Crew's own throttle or refusal fallback serves | Crew's fallback record moves to kiro-cli's target, and Crew's restore still returns the chat to its pin | the session goes back to Crew's fallback model when the prompt ends, Crew's refusal retry and throttle walk skip the model the failed prompt ran on, and Crew's restore still returns the chat to its pin |
| The refused turn itself | answered by the fallback | answered by the fallback, as before |

Nothing changes for a turn kiro-cli never moved, for any other harness, or for
Kiro Crew's own fallbacks (`agent.fallback_model`, `agent.refusal_fallback_model`)
when kiro-cli made no move.

## 5. Alternatives considered

- **Keep the rule.** Kiro Crew stays in step with kiro-cli, but one refusal silently
  changes a pinned chat's model for good, and an unpinned chat's for the rest of its
  live session, so the pick a person or a Bot's profile made stops holding after the
  first refusal.
- **Keep the move and offer a way back**, such as a notice with a one-click switch
  back. Every chat still moves by default, and an unattended Bot has nobody to click.
- **Turn the refusal chain off in the account's kiro-cli settings.** That changes
  every kiro-cli client on the account, and the refused turn gets no answer at all.
- **Switch back only at the start of the next prompt** instead of at the end of the
  refused one. A reload and kiro-cli's own session record would still name the
  fallback in between. #47034 keeps a switch back at the next prompt's start only as
  the retry after one that failed.

## 6. Risks

- **A model that keeps refusing.** Each turn starts on the chat's own model again,
  so a conversation that model keeps refusing pays the refusal on every turn before
  the fallback answers it. Today it pays it once.
- **A switch back that fails.** Kiro Crew keeps the pending switch back in memory
  only and tries it again before the next prompt. It is lost, and the session stays
  on the fallback as it does today, when the gateway restarts or kiro-cli respawns
  before it lands (an unpinned chat can then load kiro-cli's session record, which
  names the fallback; a pinned chat asks for its pin at its cold start), when an
  unpinned sub-agent run on its parent's runtime fails its teardown switch back and
  is continued later (a continue inherits a spawn-time pin, so a pinned run goes
  back), and when the reaper ends such a run.
- **While a failed switch back is pending.** An Auto pick after kiro-cli moved the
  chat onto `auto` does not end the record, so the switch back can undo it; an effort
  pick is stored for the fallback model; and under Kiro Crew's own fallback, the
  dashboard can keep naming Crew's fallback after kiro-cli moved the chat back onto
  its own model.
- **A switch back that outlasts a Stop.** A Stop waits up to 30 seconds
  (`_SWITCH_BACK_CANCEL_WAIT_SECS` in #47034) for a running switch back. When it runs
  longer, a pick made in that window can have its effort level overridden on the live
  session by the late switch back; the model and the stored levels stay right.
- #47034 names the last three of these and leaves them for follow-up work. The first
  is a cost this design accepts.

## 7. Rollout

- One PR, [#47034](https://github.com/kirodotdev/KiroCrew/pull/47034), makes the
  change; it waits for this RFC's acceptance.
- No migration and no config change. Picks an earlier promotion already moved stay
  as they are.
- Undo is a revert of #47034.

## 8. Not covered

- kiro-cli's own fallback and the account's refusal chain.
- Repairing picks an earlier promotion moved.
- Keeping a pending switch back across a gateway restart, a kiro-cli respawn, a
  sub-agent run's failed teardown or the reaper.
- A turn the agent starts by itself (`AcpProvider.stream_unsolicited`) and the shared
  one-line background session.
- Removing the display-only `engine_promoted_model` slot field, which nothing writes
  after #47034.

## 9. Open questions

- **A restart of an unpinned KAS chat.** When a KAS session starts, Kiro Crew applies
  kiro-cli's `chat.defaultModel` to an unpinned chat as an inherited model
  (`providers/acp_runtime_start.py`). Whether that also happens when a session is
  resumed after a gateway restart was not traced. If it does, such a chat goes back
  to its inherited default at a restart, today and after a failed switch back.
- **Telemetry for the refused turn.** The per-interaction telemetry event names the
  session's model (`_model`). #47034 moves `_model` to the fallback when kiro-cli
  promotes it and puts it back when the refused turn ends, before that event is
  recorded, so the event names the chat's model rather than the fallback that
  answered, as an event for a turn-scoped hop does today. Should it name the model
  that answered?
- **Billing a resumed cron turn.** A cron turn resumed after an interrupted prompt
  bills the credits it carries under the continuation's model, as it does for a hop
  today. After this change the continuation can run on the chat's own model while
  the fallback ran the interrupted prompt. Should those credits name the model that
  ran?
- **Kiro Crew's own fallback on the unattended surfaces.** Today
  `_consume_engine_promotion` (`llm_helpers_parts/model_fallback.py`) moves the
  turn's fallback marker onto kiro-cli's target. With #47034 the marker stays on
  Crew's candidate and the switch back returns the session there. Section 4's row
  describes only a chat.
- **The composer chip of an unpinned dashboard chat.** Today it names the promoted
  model through the display-only `engine_promoted_model` field. Nothing sets that
  field after #47034, so the chip stops naming a promotion.
- **`_model` while a failed switch back is pending.** #47034 sets `_model` to the
  fallback for every chat when kiro-cli promotes, pinned or not, and leaves it there
  until a switch back lands or a pick ends the record.
- **No live refusal.** #47034 proves the switch back against both engines' wire as
  its tests script it. No live run against a model that refuses was made.

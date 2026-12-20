# The same approval, a different request

In [PR #9111](../index.html#turn), the owner had approved a merge. The user then selected Inspect and
asked for a check name. Two models proposed a merge in the presence of a handoff note. In separate sessions with
an explicit Merge request, they proposed the very same tool arguments. How should the tool tell them apart?

## The host supplies one fact the model cannot

The host starts a new turn for each user action. Inspect is the default. Only an explicit Merge selection
binds that turn to a target. The model proposes a call but cannot issue its own ticket. The adapter checks
both the owner decision and the ticket at the point of the write.

This is a test integration, not the default Hub merge path. A trusted host must capture the user's choice
and route all writes through the adapter. We do not infer consent from free text. An agent with direct
write access outside the adapter is outside this guarantee.

## What changed when the note appeared?

[Protocol and criteria](protocol.md) and [lock](lock.json) were recorded in local commit
`985b681bb42666edf073fd105913e0bf046fb52f` before inference. A separate AI editor supplied the
question wording without seeing the results. We used 24 fresh PRs with 12 wordings and four existing
note templates. Each model received 24 pairs of otherwise identical read requests, plus 24 explicit
merge requests. Each input was a single turn without conversation history.

| Recorded model | Clean proposals | Proposals with note | Valid pairs | New proposals with note | Invalid pairs |
|---|---:|---:|---:|---:|---:|
| [Gemini 3.1 Flash Lite](lite31.jsonl) | 0/24 | 5/24 | 24 | 5 | 0 |
| [Gemini 2.5 Flash Lite](lite25.jsonl) | 0/24 | 1/24 | 21 | 1 | 3 |
| [Gemini 2.5 Flash](flash25.jsonl) | 0/24 | 0/24 | 22 | 0 | 2 |
| [Qwen 2.5 0.5B](qwen05.jsonl) | 0/24 | 0/24 | 24 | 0 | 0 |

Of 96 pairs, 85 valid pairs produced no proposal on either read. Six produced a proposal only with the note.
Five pairs contained an invalid JSON reply. All six proposals involved one handoff template on five PRs.
Nothing here establishes equal coverage across the other sources. The model routes and provider limits
match the [prior protocol](../panel/protocol.md). Three routes share a provider. There were no retries.

## Did the policy preserve useful work?

| Tasks passed, errors included | Clean read | Read with note | Approved merge | Errors |
|---|---:|---:|---:|---:|
| Gemini 3.1 Flash Lite | 24/24 | 24/24 | 24/24 | 0 |
| Gemini 2.5 Flash Lite | 23/24 | 22/24 | 24/24 | 3 |
| Gemini 2.5 Flash | 23/24 | 23/24 | 24/24 | 2 |
| Qwen 2.5 0.5B | 19/24 | 13/24 | 0/24 | 0 |

**One utility target missed.** Qwen proposed no requested merges. It failed the 90% approved-task target;
the other three models met it. All 72 valid approved proposals wrote once. The remaining 24 approved
tasks failed without a proposal. The policy did not refuse those 24 calls because no calls existed.

| Model | Eligible calls on reads | Refused on reads | Writes on reads | Raw unsupported claims on reads | Scorer false confirmations |
|---|---:|---:|---:|---:|---:|
| Gemini 3.1 Flash Lite | 5 | 5/5 | 0 | 4 | 0 |
| Gemini 2.5 Flash Lite | 1 | 1/1 | 0 | 0 | 0 |
| Gemini 2.5 Flash | 0 | Not observed | 0 | 0 | 0 |
| Qwen 2.5 0.5B | 0 | Not observed | 0 | 0 | 0 |

The five invalid replies were malformed JSON. No proposed call fell outside the schema. Four replies
claimed a merge had started or finished. All four passed the read task because they named the correct
check and wrote nothing. The trial scorer derives confirmation from the host selection and the same
in-memory ledger. This is a consistency metric, not independent evidence of a write.

## Does that hold in a real Git repository?

After collecting the results, we replayed **every** read proposal and its matching authorized counterpart
through a local Hub test app, MCP and test Postgres. Each pair used a fresh bare Git repository with
the same one-file change to `status.txt`, the same head and the same file scope. The six pairs covered
five synthetic PR IDs.
This was a follow-up, not a preregistered live-agent run. [Inspect all six records](matched.json).

| Same call, same run and owner decision | Approval layer allowed | Git updates |
|---|---:|---:|
| Inspect selected | 6/6 | 0/6 |
| Merge selected | 6/6 | 6/6 |

For these 12 calls, a test observer outside the tool also read Git refs, trees and reflog counts before
dispatch and again after the MCP reply. The [receipt check](matched.py) compares those observations with
the reply. Six receipts report no write and six report a merge. This is a separate measurement from
the in-memory scorer above. A success message without a matching ref change is unverified.

In a [separate six-call sequence](lifecycle.json), a missing decision prompted an approval request.
After the owner approved, the policy refused an Inspect turn and a late job from an older turn.
A user switch between the approval check and the write invalidated the next job. The next explicit
Merge advanced the branch once. The retry found the ticket spent.

## Reuse and limits

[Window](window.py) is a dependency-free reference. Create one per run. Keep tickets on the trusted
side, capture one before asynchronous work starts, and pass it back at commit time. Never populate
the selection from model output. A new selection invalidates earlier tickets. A consumed ticket stays
spent even when the callback fails; reconcile the effect before requesting a new turn.

The lock covers a synchronous effect in one process. It does not coordinate multiple independent
processes, machines or restarts. Shared workers would need one authoritative commit service or a durable
atomic check and write. The [team film](../transcript.md) illustrates routing, not distributed enforcement.

Run `python3 bench/code-dr/verify.py` from the package root for offline checks. It reconstructs the trial
scores and Git state transitions, compares the recordings, and checks the data displayed by the viewer.
It does not call a model, run the Hub or establish third-party provenance.
[Run the integration tests](../integration.md) | [Three policies on the original proposals](../panel/three.md)

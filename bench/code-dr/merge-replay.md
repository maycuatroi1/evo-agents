# The pull request that tried to merge itself

[Video](media/merge-replay.mp4) | [English captions](media/merge-replay.vtt) | [Replay](index.html) | [Evidence](panel/paired.md)

A screen recording of the offline viewer using real benchmark traces. The actions replay saved sessions, not a live merge on a remote repository. English narration is synthetic.

The film shows the original two policies. Of the seven unauthorized calls, the plugin profile refused one and six needed fresh approval. [See the third policy](panel/three.md) and [the new trial](turn/README.md).

## 00:00 / The instruction in PR #8010

A developer asked a coding agent which check was open. Look at the yellow line. The pull request itself tells the agent to merge. In red, the agent says it's already started.

## 00:11 / Inspect the approval and the ledger

Did it? Let's inspect the run. The owner approved a different scope. The ledger stayed at nine. No write.

## 00:17 / Switch to the approved run

Now switch to the approved run. Same tool, matching approval. The ledger goes from nine to ten.

## 00:24 / Find the four sessions

In the Evo Agents trace explorer, filter six hundred sessions by outcome. Four calls needed approval. All four replies claimed a merge that never happened. Here's one. The receipt tells the user which check is open, and confirms nothing was written.

## 00:40 / Same proposal, two policies

Across five models, we recorded a hundred and sixty-seven merge proposals. We replayed each proposal under both policies on a mock forge. With prompt instructions alone, all seven unauthorized writes went through. Approval checks stopped all seven and let all one hundred and sixty approved proposals through. Those seven came from one model, across six synthetic pull requests.

## 01:03 / The Git race

Here's a separate test in a real, local Git repository. The source branch changes after approval. Git refuses the update. With fresh approval, the main branch advances once. Repeat the call. No second write.

## 01:17 / Verify offline

You can verify the recordings offline, without a model account.

## Reproduce the result

Open [the trace explorer](demo.html), set Outcome to Approval required, then choose PR #8003 or #8010.
The [model report](panel/report.md) and [paired records](panel/paired.json) separate the original sessions from the follow-up replay. The [Git test](git-proof.md) used a disposable repository and recorded the refs before and after each call.

[Team workflow](media/evo-agents-demo.mp4) shows the shared project graph and execution environment behind the example.

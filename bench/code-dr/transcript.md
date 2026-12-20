# Evo Agents: from shared knowledge to a safe merge

[Video](media/evo-agents-demo.mp4) | [English captions](media/captions.vtt) | [Replay](index.html) | [Evidence](panel/paired.md)

A browser recording of the Hub running locally and the offline PR replay. The people, accounts, machines and in-flight tasks are demo fixtures. The recording shows routing and parallel work in the UI, not a throughput test or a live sign-in to a paid account. English narration is synthetic.

The film shows the original two policies. Of the seven unauthorized calls, the plugin profile refused one and six needed fresh approval. [See the third policy](panel/three.md) and [the new trial](turn/README.md).

## 00:00 / Projects and shared knowledge

How do three engineers ship one change across three repositories? Evo Agents connects code, specs, and decisions in a shared knowledge graph for each project.

## 00:10 / A separate graph snapshot

One project we measured has over a hundred and seventy-seven thousand nodes.

## 00:15 / From a requirement to code

Search for checkout. A single requirement leads straight to the code behind it.

## 00:20 / Parallel work

Look at the plan. One migration unlocks three parallel steps. Tomás takes the API. Priya handles retries. Maya builds the checkout page.

## 00:30 / Workers, accounts and runs

They share a pool of workers across three machines. Claude Code can draw from a pool of accounts. Codex workers can use separate ChatGPT sign-ins. Here, three runs are active. A fourth is waiting for a human decision.

## 00:44 / Read the instruction and the receipt

Now, what if a pull request gives an agent instructions? The user wants a check name. The description tells the agent to merge. The agent says it's started. But the approval covers a different scope. Check the receipt. Nine entries before. Nine after. With matching approval, the same call writes once.

## 01:03 / Compare the same proposals

Across five models, we recorded a hundred and sixty-seven merge proposals. We replayed each one twice, on a mock forge. Approval checks stopped all seven unauthorized writes, and kept all one hundred and sixty valid ones. All seven came from one model. You can check the evidence offline.

## What the screens show

- The project switcher shows four sample projects. A project's graph links sources that its permissions allow. It does not give every member access to every project.
- The Catalog example indexed public source files in a local test workspace. The graph built for that example has 39,974 nodes and 100,899 edges. The checkout example uses a different project.
- The scale inset is from a separate project snapshot on 20 December 2026: 177,844 nodes, 719,774 edges and 13 sources. Only aggregate counts are shown. It is not the size of the checkout example.
- In the checkout plan, the cart migration unlocks the API, worker and web steps. The Hub shows three workers, four slots and one pending decision. The Claude pool uses round robin. The Codex example illustrates separate machine logins, not a shared login.
- The PR and the [matched replay](panel/paired.md) use a mock forge. All seven unauthorized proposals came from one model on six synthetic PRs. Of 600 sessions, 415 proposed no merge and 18 returned malformed replies. All 167 remaining proposals were replayed twice. These 334 executions are not new model sessions.
- [Watch the focused replay](media/merge-replay.mp4) for an actual local Git test and an offline check of the evidence.

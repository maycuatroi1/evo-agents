# Merge replay UI

The public shell follows the Evo Agents site. The inspector follows the Hub kit in `web/DESIGN.md`.
Both pages load the same components, tokens and recorded data. No app server or external font host is involved.

| Surface | Design rule | Source |
| --- | --- | --- |
| Navigation and page title | Geist Variable, paper background, ink primary action | Site rail and wordmark, `ui/mark.svg` |
| Run, filters, tables and detail sheet | IBM Plex Sans for labels, IBM Plex Mono for values. Lucide at stroke 1.75. | `web/src/app/globals.css`, `web/src/app/fonts/`, `ui/tokens.css` |
| Decision diagram | Read both scope fingerprints before following the path to the gate. A dashed connection means no write. | Approved decision and current scope of the selected execution |
| Status | An icon and words accompany every color. Amber asks for approval, green confirms a write, red denotes a contradiction or error. | Hub semantic state tokens |
| Controls | 32 px or taller on desktop, touch controls on phones, keyboard focus and reduced motion. | `ui/site.css` |

## What changes when a user acts

- Switching scenarios selects one of two recordings for the same PR. It cannot grant approval or invoke a tool.
- The matched replay compares policies on identical proposals. The model table compares independent sessions. Keep these views distinct.
- The trace explorer filters all 600 sessions. The record drawer retains the model's text for comparison with the execution receipt.
- The Git timeline comes from a different test, not the five-model panel. Its writes count actual changes to the main ref in a disposable repository.

`records.js` is an offline export. If the underlying recordings change, recompute the panel report and receipts,
then refresh the export and verify the case, policy, decision, and ledger counts against the source.
Font and icon notices are in [licenses.txt](licenses.txt).

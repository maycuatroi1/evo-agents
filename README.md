# evo-creative-workspace

Independent creative workspace for the evo-agents hub: a private web app for creative and marketing teams who sign in
without a GitHub account. The hub issues the app's session through the `app-session` exchange, and the app calls the
hub only through the endpoints listed in `contracts/hub-seam.json`.

This repository is at step 4 of plan `evo-creative-workspace`: it holds the scaffold only. The application code is
added in a later step.

## Contract with the hub

`contracts/hub-seam.json` lists the hub endpoints the app consumes, as the hub's OpenAPI names them. The seam
`creative-hub-v1` in the evo-agents-harness repository checks that each of them still exists in the hub's OpenAPI.

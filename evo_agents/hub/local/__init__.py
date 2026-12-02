"""The local session: a Claude Code session on a member's own machine that the hub keeps as a run of kind ``local``.

The evo-hub plugin's hooks run ``sync``, which registers the session and reports its state, events and questions
through ``delivery``; ``store`` keeps what a session holds on this machine between its hooks, ``account`` tells which
Claude account it runs as, ``usage`` reads what it spent from its transcript, and ``outputs`` collects the files it made
for ``send`` (``evo-agents hub send``) to upload. ``spend`` is the hub's job ``hub.local_spend``, which reads the same
transcripts on the hub's side. The hub's routes of a local run are ``evo_agents.hub.server.runs.routes.local``.
"""

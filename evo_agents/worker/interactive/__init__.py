"""Interactive runs: a person drives a run's agent in its runtime's own terminal UI, in tmux on the worker.

``core`` hands the run over and back; ``tmux`` holds the tmux server, its sessions and the script a terminal UI starts
through; ``web`` is the worker's end of the web terminal, a websocket to the hub's relay joined to ``tmux attach`` on
a PTY (``pty``); ``transcript`` maps the session's transcript to the hub's events."""

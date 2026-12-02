"""The run API's service: public functions that check what a caller may do, query and move runs with SQLAlchemy Core
on ``evo_agents.hub.tables.core``, and return the models of ``evo_agents.hub.server.runs.models``. The routes call them,
and so do the modules around the run API (decisions, notifications, credentials, the Curator's night shift). ``state`` moves the runs, ``access`` and ``access_rules`` let
a run act as its owner and bound what its token reaches, ``reaper`` recovers the runs that lost their worker and
``reattach`` takes one back when its worker returns."""

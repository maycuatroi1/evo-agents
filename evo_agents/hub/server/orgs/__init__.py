"""The org chart on the hub (plan org-chart, docs/org-chart.md): its units, seats and ceilings as GET /v1/org shows
them and the writes of them, and the seats that end.

``routes.org`` passes the request's parts to the service: ``service.chart`` answers each request in one transaction,
``service.writes`` applies the rules of ``evo_agents.hub.org`` under the chart's lock and ``service.expiry`` ends the
seats past their end date (the job hub.expire_seats). ``repository.chart`` reads the chart, takes its lock and gives
every new users row its seat; ``models.chart`` holds the views and the bodies of the writes. lint-imports keeps the
layers in this order (contract hub-orgs-layers in pyproject.toml)."""

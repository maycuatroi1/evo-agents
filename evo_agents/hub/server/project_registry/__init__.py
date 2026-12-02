"""The project registry: registering a project, the projects a caller sees and their access to one, archiving a
project and a self-managed project's admins (the org chart is ``evo_agents.hub.server.orgs``). The route modules
``routes.projects``, ``routes.project_admin`` and ``routes.project_archive`` each pass the engine and the request's parts
to a public function of ``service``, which opens the transaction with ``UnitOfWork``; the SQL is in ``repository``
and the shapes in ``models`` (contract hub-project-registry-layers in pyproject.toml)."""

"""The project registry: registering a project, the projects a caller sees and their access to one, archiving a
project, a self-managed project's admins, and the org chart's routes. The route modules ``routes.projects``,
``routes.project_admin``, ``routes.project_archive`` and ``routes.org`` each pass the engine and the request's parts
to a public function of ``service``, which opens the transaction with ``UnitOfWork``; the SQL is in ``repository``
and the shapes in ``models`` (contract hub-project-registry-layers in pyproject.toml)."""

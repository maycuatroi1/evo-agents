"""Hub administration and the hub-wide settings around it: users and grants, the audit trail and every user's tokens,
the features, the branding, a project's DLP policy, the hub's health and its catalog of models. The routes are in
``routes`` (``admin``, ``admin_console``, ``features``, ``branding``, ``dlp_policy``, ``health`` and
``model_catalog``); each handler passes the request's parts and the app's engine to ``service``, which opens the
transaction, checks and decides; ``repository`` holds the SQL and ``models`` the API's shapes and limits (contract
hub-hub-admin-layers in pyproject.toml)."""

"""Skills on the hub; ``evo_agents.hub.server.skill_bundles.routes.skills`` describes their routes.

The package has four layers, which import-linter keeps in order (contract ``hub-skill-bundles-layers``): ``routes``
(``skills``), then ``service`` (who reads and publishes a skill, what the blob store is asked, what a route answers:
``skills``), ``repository`` (every SQL statement on skills and skill_versions, and what a skill reads of grants, blobs
and workers) and ``models`` (the bodies, the place of a skill, the audiences and the limits). Other modules import
``service``, ``repository`` and ``models``, never ``routes``.
"""

"""Blob uploads on the hub; ``evo_agents.hub.server.blob_store.routes.blobs`` describes their routes.

The package has four layers, which import-linter keeps in order (contract ``hub-blob-store-layers``): ``routes``
(``blobs``), then ``service`` (who may upload and commit, what the blob store is asked, what a route answers:
``uploads``; the app's blob store and the small blobs stored and read whole: ``store``), ``repository`` (every SQL
statement on blob_uploads and blobs) and ``models`` (the bodies, the holder, the refusals and the limits). Other
modules import ``service`` and ``models``, never ``routes``.
"""

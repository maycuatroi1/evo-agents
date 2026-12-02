"""A graph's snapshot in memory, which kg_search and the kg tools read on the hub: ``core`` the snapshot and its
view (``Snapshot``, ``SnapshotView``), ``rows`` and ``partitions`` its rows and partitions, ``csr`` its edges as
arrays, ``masks`` what a reader sees of them, ``fts`` and ``text`` its full-text tables, ``search`` and ``walk`` the
search and the walk on its arrays, ``impact`` the impact of a change read from it, and ``delta`` the snapshot a
build's changes make of an old one."""

"""Replaces what one source holds in a corpus with everything it has now, for sources read in the builder's own
process."""

from __future__ import annotations

from dataclasses import dataclass

from evo_agents.kg.corpus import BASE_EPOCH, Corpus, LogWriter
from evo_agents.kg.ids import epoch_to_iso, normalize_time, utc_now, uuid7

FIRST_TIME = epoch_to_iso(0)


@dataclass(frozen=True)
class Replaced:
    run_id: str | None
    written: int
    removed: int


def _record(corpus: Corpus, item: dict, known) -> dict:
    record = corpus.to_log_record({**item, "rev": item["hash"], "rev_time": item.get("rev_time") or FIRST_TIME})
    if known is not None:
        held = known.record.get("rev_time") or FIRST_TIME
        if normalize_time(held) > normalize_time(record["rev_time"]):
            record["rev_time"] = held
    return record


def replace_source(corpus: Corpus, source: str, items: list[dict], *, connector: str, project: str) -> Replaced:
    held = {record.item_id: record for record in corpus.items(source, include_deleted=True)}
    records = []
    for item in sorted(items, key=lambda found: found["id"]):
        known = held.pop(item["id"], None)
        record = _record(corpus, item, known)
        if known is None or known.deleted or known.record != record:
            records.append(record)
    written = len(records)
    for gone in sorted((r for r in held.values() if not r.deleted), key=lambda found: found.item_id):
        tombstone = {"type": "tombstone", "id": gone.item_id, "rev": gone.rev, "rev_time": gone.record.get("rev_time")}
        records.append({key: value for key, value in tombstone.items() if value is not None})
    if not records:
        return Replaced(None, 0, 0)
    run_id = uuid7()
    header = {"source": source, "connector": connector, "project": project, "epoch": BASE_EPOCH}
    writer = LogWriter(corpus, run_id, header)
    for record in records:
        writer.write(record)
    writer.close()
    with corpus.transaction():
        corpus.merge(writer.records, run_id)
        corpus.record_run(
            run_id,
            source=source,
            connector=connector,
            status="ok",
            started_at=writer.header["started_at"],
            finished_at=utc_now(),
            detail={"written": written, "removed": len(records) - written},
        )
    return Replaced(run_id, written, len(records) - written)


def drop_sources(corpus: Corpus, prefix: str, keep: set[str], *, connector: str, project: str) -> list[str]:
    dropped = [source for source in corpus.sources() if source.startswith(prefix) and source not in keep]
    for source in dropped:
        replace_source(corpus, source, [], connector=connector, project=project)
    return dropped


def keep_cursor(corpus: Corpus, source: str, cursor) -> bool:
    if corpus.cursor(source) == cursor:
        return False
    with corpus.transaction():
        corpus.set_cursor(source, cursor, uuid7())
    return True


__all__ = ["FIRST_TIME", "Replaced", "drop_sources", "keep_cursor", "replace_source"]

"""uuid7 ids sort in creation order, even inside one millisecond (ledger rows tie on ts and sort by id)."""

from __future__ import annotations

from qstudio_api.store import uuid7


def test_ids_made_back_to_back_sort_in_creation_order() -> None:
    ids = [uuid7() for _ in range(50_000)]
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)


def test_ids_stay_valid_version_7_uuids() -> None:
    import uuid

    u = uuid.UUID(uuid7())
    assert u.version == 7 and u.variant == uuid.RFC_4122

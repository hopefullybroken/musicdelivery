import pytest
from sqlalchemy.dialects.sqlite import dialect

from playlist_bot.db.models import (
    Playlist,
    PlaylistStatus,
    SubscriptionEvent,
    SubscriptionEventType,
    Track,
    TrackMatchStatus,
)


@pytest.mark.parametrize(
    ("column", "enum_type"),
    [
        (Playlist.__table__.c.status, PlaylistStatus),
        (Track.__table__.c.match_status, TrackMatchStatus),
        (SubscriptionEvent.__table__.c.event_type, SubscriptionEventType),
    ],
)
def test_enum_values_match_migration_labels_and_round_trip(column, enum_type):
    sql_enum = column.type
    expected_labels = [member.value for member in enum_type]
    bind_value = sql_enum.bind_processor(dialect())(next(iter(enum_type)))
    restored_member = sql_enum.result_processor(dialect(), None)(expected_labels[0])

    assert sql_enum.enums == expected_labels
    assert bind_value == expected_labels[0]
    assert restored_member is next(iter(enum_type))

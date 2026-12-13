from dataclasses import dataclass


def clean_text(value: object) -> str:
    """Normalise names coming from providers.

    Spotify separates artists with non-breaking spaces ("A,\xa0B"), which broke
    primary-artist detection and therefore the YouTube search query.
    """
    if value is None:
        return ""
    text = str(value).replace("\xa0", " ").replace("\u200b", "")
    return " ".join(text.split())


@dataclass(frozen=True)
class SourceTrack:
    position: int
    title: str
    artist: str
    album: str | None
    source_track_id: str


@dataclass(frozen=True)
class PlaylistInfo:
    playlist_id: str
    title: str
    author: str
    track_count: int
    tracks: list[SourceTrack]
    # Optional warning shown to the user, e.g. when only part of a large
    # playlist could be read.
    notice: str | None = None


@dataclass(frozen=True)
class MatchResult:
    found: bool
    confidence: float
    url: str | None
    title: str | None
    artist: str | None
    source: str

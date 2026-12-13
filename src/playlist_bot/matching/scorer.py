from dataclasses import dataclass
from difflib import SequenceMatcher

from playlist_bot.matching.normalizer import normalize_text, strip_noise, token_set

_GENERIC_ARTISTS = frozenset({"various artists", "va", "various", "разные исполнители", ""})


@dataclass
class ScoringWeights:
    """Tunable scoring weights. title + artist should sum to 1.0."""
    title: float = 0.60
    artist: float = 0.40
    album_bonus: float = 0.05
    duration_penalty: float = 0.15
    # Duration ratio window — outside this range the penalty is applied
    duration_min_ratio: float = 0.70
    duration_max_ratio: float = 1.40
    # Fast-exit threshold used by TrackMatcher (not enforced here)
    fast_exit_threshold: float = 0.92


_DEFAULT_WEIGHTS = ScoringWeights()


def compute_confidence(
    source_artist: str,
    source_title: str,
    candidate_artist: str,
    candidate_title: str,
    album_match: bool = False,
    duration_source: int | None = None,
    duration_candidate: int | None = None,
    weights: ScoringWeights = _DEFAULT_WEIGHTS,
) -> float:
    """
    Compute a [0, 1] confidence score for a source->candidate track pair.

    Features:
    - Token-overlap + fuzzy similarity for both title and artist
    - Adaptive artist weight: zeroed for compilations / unknown artists
    - Optional duration mismatch penalty
    - Optional album bonus
    """
    clean_src_title = strip_noise(source_title)
    clean_cand_title = strip_noise(candidate_title)

    src_title_tokens = token_set(clean_src_title)
    cand_title_tokens = token_set(clean_cand_title)

    if not src_title_tokens:
        return 0.0

    # Title score
    token_title_overlap = len(src_title_tokens & cand_title_tokens) / len(src_title_tokens)
    fuzzy_title_sim = SequenceMatcher(None, clean_src_title, clean_cand_title).ratio()
    title_score = max(token_title_overlap, fuzzy_title_sim * 0.9)

    # Adaptive artist weight: zero out for compilations / unknown artists
    normalized_src_artist = normalize_text(source_artist)
    is_generic = normalized_src_artist in _GENERIC_ARTISTS
    if is_generic or not source_artist.strip():
        artist_weight = 0.0
        title_weight = 1.0
    else:
        artist_weight = weights.artist
        title_weight = weights.title

    # Artist score
    if artist_weight > 0.0:
        src_artist_tokens = token_set(source_artist)
        cand_artist_tokens = token_set(candidate_artist)
        all_cand_tokens = cand_title_tokens | cand_artist_tokens

        token_artist_overlap = (
            len(src_artist_tokens & all_cand_tokens) / len(src_artist_tokens)
            if src_artist_tokens else 0.0
        )
        fuzzy_artist_sim = SequenceMatcher(
            None, normalized_src_artist, normalize_text(candidate_artist)
        ).ratio()
        artist_score = max(token_artist_overlap, fuzzy_artist_sim * 0.8)
    else:
        artist_score = 1.0  # Weight is 0, so this value doesn't affect score

    # Hard floor: if title is almost completely wrong, reject regardless of artist
    if title_score < 0.25:
        return 0.0

    # Composite score
    score = title_score * title_weight + artist_score * artist_weight

    # Album bonus
    if album_match:
        score += weights.album_bonus

    # Duration penalty: penalise if candidate duration is wildly different from source
    if duration_source and duration_candidate and duration_source > 0:
        ratio = duration_candidate / duration_source
        if not (weights.duration_min_ratio <= ratio <= weights.duration_max_ratio):
            score -= weights.duration_penalty

    return max(0.0, min(score, 1.0))


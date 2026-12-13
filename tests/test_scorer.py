from playlist_bot.matching.scorer import ScoringWeights, compute_confidence


def test_scorer_exact_match():
    conf = compute_confidence(
        source_artist="The Weeknd",
        source_title="Blinding Lights",
        candidate_artist="The Weeknd",
        candidate_title="Blinding Lights",
    )
    assert conf >= 0.95


def test_scorer_generic_artist_adaptive_weight():
    # When source artist is "Various Artists" or generic, title match should get 100% weight
    conf_generic = compute_confidence(
        source_artist="Various Artists",
        source_title="Cyberpunk Theme",
        candidate_artist="Marcin Przybyłowicz",
        candidate_title="Cyberpunk Theme",
    )
    assert conf_generic >= 0.90


def test_scorer_duration_penalty():
    # Same title and artist, but candidate is a 1-hour mix (3600s) for a 3-minute song (200s)
    conf_normal = compute_confidence(
        source_artist="Daft Punk",
        source_title="Get Lucky",
        candidate_artist="Daft Punk",
        candidate_title="Get Lucky",
        duration_source=200,
        duration_candidate=205,
    )

    conf_mismatched = compute_confidence(
        source_artist="Daft Punk",
        source_title="Get Lucky",
        candidate_artist="Daft Punk",
        candidate_title="Get Lucky",
        duration_source=200,
        duration_candidate=3600,
    )

    assert conf_normal > conf_mismatched
    assert round(conf_normal - conf_mismatched, 2) == 0.15


def test_scorer_custom_weights():
    custom = ScoringWeights(title=0.8, artist=0.2, album_bonus=0.1)
    conf = compute_confidence(
        source_artist="Artist",
        source_title="Unique Title",
        candidate_artist="Another Artist",
        candidate_title="Unique Title",
        album_match=True,
        weights=custom,
    )
    assert conf >= 0.8

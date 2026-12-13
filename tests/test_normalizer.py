from playlist_bot.matching.normalizer import (
    artist_overlap,
    build_search_query,
    strip_noise,
    title_similarity,
)


def test_strip_noise():
    assert strip_noise("Blinding Lights (Official Video)") == "blinding lights"
    assert strip_noise("Song [Remastered 2020]") == "song"
    assert strip_noise("Моя Игра (Официальный клип)") == "моя игра"
    assert strip_noise("Трек [Ремикс]") == "трек"
    assert strip_noise("Концертная песня (Лайв)") == "концертная песня"
    assert strip_noise("Акустическая версия (Акустика)") == "акустическая версия"


def test_primary_artist_russian_separator():
    from playlist_bot.matching.normalizer import extract_primary_artist

    assert extract_primary_artist("Miyagi & Эндшпиль") == "miyagi"
    assert extract_primary_artist("Big Baby Tape × Kizaru") == "big baby tape"


def test_build_search_query():
    query = build_search_query("The Weeknd", "Blinding Lights (Official Video)")
    assert "weeknd" in query
    assert "blinding lights" in query


def test_title_similarity():
    score = title_similarity("Blinding Lights", "Blinding Lights (Official Video)")
    assert score > 0.8


def test_artist_overlap():
    score = artist_overlap("The Weeknd", "The Weeknd, Daft Punk")
    assert score > 0.5

    score2 = artist_overlap("The Weeknd", "Drake")
    assert score2 < 0.3

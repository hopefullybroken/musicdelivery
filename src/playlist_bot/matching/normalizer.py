import re
import unicodedata
from functools import lru_cache

NOISE_PATTERNS = [
    re.compile(r"\(official\s+(?:music\s+)?video\)", re.IGNORECASE),
    re.compile(r"\(official\s+audio\)", re.IGNORECASE),
    re.compile(r"\[official\s+(?:music\s+)?video\]", re.IGNORECASE),
    re.compile(r"\(remaster(?:ed)?(?:\s+\d{4})?\)", re.IGNORECASE),
    re.compile(r"\[remaster(?:ed)?(?:\s+\d{4})?\]", re.IGNORECASE),
    re.compile(r"\(live(?:\s+at[^)]+)?\)", re.IGNORECASE),
    re.compile(r"\(acoustic(?:\s+version)?\)", re.IGNORECASE),
    re.compile(r"\(radio\s+edit\)", re.IGNORECASE),
    re.compile(r"\(single\s+version\)", re.IGNORECASE),
    re.compile(r"\(extended\s+mix\)", re.IGNORECASE),
    re.compile(r"\s*-\s*single$", re.IGNORECASE),
    re.compile(r"\s*-\s*ep$", re.IGNORECASE),
    re.compile(r"\(официальный\s+(?:музыкальный\s+)?клип\)", re.IGNORECASE),
    re.compile(r"\[официальный\s+(?:музыкальный\s+)?клип\]", re.IGNORECASE),
    re.compile(r"\(официальное\s+видео\)", re.IGNORECASE),
    re.compile(r"\[официальное\s+видео\]", re.IGNORECASE),
    re.compile(r"\(ремикс\)", re.IGNORECASE),
    re.compile(r"\[ремикс\]", re.IGNORECASE),
    re.compile(r"\(лайв(?:\s+версия)?\)", re.IGNORECASE),
    re.compile(r"\[живое\s+выступление\]", re.IGNORECASE),
    re.compile(r"\(акустика(?:\s+версия)?\)", re.IGNORECASE),
    re.compile(r"\(радио\s+версия\)", re.IGNORECASE),
    re.compile(r"\(расширенная\s+версия\)", re.IGNORECASE),
    re.compile(r"\(ремастер(?:инг)?(?:\s+\d{4})?\)", re.IGNORECASE),
]
FEAT_PATTERN = re.compile(r"\s*(?:\(|\[|\b)(?:feat\.?|ft\.?|featuring)\s+([^\)\]]+)(?:\)|\])?", re.IGNORECASE)
DASH_PATTERN = re.compile(r"[—–]")

@lru_cache(maxsize=20000)
def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = DASH_PATTERN.sub("-", text)
    return re.sub(r"\s+", " ", text).strip().lower()

@lru_cache(maxsize=20000)
def strip_noise(title: str) -> str:
    result = title
    for pattern in NOISE_PATTERNS:
        result = pattern.sub("", result)
    return normalize_text(result.strip())

@lru_cache(maxsize=20000)
def extract_primary_artist(artist: str) -> str:
    artist = FEAT_PATTERN.sub("", artist)
    for sep in (" & ", ", ", " × ", " x ", " X ", " ✕ "):
        if sep in artist:
            artist = artist.split(sep)[0]
    return normalize_text(artist.strip())

@lru_cache(maxsize=20000)
def token_set(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", normalize_text(text)))

def build_search_query(artist: str, title: str) -> str:
    return f"{extract_primary_artist(artist)} - {strip_noise(title)}"

@lru_cache(maxsize=20000)
def artist_overlap(artist_a: str, artist_b: str) -> float:
    tokens_a = token_set(extract_primary_artist(artist_a))
    tokens_b = token_set(extract_primary_artist(artist_b))
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)

@lru_cache(maxsize=20000)
def title_similarity(title_a: str, title_b: str) -> float:
    tokens_a = token_set(strip_noise(title_a))
    tokens_b = token_set(strip_noise(title_b))
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)

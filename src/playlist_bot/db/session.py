import asyncio
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from playlist_bot.config import get_settings

# One engine (and one connection pool) per running event loop.
#
# The bot process runs a single event loop for its whole life, so every
# Telegram update now shares one pool instead of opening a brand-new engine
# (and new database connections that were never closed) for each message.
# That leak exhausted PostgreSQL connections over time and made the bot stop
# answering until it was restarted.
#
# Celery tasks run each playlist inside their own ``asyncio.run()`` loop, so
# they get a private engine that must be released with ``dispose_engine()``
# before the loop closes.
_ENGINES: dict[tuple[asyncio.AbstractEventLoop, str], AsyncEngine] = {}
_FACTORIES: dict[tuple[asyncio.AbstractEventLoop, str], async_sessionmaker[AsyncSession]] = {}

# Telegram handlers and background playlist processing use separate pools, so
# a burst of long-running imports can never take every connection and leave
# /start or /help waiting for one.
DEFAULT = "default"
PROCESSING = "processing"
_POOL_SETTINGS = {
    DEFAULT: dict(pool_size=10, max_overflow=20, pool_timeout=30),
    PROCESSING: dict(pool_size=5, max_overflow=45, pool_timeout=120),
}


def _create_engine(purpose: str = DEFAULT) -> AsyncEngine:
    settings = get_settings()
    connect_args: dict = {}
    engine_kwargs: dict = dict(
        echo=False,
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    if settings.database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        # SQLite doesn't support connection pool tuning
    else:
        engine_kwargs.update(
            pool_recycle=1800,  # Recycle connections (avoids stale/killed conns)
            **_POOL_SETTINGS.get(purpose, _POOL_SETTINGS[DEFAULT]),
        )
    return create_async_engine(settings.database_url, **engine_kwargs)


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _forget_closed_loops() -> None:
    for key in [key for key in _ENGINES if key[0].is_closed()]:
        _ENGINES.pop(key, None)
        _FACTORIES.pop(key, None)


def get_engine(purpose: str = DEFAULT) -> AsyncEngine:
    """Return the engine bound to the current event loop, creating it once."""
    loop = _running_loop()
    if loop is None:
        # Called outside an event loop (scripts, tests): nothing to share.
        return _create_engine(purpose)

    key = (loop, purpose)
    engine = _ENGINES.get(key)
    if engine is None:
        _forget_closed_loops()
        engine = _create_engine(purpose)
        _ENGINES[key] = engine
    return engine


def get_session_factory(purpose: str = DEFAULT) -> async_sessionmaker[AsyncSession]:
    loop = _running_loop()
    if loop is None:
        return async_sessionmaker(get_engine(purpose), expire_on_commit=False)

    key = (loop, purpose)
    factory = _FACTORIES.get(key)
    if factory is None or _ENGINES.get(key) is None:
        factory = async_sessionmaker(get_engine(purpose), expire_on_commit=False)
        _FACTORIES[key] = factory
    return factory


async def dispose_engine() -> None:
    """Close every pooled connection owned by the current event loop."""
    loop = _running_loop()
    if loop is None:
        return
    for key in [key for key in _ENGINES if key[0] is loop]:
        _FACTORIES.pop(key, None)
        engine = _ENGINES.pop(key, None)
        if engine is not None:
            await engine.dispose()


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session

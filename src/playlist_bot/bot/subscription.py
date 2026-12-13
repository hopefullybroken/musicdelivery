import asyncio
import time

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)

from playlist_bot.config import get_settings
from playlist_bot.logging_setup import get_logger

logger = get_logger(__name__)

ACTIVE_STATUSES = {
    ChatMemberStatus.MEMBER,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.CREATOR,
    # Restricted users are still members of the channel.
    ChatMemberStatus.RESTRICTED,
}

# Positive answers are cached briefly so every link a user sends does not
# cost a getChatMember round-trip. Negative answers are never cached: a user
# who just subscribed must be let in on the next attempt.
_SUBSCRIBED_TTL_SECONDS = 600
_CHECK_TIMEOUT_SECONDS = 10
_subscribed_until: dict[int, float] = {}


def channel_url(channel: str) -> str:
    if channel.startswith("http"):
        return channel
    return f"https://t.me/{channel.lstrip('@')}"


def forget_subscription(user_id: int) -> None:
    _subscribed_until.pop(user_id, None)


async def check_channel_subscription(bot: Bot, user_id: int, use_cache: bool = True) -> bool:
    settings = get_settings()
    channel = settings.channel_id.strip()
    if not channel:
        return True  # Subscription gate disabled.

    now = time.monotonic()
    if use_cache and _subscribed_until.get(user_id, 0.0) > now:
        return True

    try:
        member = await asyncio.wait_for(
            bot.get_chat_member(chat_id=channel, user_id=user_id),
            timeout=_CHECK_TIMEOUT_SECONDS,
        )
    except (
        TelegramNetworkError,
        TelegramRetryAfter,
        TelegramServerError,
        TimeoutError,
    ) as exc:
        # Telegram is slow or unreachable. Do not lock people out of the bot
        # because of a transient error on Telegram's side.
        logger.warning("subscription_check_unavailable", user_id=user_id, error=str(exc))
        return True
    except (TelegramBadRequest, TelegramForbiddenError) as exc:
        # Usually a configuration problem: wrong CHANNEL_ID, or the bot is not
        # an administrator of the channel and cannot see its members.
        logger.error(
            "subscription_check_misconfigured",
            channel=channel,
            user_id=user_id,
            error=str(exc),
            hint="Add the bot to the channel as an administrator and check CHANNEL_ID",
        )
        return False
    except Exception as exc:
        logger.warning("subscription_check_failed", user_id=user_id, error=str(exc))
        return False

    subscribed = member.status in ACTIVE_STATUSES
    if member.status == ChatMemberStatus.RESTRICTED:
        subscribed = bool(getattr(member, "is_member", True))
    if subscribed:
        _subscribed_until[user_id] = now + _SUBSCRIBED_TTL_SECONDS
    else:
        forget_subscription(user_id)
    return subscribed

import logging
from typing import Optional

from aiogram import Bot
from sqlalchemy import select

from bot.config import settings
from bot.services.database import async_session
from bot.models.user import User

logger = logging.getLogger(__name__)


def resolve_customer_name(telegram_name: Optional[str], db_user: Optional[User]) -> str:
    """Prefer the registered full name, but keep a safe fallback for unknown users."""
    if db_user and getattr(db_user, "full_name", None):
        full_name = str(db_user.full_name).strip()
        if full_name:
            return full_name

    if telegram_name and str(telegram_name).strip():
        return str(telegram_name).strip()

    return "Unknown customer"


async def save_screenshot_to_channel(bot: Bot, file_id: str, booking_id: int, user_name: str, user_id: int) -> str:
    """
    Save payment screenshot to Telegram channel.
    Returns the message link that admin can click to view.
    """
    try:
        # Get the registered name from database; prefer it over Telegram display data.
        async with async_session() as session:
            result = await session.execute(select(User).where(User.user_id == user_id))
            user = result.scalar_one_or_none()
            registered_name = resolve_customer_name(user_name, user)
        
        caption = (
            f"Payment for Booking #{booking_id}\n"
            f"Customer: {registered_name}"
        )
        
        msg = await bot.send_photo(
            chat_id=settings.PAYMENTS_CHANNEL_ID,
            photo=file_id,
            caption=caption
        )
        
        channel_id = str(settings.PAYMENTS_CHANNEL_ID).replace('-100', '')
        link = f"https://t.me/c/{channel_id}/{msg.message_id}"
        
        logger.info(f"Screenshot saved to channel: {link}")
        return link
        
    except Exception as e:
        logger.error(f"Failed to save screenshot to channel: {e}")
        raise
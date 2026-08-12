from aiogram import Router, F
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, CallbackQuery, WebAppInfo
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from sqlalchemy import select
import re
from urllib.parse import quote_plus

from bot.config import settings
from bot.states.registration import RegistrationStates
from bot.keyboards.inline import language_keyboard, main_menu_keyboard, admin_menu_keyboard
from bot.services.database import async_session
from bot.services.settings import get_setting, refresh_cache
from bot.services.working_hours import DAY_NAMES_AM, DAY_NAMES_EN, get_all_schedules
from bot.models.user import User
from bot.utils.ethiopian_time import to_ethiopian_time
from bot.utils.time_format import to_12h_str, to_ethiopian_display

router = Router()

LANG_AMHARIC = "am"
LANG_ENGLISH = "en"
MIN_NAME_LENGTH = 2
MAX_NAME_LENGTH = 100


def _time_to_str(value) -> str:
    return value.strftime("%H:%M")


def _format_hours_line(schedule, lang: str) -> str:
    day_name = DAY_NAMES_AM[schedule.day_of_week] if lang == LANG_AMHARIC else DAY_NAMES_EN[schedule.day_of_week]

    if not schedule.is_working_day:
        closed = "እረፍት" if lang == LANG_AMHARIC else "Closed"
        return f"{day_name}: {closed}"

    opening = _time_to_str(schedule.opening_time)
    closing = _time_to_str(schedule.closing_time)
    hours = f"{to_12h_str(opening)} - {to_12h_str(closing)}"

    if lang == LANG_AMHARIC:
        hours = f"{hours} ({to_ethiopian_display(opening)} - {to_ethiopian_display(closing)})"

    return f"{day_name}: {hours}"


def _format_working_hours_summary(schedules: list, lang: str) -> str:
    if not schedules:
        return ""

    return "\n".join(_format_hours_line(schedule, lang) for schedule in schedules)


def _build_google_maps_url(shop_address: str, configured_url: str = "") -> str:
    configured_url = configured_url.strip()
    if configured_url:
        return configured_url

    return f"https://www.google.com/maps/search/?api=1&query={quote_plus(shop_address.strip())}"


def _build_shop_map_web_app_url(base_url: str) -> str:
    return f"{base_url.strip().rstrip('/')}/shop-map"


def validate_ethiopian_phone(phone: str) -> bool:
    pattern = r'^(0[97]\d{8}|\+251[97]\d{8})$'
    return bool(re.match(pattern, phone))


def sanitize_name(name: str) -> str:
    return re.sub(r'[<>{}]', '', name).strip()


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    user_id = message.from_user.id

    if user_id == settings.ADMIN_USER_ID:
        await refresh_cache()
        shop_name = await get_setting("SHOP_NAME", settings.SHOP_NAME)
        await message.answer(
            f"🛡️ Welcome Admin!\n\n{shop_name} Dashboard",
            reply_markup=admin_menu_keyboard()
        )
        return

    try:
        async with async_session() as session:
            result = await session.execute(select(User).where(User.user_id == user_id))
            user = result.scalar_one_or_none()
    except Exception:
        await message.answer("An error occurred. Please try again later.")
        return

    if user:
        shop_name = await get_setting("SHOP_NAME", settings.SHOP_NAME)
        if user.language == LANG_AMHARIC:
            text = f"✨ እንኳን ደህና መጡ {user.full_name}!\n\nወደ {shop_name} በደህና መጡ።"
        else:
            text = f"✨ Welcome back {user.full_name}!\n\nYou're at {shop_name}."
        await message.answer(text, reply_markup=main_menu_keyboard(user.language))
    else:
        await message.answer(
            "👋 Welcome to Crown Barber Shop!\n\n"
            "ቋንቋ ይምረጡ / Choose your language:",
            reply_markup=language_keyboard()
        )
        await state.set_state(RegistrationStates.waiting_for_language)


@router.callback_query(F.data.in_(["lang_am", "lang_en"]), RegistrationStates.waiting_for_language)
async def process_language(callback: CallbackQuery, state: FSMContext):
    lang = LANG_AMHARIC if callback.data == "lang_am" else LANG_ENGLISH
    await state.update_data(language=lang)

    if lang == LANG_AMHARIC:
        await callback.message.edit_text("🪪 ስምዎን ያስገቡ:")
    else:
        await callback.message.edit_text("🪪 Please enter your full name:")

    await state.set_state(RegistrationStates.waiting_for_name)
    await callback.answer()


@router.message(RegistrationStates.waiting_for_name)
async def process_name(message: Message, state: FSMContext):
    full_name = sanitize_name(message.text.strip())

    if len(full_name) < MIN_NAME_LENGTH or len(full_name) > MAX_NAME_LENGTH:
        data = await state.get_data()
        lang = data.get('language', LANG_ENGLISH)
        if lang == LANG_AMHARIC:
            await message.answer(f"ከ{MIN_NAME_LENGTH} እስከ {MAX_NAME_LENGTH} ፊደላት ያስገቡ:")
        else:
            await message.answer(f"Please enter {MIN_NAME_LENGTH}-{MAX_NAME_LENGTH} characters:")
        return

    await state.update_data(full_name=full_name)

    data = await state.get_data()
    lang = data.get('language', LANG_ENGLISH)

    if lang == LANG_AMHARIC:
        await message.answer("📱 ስልክ ቁጥርዎን ያስገቡ (0911223344):")
    else:
        await message.answer("📱 Please enter your phone number (0911223344):")

    await state.set_state(RegistrationStates.waiting_for_phone)


@router.message(RegistrationStates.waiting_for_phone)
async def process_phone(message: Message, state: FSMContext):
    phone = message.text.strip()
    data = await state.get_data()
    lang = data.get('language', LANG_ENGLISH)

    if not validate_ethiopian_phone(phone):
        if lang == LANG_AMHARIC:
            await message.answer("ትክክለኛ ስልክ ቁጥር ያስገቡ (0911223344 ወይም +251911223344):")
        else:
            await message.answer("Please enter a valid phone number (0911223344 or +251911223344):")
        return

    full_name = data.get('full_name')
    if not full_name:
        await message.answer("Session expired. Please /start again.")
        await state.clear()
        return

    user_id = message.from_user.id

    try:
        async with async_session() as session:
            existing = await session.execute(
                select(User).where(User.phone_number == phone)
            )
            if existing.scalar_one_or_none():
                if lang == LANG_AMHARIC:
                    await message.answer("ይህ ስልክ ቁጥር አስቀድሞ ተመዝግቧል። ሌላ ቁጥር ያስገቡ:")
                else:
                    await message.answer("This phone number is already registered.")
                return

            new_user = User(
                user_id=user_id,
                full_name=full_name,
                phone_number=phone,
                language=lang
            )
            session.add(new_user)
            await session.commit()

    except Exception:
        if lang == LANG_AMHARIC:
            await message.answer("የቴክኒክ ችግር ተከስቷል። እንደገና ይሞክሩ።")
        else:
            await message.answer("A technical error occurred. Please try again.")
        return

    if lang == LANG_AMHARIC:
        text = f"✅ ምዝገባ ተጠናቋል! እንኳን ደህና መጡ {full_name}!"
    else:
        text = f"✅ Registration complete! Welcome {full_name}!"

    await message.answer(text, reply_markup=main_menu_keyboard(lang))
    await state.clear()

    try:
        await message.bot.send_message(
            chat_id=settings.ADMIN_USER_ID,
            text=f"New Customer!\n\nName: {full_name}\nPhone: {phone}\nLanguage: {lang}"
        )
    except Exception:
        pass


@router.callback_query(F.data == "change_language")
async def change_language(callback: CallbackQuery, state: FSMContext):
    await callback.message.edit_text(
        "🌍 ቋንቋ ይምረጡ / Choose your language:",
        reply_markup=language_keyboard()
    )
    await state.set_state(RegistrationStates.changing_language)
    await callback.answer()


@router.callback_query(F.data.in_(["lang_am", "lang_en"]), RegistrationStates.changing_language)
async def update_language(callback: CallbackQuery, state: FSMContext):
    lang = "am" if callback.data == "lang_am" else "en"
    user_id = callback.from_user.id

    async with async_session() as session:
        result = await session.execute(select(User).where(User.user_id == user_id))
        user = result.scalar_one_or_none()
        if user:
            user.language = lang
            await session.commit()

    await state.clear()

    if lang == 'am':
        text = "ቋንቋዎ ወደ አማርኛ ተቀይሯል።"
    else:
        text = "Language changed to English."

    await callback.message.edit_text(text, reply_markup=main_menu_keyboard(lang))
    await callback.answer()


@router.callback_query(F.data == "about")
async def about_shop(callback: CallbackQuery):
    user_id = callback.from_user.id

    async with async_session() as session:
        result = await session.execute(select(User).where(User.user_id == user_id))
        user = result.scalar_one_or_none()

    lang = user.language if user else 'en'

    shop_name = await get_setting("SHOP_NAME", settings.SHOP_NAME)
    shop_address = await get_setting("SHOP_ADDRESS", settings.SHOP_ADDRESS)
    shop_phone = await get_setting("SHOP_PHONE", settings.SHOP_PHONE)
    schedules = await get_all_schedules()
    hours_summary = _format_working_hours_summary(schedules, lang)
    hours_block = f"\n{hours_summary}\n" if hours_summary else "\n"

    if lang == 'am':
        text = (
            f"✨ {shop_name}\n\n"
            f"📍 አድራሻ: {shop_address}\n"
            f"📞 ስልክ: {shop_phone}\n"
            f"🕐 የስራ ሰዓት:{hours_block}\n"
            f"እንኳን በደህና መጡ!"
        )
    else:
        text = (
            f"✨ {shop_name}\n\n"
            f"📍 Address: {shop_address}\n"
            f"📞 Phone: {shop_phone}\n"
            f"🕐 Hours:{hours_block}\n"
            f"Welcome!"
        )

    configured_maps_url = await get_setting("GOOGLE_MAPS_URL", settings.GOOGLE_MAPS_URL)
    web_app_base_url = await get_setting("WEB_APP_BASE_URL", settings.WEB_APP_BASE_URL)
    maps_url = _build_google_maps_url(shop_address, configured_maps_url)

    map_text = "🗺️ Show map" if lang == 'en' else "🗺️ ካርታ ይመልከቱ"
    back_text = "🔙 Back" if lang == 'en' else "🔙 ተመለስ"

    map_button = InlineKeyboardButton(text=map_text, url=maps_url)
    if web_app_base_url.strip().startswith("https://"):
        map_button = InlineKeyboardButton(
            text=map_text,
            web_app=WebAppInfo(url=_build_shop_map_web_app_url(web_app_base_url)),
        )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [map_button],
        [InlineKeyboardButton(text=back_text, callback_data="back_to_main")]
    ])

    await callback.message.edit_text(
        text,
        reply_markup=keyboard,
        disable_web_page_preview=True,
    )
    await callback.answer()

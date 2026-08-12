import asyncio
import logging
import os
import sys
from html import escape
from threading import Thread
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import quote_plus

from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.client.bot import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.config import settings
from bot.services.database import check_connection, engine
from bot.services.notification import check_and_send_reminders, send_daily_summary, expire_pending_bookings
from bot.services.settings import refresh_cache
from bot.handlers.start import router as start_router
from bot.handlers.booking import router as booking_router
from bot.handlers.payment import router as payment_router
from bot.handlers.admin import router as admin_router
from bot.handlers.rating import router as rating_router

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stdout
)
logger = logging.getLogger(__name__)


class HealthHandler(BaseHTTPRequestHandler):
    """Simple health check handler for Render port detection"""
    
def do_GET(self):
    path = self.path.split("?")[0]
    logger.info(f"Health server received: path={path}")
    
    if path == "/shop-map" or path == "/shop-map/":
        body = build_shop_map_page().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return

    # Everything else returns OK
    self.send_response(200)
    self.send_header('Content-type', 'text/plain')
    self.end_headers()
    self.wfile.write(b'OK')
    
    def log_message(self, format, *args):
        pass  # Suppress HTTP logs


def build_shop_map_page() -> str:
    shop_name = escape(settings.SHOP_NAME)
    shop_address = escape(settings.SHOP_ADDRESS)
    maps_url = settings.GOOGLE_MAPS_URL.strip()
    if not maps_url:
        maps_url = f"https://www.google.com/maps/search/?api=1&query={quote_plus(settings.SHOP_ADDRESS)}"

    try:
        latitude = float(settings.SHOP_LATITUDE)
        longitude = float(settings.SHOP_LONGITUDE)
    except ValueError:
        latitude = 9.0323625
        longitude = 38.7606094

    # Google Maps embed URL - works on all devices
    google_embed = f"https://www.google.com/maps/embed/v1/place?q={latitude},{longitude}&zoom=17"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
  <title>{shop_name}</title>
  <script src="https://telegram.org/js/telegram-web-app.js"></script>
  <style>
    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    body {{ 
      font-family: -apple-system, BlinkMacSystemFont, sans-serif;
      background: #ffffff;
    }}
    .header {{
      padding: 12px 16px;
      background: #ffffff;
      border-bottom: 1px solid #e0e0e0;
    }}
    .header h1 {{ font-size: 17px; margin-bottom: 2px; }}
    .header p {{ font-size: 13px; color: #666; }}
    .map-container {{
      width: 100%;
      height: calc(100vh - 120px);
    }}
    iframe {{
      width: 100%;
      height: 100%;
      border: 0;
    }}
    .footer {{
      padding: 10px 16px;
      background: #ffffff;
      border-top: 1px solid #e0e0e0;
    }}
    .footer a {{
      display: block;
      padding: 12px;
      border-radius: 8px;
      background: #1a73e8;
      color: #ffffff;
      text-align: center;
      text-decoration: none;
      font-weight: 600;
      font-size: 15px;
    }}
  </style>
</head>
<body>
  <div class="header">
    <h1>{shop_name}</h1>
    <p>{shop_address}</p>
  </div>
  <div class="map-container">
    <iframe src="{google_embed}" allowfullscreen loading="lazy"></iframe>
  </div>
  <div class="footer">
    <a href="{escape(maps_url)}" target="_blank" rel="noopener">Open in Google Maps App</a>
  </div>
  <script>
    try {{
      window.Telegram.WebApp.ready();
      window.Telegram.WebApp.expand();
    }} catch(e) {{}}
  </script>
</body>
</html>"""


def run_health_server():
    """Run a minimal HTTP server on port 10000 for Render"""
    port = int(os.environ.get("PORT", "10000"))
    server = HTTPServer(('0.0.0.0', port), HealthHandler)
    logger.info(f"Health server running on port {port}")
    server.serve_forever()


async def main():
    if not await check_connection():
        logger.error("Database connection failed!")
        sys.exit(1)
    
    logger.info("Database connected")
    
    await refresh_cache()
    logger.info("Settings cache loaded")
    
    bot = Bot(
        token=settings.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML)
    )
    
    dp = Dispatcher(storage=MemoryStorage())
    
    await bot.set_my_commands([
        BotCommand(command="start", description="Open the main menu"),
    ])
    
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Open the main menu"),
            BotCommand(command="admin", description="Admin panel"),
        ],
        scope=BotCommandScopeChat(chat_id=settings.ADMIN_USER_ID)
    )
    
    dp.include_router(start_router)
    dp.include_router(booking_router)
    dp.include_router(payment_router)
    dp.include_router(admin_router)
    dp.include_router(rating_router)
    
    scheduler = AsyncIOScheduler()
    
    scheduler.add_job(
        check_and_send_reminders,
        'interval',
        minutes=5,
        args=[bot],
        id='reminders'
    )
    
    scheduler.add_job(
        expire_pending_bookings,
        'interval',
        minutes=10,
        id='expire_pending_bookings'
    )

    scheduler.add_job(
        send_daily_summary,
        'cron',
        hour=20,
        minute=0,
        args=[bot],
        id='daily_summary'
    )
    
    scheduler.start()
    logger.info("Scheduler started")
    
    # Start health check server in a separate thread
    health_thread = Thread(target=run_health_server, daemon=True)
    health_thread.start()
    
    logger.info("Bot is running...")
    
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown()
        await bot.session.close()
        await engine.dispose()
        logger.info("Bot stopped cleanly")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")

import asyncio
import os
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, Command
from aiogram.types import Message

BOT_TOKEN = os.environ["BOT_TOKEN"]
PORT = int(os.environ.get("PORT", 8080))

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- команды бота ---
@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer("Привет! Я снова на связи 🎉")

@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer("Напиши мне любое сообщение — я отвечу.")

# заглушка-эхо, чтобы проверить что всё работает
@dp.message()
async def echo(message: Message):
    await message.answer(f"Ты написал: {message.text}")

# --- маленький HTTP-сервер, чтобы Render видел что сервис живой ---
async def health(request: web.Request) -> web.Response:
    return web.Response(text="OK")

async def start_http():
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=PORT)
    await site.start()
    print(f"HTTP сервер на порту {PORT} запущен")

async def main():
    await start_http()
    print("Запускаю polling...")
    # важно: удаляем старый webhook, чтобы не было конфликта
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

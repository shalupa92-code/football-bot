import asyncio
import os
import logging
from datetime import datetime, timedelta
from aiohttp import web, ClientSession
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, Command
from aiogram.types import Message

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_KEY = os.environ["API_FOOTBALL_KEY"]
PORT = int(os.environ.get("PORT", 8080))
ADMIN_ID = int(os.environ["ADMIN_ID"])

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

match_stats = {}

THRESHOLDS = {
    "shots_on_target": 3,
    "corners": 2,
}

# Лиги для мониторинга (экономит лимит 100 запросов/день).
# Пустой список [] = проверять ВСЕ лиги (осторожно, быстро сожрёт лимит).
ALLOWED_LEAGUES = ["Premier League", "La Liga", "Bundesliga", "Serie A", "Ligue 1"]


async def get_live_matches(session):
    url = "https://v3.football.api-sports.io/fixtures?live=all"
    headers = {"x-apisports-key": API_KEY}
    try:
        async with session.get(url, headers=headers) as resp:
            logger.info(f"API запрос live-матчей: статус {resp.status}")
            remaining = resp.headers.get("x-requests-remaining")
            if remaining is not None:
                logger.info(f"Осталось запросов API на сегодня: {remaining}")
                if int(remaining) < 10:
                    logger.warning("⚠️ КРИТИЧЕСКИ МАЛО ЗАПРОСОВ API! Пауза.")
                    return []
            data = await resp.json()
            if resp.status != 200:
                errs = data.get("errors", {}) if isinstance(data, dict) else {}
                logger.error(f"Ошибка API {resp.status}: {errs}")
                return []
            matches = data.get("response", [])
            logger.info(f"Получено live-матчей: {len(matches)}")
            return matches
    except Exception as e:
        logger.error(f"Ошибка запроса live-матчей: {e}")
        return []


async def get_match_statistics(session, fixture_id):
    url = f"https://v3.football.api-sports.io/fixtures/statistics?fixture={fixture_id}"
    headers = {"x-apisports-key": API_KEY}
    try:
        async with session.get(url, headers=headers) as resp:
            if resp.status != 200:
                logger.error(f"Ошибка API статистики для матча {fixture_id}")
                return []
            return (await resp.json()).get("response", [])
    except Exception as e:
        logger.error(f"Ошибка запроса статистики для матча {fixture_id}: {e}")
        return []


def extract_stats(statistics):
    stats = {"home": {}, "away": {}}
    for i, team_stat in enumerate(statistics):
        team = "home" if i == 0 else "away"
        for stat in team_stat.get("statistics", []):
            type_ = stat.get("type")
            value = stat.get("value")
            if type_ == "Shots on Goal":
                stats[team]["shots_on_target"] = int(value) if value else 0
            elif type_ == "Corner Kicks":
                stats[team]["corners"] = int(value) if value else 0
    return stats


async def check_matches():
    logger.info("=" * 50)
    logger.info("Начинаю проверку матчей...")
    async with ClientSession() as session:
        matches = await get_live_matches(session)
        if not matches:
            logger.info("Live-матчей нет или ошибка API. Жду 15 минут.")
            return

        current_fixture_ids = {m["fixture"]["id"] for m in matches}
        for fid in list(match_stats.keys()):
            if fid not in current_fixture_ids:
                del match_stats[fid]

        logger.info(f"Проверяю {len(matches)} live-матчей")
        for match in matches:
            try:
                fixture_id = match["fixture"]["id"]
                league = match["league"]["name"]
                country = match["league"]["country"]
                home_team = match["teams"]["home"]["name"]
                away_team = match["teams"]["away"]["name"]
                elapsed = match["fixture"]["status"]["elapsed"]
                home_goals = match["goals"]["home"] or 0
                away_goals = match["goals"]["away"] or 0

                if ALLOWED_LEAGUES and league not in ALLOWED_LEAGUES:
                    continue
                if elapsed < 15:
                    continue

                statistics = await get_match_statistics(session, fixture_id)
                if not statistics:
                    continue

                current_stats = extract_stats(statistics)
                home_shots = current_stats["home"].get("shots_on_target", 0)
                away_shots = current_stats["away"].get("shots_on_target", 0)
                home_corners = current_stats["home"].get("corners", 0)
                away_corners = current_stats["away"].get("corners", 0)

                if home_shots < 1 and away_shots < 1:
                    continue

                if fixture_id in match_stats:
                    prev = match_stats[fixture_id]
                    if datetime.now() - prev["time"] >= timedelta(minutes=10):
                        hs = home_shots - prev["home"].get("shots_on_target", 0)
                        as_ = away_shots - prev["away"].get("shots_on_target", 0)
                        hc = home_corners - prev["home"].get("corners", 0)
                        ac = away_corners - prev["away"].get("corners", 0)
                        logger.info(f"Разница {home_team} vs {away_team}: удары +{hs}/+{as_}, угловые +{hc}/+{ac}")
                        if (hs >= THRESHOLDS["shots_on_target"] or as_ >= THRESHOLDS["shots_on_target"] or
                                hc >= THRESHOLDS["corners"] or ac >= THRESHOLDS["corners"]):
                            msg = (
                                f"⚽ <b>СИГНАЛ</b>\n\n"
                                f"🏆 {country} - {league}\n"
                                f"{home_team} vs {away_team}\n"
                                f"⏱ {elapsed} мин | Счёт: {home_goals}:{away_goals}\n\n"
                                f"📈 <b>За последние ~15 мин:</b>\n"
                                f"• Удары в створ: +{hs} (дома), +{as_} (гости)\n"
                                f"• Угловые: +{hc} (дома), +{ac} (гости)\n\n"
                                f"🔥 <b>Активность растёт!</b>"
                            )
                            await bot.send_message(ADMIN_ID, msg, parse_mode="HTML")
                            logger.info(f"✅ СИГНАЛ ОТПРАВЛЕН: {home_team} vs {away_team}")
                else:
                    logger.info(f"Первый раз вижу матч {home_team} vs {away_team}, сохраняю базу")

                match_stats[fixture_id] = {
                    "time": datetime.now(),
                    "home": current_stats["home"],
                    "away": current_stats["away"],
                }
            except Exception as e:
                logger.error(f"Ошибка обработки матча: {e}")
                continue
        logger.info("Проверка завершена.")
        logger.info("=" * 50)


@dp.message(CommandStart())
async def cmd_start(message: Message):
    if message.from_user.id == ADMIN_ID:
        await message.answer("🤖 Бот мониторинга запущен!\nСигналы будут приходить сюда.")
    else:
        await message.answer("❌ Доступ запрещён.")


@dp.message(Command("status"))
async def cmd_status(message: Message):
    if message.from_user.id == ADMIN_ID:
        await message.answer(
            f"📊 Отслеживается матчей: {len(match_stats)}\n"
            f"Пороги: удары >= {THRESHOLDS['shots_on_target']}, угловые >= {THRESHOLDS['corners']}"
        )


async def monitor_loop():
    logger.info("🚀 МОНИТОРИНГ ЗАПУЩЕН")
    while True:
        try:
            await check_matches()
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Критическая ошибка в мониторинге: {e}")
        try:
            await asyncio.sleep(900)
        except asyncio.CanceledError:
            break


async def health(request: web.Request) -> web.Response:
    return web.Response(text="OK")


async def start_http():
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=PORT)
    await site.start()
    logger.info(f"HTTP сервер на порту {PORT} запущен")


async def main():
    print("🚀🚀🚀 БОТ ЗАПУСКАЕТСЯ (новый код) 🚀🚀🚀", flush=True)
    logger.info("=" * 50)
    logger.info("ЗАПУСК БОТА")
    logger.info(f"API_KEY: {API_KEY[:8]}...{API_KEY[-4:]}")
    logger.info(f"ADMIN_ID: {ADMIN_ID}")
    logger.info("=" * 50)

    await start_http()
    await bot.delete_webhook(drop_pending_updates=True)
    monitor_task = asyncio.create_task(monitor_loop())
    logger.info(f"Мониторинг запущен как задача: {monitor_task}")
    logger.info("Запускаю polling...")
    try:
        await dp.start_polling(bot)
    finally:
        monitor_task.cancel()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())

import asyncio
import os
import json
import logging
from datetime import datetime, timedelta
from aiohttp import web, ClientSession
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message

# Настройка логирования
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_KEY = os.environ["API_FOOTBALL_KEY"]
PORT = int(os.environ.get("PORT", 8080))
ADMIN_ID = int(os.environ["ADMIN_ID"])

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

match_stats = {}

# Пороги для сигналов (можно снизить для тестирования)
THRESHOLDS = {
    "shots_on_target": 3,
    "corners": 2,
}

async def get_live_matches(session):
    """Получить список live-матчей"""
    url = "https://v3.football.api-sports.io/fixtures?live=all"
    headers = {"x-apisports-key": API_KEY}
    
    try:
        async with session.get(url, headers=headers) as resp:
            logger.info(f"API запрос live-матчей: статус {resp.status}")
            data = await resp.json()
            
            if resp.status != 200:
                logger.error(f"Ошибка API: {data}")
                return []
            
            matches = data.get("response", [])
            logger.info(f"Получено live-матчей: {len(matches)}")
            return matches
    except Exception as e:
        logger.error(f"Ошибка запроса live-матчей: {e}")
        return []

async def get_match_statistics(session, fixture_id):
    """Получить статистику матча"""
    url = f"https://v3.football.api-sports.io/fixtures/statistics?fixture={fixture_id}"
    headers = {"x-apisports-key": API_KEY}
    
    try:
        async with session.get(url, headers=headers) as resp:
            data = await resp.json()
            
            if resp.status != 200:
                logger.error(f"Ошибка API статистики для матча {fixture_id}: {data}")
                return []
            
            return data.get("response", [])
    except Exception as e:
        logger.error(f"Ошибка запроса статистики для матча {fixture_id}: {e}")
        return []

def extract_stats(statistics):
    """Извлечь нужную статистику"""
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
            elif type_ == "Dangerous Attacks":
                stats[team]["dangerous_attacks"] = int(value) if value else 0
    
    return stats

async def check_matches():
    """Основная функция мониторинга"""
    logger.info("=" * 50)
    logger.info("Начинаю проверку матчей...")
    
    async with ClientSession() as session:
        # 1. Получаем live-матчи
        matches = await get_live_matches(session)
        
        if not matches:
            logger.info("Live-матчей нет или ошибка API. Жду 15 минут.")
            return
        
        logger.info(f"Проверяю {len(matches)} live-матчей")
        
        for match in matches:
            try:
                fixture_id = match["fixture"]["id"]
                league = match["league"]["name"]
                country = match["league"]["country"]
                teams = match["teams"]
                home_team = teams["home"]["name"]
                away_team = teams["away"]["name"]
                elapsed = match["fixture"]["status"]["elapsed"]
                goals = match["goals"]
                home_goals = goals["home"] if goals["home"] else 0
                away_goals = goals["away"] if goals["away"] else 0
                
                logger.info(f"Матч: {home_team} vs {away_team} ({elapsed} мин)")
                
                # Фильтр: только матчи где прошло >15 минут
                if elapsed < 15:
                    logger.info(f"  Пропуск: матч идёт меньше 15 минут")
                    continue
                
                # 2. Получаем статистику
                statistics = await get_match_statistics(session, fixture_id)
                
                if not statistics:
                    logger.info(f"  Пропуск: нет статистики")
                    continue
                
                current_stats = extract_stats(statistics)
                home_shots = current_stats["home"].get("shots_on_target", 0)
                away_shots = current_stats["away"].get("shots_on_target", 0)
                home_corners = current_stats["home"].get("corners", 0)
                away_corners = current_stats["away"].get("corners", 0)
                
                logger.info(f"  Статистика: удары {home_shots}:{away_shots}, угловые {home_corners}:{away_corners}")
                
                # Фильтр: только матчи где уже есть 1+ удар в створ
                if home_shots < 1 and away_shots < 1:
                    logger.info(f"  Пропуск: нет ударов в створ")
                    continue
                
                # 3. Сравниваем с предыдущими данными
                if fixture_id in match_stats:
                    prev_stats = match_stats[fixture_id]
                    prev_time = prev_stats["time"]
                    
                    # Прошло 10+ минут?
                    time_diff = datetime.now() - prev_time
                    logger.info(f"  Прошло времени с последней проверки: {time_diff}")
                    
                    if time_diff >= timedelta(minutes=10):
                        # Считаем разницу
                        home_shots_diff = home_shots - prev_stats["home"].get("shots_on_target", 0)
                        away_shots_diff = away_shots - prev_stats["away"].get("shots_on_target", 0)
                        home_corners_diff = home_corners - prev_stats["home"].get("corners", 0)
                        away_corners_diff = away_corners - prev_stats["away"].get("corners", 0)
                        
                        logger.info(f"  Разница за 10 мин: удары +{home_shots_diff}:+{away_shots_diff}, угловые +{home_corners_diff}:+{away_corners_diff}")
                        
                        # Проверяем пороги
                        if (home_shots_diff >= THRESHOLDS["shots_on_target"] or 
                            away_shots_diff >= THRESHOLDS["shots_on_target"] or
                            home_corners_diff >= THRESHOLDS["corners"] or
                            away_corners_diff >= THRESHOLDS["corners"]):
                            
                            # Формируем сообщение
                            msg = f"⚽ <b>СИГНАЛ</b>\n\n"
                            msg += f"🏆 {country} - {league}\n"
                            msg += f"{home_team} vs {away_team}\n"
                            msg += f"⏱ {elapsed} мин\n"
                            msg += f"📊 Счёт: {home_goals}:{away_goals}\n\n"
                            msg += f"📈 <b>За последние 10 мин:</b>\n"
                            msg += f"• Удары в створ: +{home_shots_diff} (дома), +{away_shots_diff} (гости)\n"
                            msg += f"• Угловые: +{home_corners_diff} (дома), +{away_corners_diff} (гости)\n\n"
                            msg += f"🔥 <b>Активность растёт!</b>"
                            
                            await bot.send_message(ADMIN_ID, msg, parse_mode="HTML")
                            logger.info(f"✅ СИГНАЛ ОТПРАВЛЕН: {home_team} vs {away_team}")
                        else:
                            logger.info(f"  Пороги не достигнуты")
                else:
                    logger.info(f"  Первый раз вижу этот матч, сохраняю статистику")
                
                # Сохраняем текущую статистику
                match_stats[fixture_id] = {
                    "time": datetime.now(),
                    "home": current_stats["home"],
                    "away": current_stats["away"],
                }
                
            except Exception as e:
                logger.error(f"Ошибка обработки матча {fixture_id}: {e}")
                continue
        
        logger.info("Проверка завершена. Следующая через 15 мин.")
        logger.info("=" * 50)

@dp.message(CommandStart())
async def cmd_start(message: Message):
    if message.from_user.id == ADMIN_ID:
        await message.answer("🤖 Бот мониторинга запущен!\nСигналы будут приходить сюда.")
        logger.info(f"Пользователь {message.from_user.id} запустил бота")
    else:
        await message.answer("❌ Доступ запрещён.")

async def monitor_loop():
    """Цикл мониторинга каждые 15 минут"""
    logger.info("🚀 МОНИТОРИНГ ЗАПУЩЕН")
    
    while True:
        try:
            await check_matches()
        except Exception as e:
            logger.error(f"Критическая ошибка в мониторинге: {e}")
        
        logger.info(f"Жду 15 минут до следующей проверки...")
        await asyncio.sleep(900)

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
    logger.info("=" * 50)
    logger.info("ЗАПУСК БОТА")
    logger.info(f"API_KEY: {API_KEY[:10]}...{API_KEY[-5:] if len(API_KEY) > 15 else '***'}")
    logger.info(f"ADMIN_ID: {ADMIN_ID}")
    logger.info("=" * 50)
    
    await start_http()
    await bot.delete_webhook(drop_pending_updates=True)
    
    # Запускаем мониторинг в фоне
    monitor_task = asyncio.create_task(monitor_loop())
    logger.info(f"Мониторинг запущен как задача: {monitor_task}")
    
    # Запускаем polling для команд
    logger.info("Запускаю polling...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

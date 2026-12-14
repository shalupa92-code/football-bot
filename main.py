import asyncio
import os
import json
from datetime import datetime, timedelta
from aiohttp import web, ClientSession
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message

BOT_TOKEN = os.environ["BOT_TOKEN"]
API_KEY = os.environ["API_FOOTBALL_KEY"]
PORT = int(os.environ.get("PORT", 8080))
ADMIN_ID = int(os.environ["ADMIN_ID"])  # твой Telegram ID

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Хранилище статистики матчей
match_stats = {}

# Пороги для сигналов
THRESHOLDS = {
    "shots_on_target": 3,  # удары в створ за 10 мин
    "corners": 2,          # угловые за 10 мин
}

async def get_live_matches(session):
    """Получить список live-матчей"""
    url = "https://v3.football.api-sports.io/fixtures?live=all"
    headers = {"x-apisports-key": API_KEY}
    async with session.get(url, headers=headers) as resp:
        data = await resp.json()
        return data.get("response", [])

async def get_match_statistics(session, fixture_id):
    """Получить статистику матча"""
    url = f"https://v3.football.api-sports.io/fixtures/statistics?fixture={fixture_id}"
    headers = {"x-apisports-key": API_KEY}
    async with session.get(url, headers=headers) as resp:
        data = await resp.json()
        return data.get("response", [])

async def get_odds(session, fixture_id):
    """Получить коэффициенты (если доступно)"""
    url = f"https://v3.football.api-sports.io/odds?fixture={fixture_id}"
    headers = {"x-apisports-key": API_KEY}
    async with session.get(url, headers=headers) as resp:
        data = await resp.json()
        return data.get("response", [])

def extract_stats(statistics):
    """Извлечь нужную статистику"""
    stats = {"home": {}, "away": {}}
    for team_stat in statistics:
        team = "home" if team_stat.get("team", {}).get("name") else "away"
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
    async with ClientSession() as session:
        # 1. Получаем live-матчи
        matches = await get_live_matches(session)
        print(f"Найдено live-матчей: {len(matches)}")
        
        for match in matches:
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
            
            # Фильтр: только матчи где прошло >15 минут
            if elapsed < 15:
                continue
            
            # 2. Получаем статистику
            statistics = await get_match_statistics(session, fixture_id)
            if not statistics:
                continue
            
            current_stats = extract_stats(statistics)
            home_shots = current_stats["home"].get("shots_on_target", 0)
            away_shots = current_stats["away"].get("shots_on_target", 0)
            
            # Фильтр: только матчи где уже есть 1-2 удара в створ
            if home_shots < 1 and away_shots < 1:
                continue
            
            # 3. Сравниваем с предыдущими данными
            if fixture_id in match_stats:
                prev_stats = match_stats[fixture_id]
                prev_time = prev_stats["time"]
                
                # Прошло 10+ минут?
                if datetime.now() - prev_time >= timedelta(minutes=10):
                    # Считаем разницу
                    home_shots_diff = home_shots - prev_stats["home"]["shots_on_target"]
                    away_shots_diff = away_shots - prev_stats["away"]["shots_on_target"]
                    home_corners_diff = current_stats["home"].get("corners", 0) - prev_stats["home"].get("corners", 0)
                    away_corners_diff = current_stats["away"].get("corners", 0) - prev_stats["away"].get("corners", 0)
                    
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
                        msg += f"• Угловые: +{home_corners_diff} (дома), +{away_corners_diff} (гости)\n"
                        msg += f"• Опасные атаки: +{current_stats['home'].get('dangerous_attacks', 0) - prev_stats['home'].get('dangerous_attacks', 0)} (дома)\n\n"
                        msg += f"🔥 <b>Активность растёт!</b>"
                        
                        await bot.send_message(ADMIN_ID, msg, parse_mode="HTML")
                        print(f"Сигнал отправлен: {home_team} vs {away_team}")
            
            # Сохраняем текущую статистику
            match_stats[fixture_id] = {
                "time": datetime.now(),
                "home": current_stats["home"],
                "away": current_stats["away"],
            }

@dp.message(CommandStart())
async def cmd_start(message: Message):
    if message.from_user.id == ADMIN_ID:
        await message.answer("🤖 Бот мониторинга запущен!\nСигналы будут приходить сюда.")
    else:
        await message.answer("❌ Доступ запрещён.")

async def monitor_loop():
    """Цикл мониторинга каждые 15 минут"""
    while True:
        try:
            print("Начинаю проверку матчей...")
            await check_matches()
            print("Проверка завершена. Следующая через 15 мин.")
        except Exception as e:
            print(f"Ошибка: {e}")
        await asyncio.sleep(900)  # 15 минут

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
    print("Запускаю мониторинг матчей...")
    await bot.delete_webhook(drop_pending_updates=True)
    
    # Запускаем мониторинг в фоне
    asyncio.create_task(monitor_loop())
    
    # Запускаем polling для команд
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

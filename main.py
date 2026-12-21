import os
import asyncio
import logging
from datetime import datetime, timezone, timedelta

import aiohttp
from aiohttp import web

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandStart
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

# ============ НАСТРОЙКИ ============
BOT_TOKEN        = os.getenv("BOT_TOKEN")
API_FOOTBALL_KEY = os.getenv("API_FOOTBALL_KEY")
ADMIN_ID         = int(os.getenv("ADMIN_ID", 0))

API_URL = "https://v3.football.api-sports.io"

# Интервал мониторинга (сек). 900 = 15 мин
CHECK_INTERVAL = 900
# Минута, с которой ищем сигнал
MIN_MINUTE = 70
# Диапазоны суммарной статистики (min, max)
SOT_RANGE     = (5, 10)   # удары в створ
CORNERS_RANGE = (5, 10)   # угловые

# Rate limit: 10 запросов/минуту => пауза 6.5 сек
REQUEST_PAUSE = 6.5
DAILY_LIMIT   = 95        # буфер от 100
# Максимум запросов статистики за 1 цикл (экономия дневного лимита)
MAX_STATS_PER_CYCLE = 1

# Окно работы: 14:00 - 02:00 по времени пользователя (UTC+6)
# В UTC это: 08:00 - 20:00
WORK_HOUR_START_UTC = 8
WORK_HOUR_END_UTC   = 20

# Фильтр по лигам (ID из API-Football). Все топ-лиги + дивизионы, без Азии.
ALLOWED_LEAGUES = {
    # 🏴󠁧󠁢󠁥󠁮󠁧󠁿 Англия
    39:  "🏴󠁧󠁢󠁥󠁮󠁧󠁿 Премьер-лига",
    40:  "🏴󠁧󠁢󠁥󠁮󠁧󠁿 Чемпионшип",
    41:  "🏴󠁧󠁢󠁥󠁮󠁧󠁿 Лига 1",
    42:  "🏴󠁧󠁢󠁥󠁮󠁧󠁿 Лига 2",
    # 🇪🇸 Испания
    140: "🇪🇸 Ла Лига",
    143: "🇪🇸 Сегунда",
    # 🇮🇹 Италия
    135: "🇮🇹 Серия А",
    136: "🇮🇹 Серия Б",
    # 🇩🇪 Германия
    78:  "🇩🇪 Бундеслига",
    79:  "🇩🇪 2. Бундеслига",
    # 🇫🇷 Франция
    61:  "🇫🇷 Лига 1",
    62:  "🇫🇷 Лига 2",
    # 🇷🇺 Россия
    235: "🇷🇺 РПЛ",
    236: "🇷🇺 ФНЛ",
    # 🇵🇹 Португалия
    94:  "🇵🇹 Примейра",
    95:  "🇵🇹 Лига Португал 2",
    # 🇳🇱 Нидерланды
    88:  "🇳🇱 Эредивизи",
    89:  "🇳🇱 Эрсте Дивизи",
    # 🇹🇷 Турция
    203: "🇹🇷 Суперлиг",
    204: "🇹🇷 1. Лиг",
    # 🇧🇪 Бельгия
    144: "🇧🇪 Про-лига",
    # 🏴󠁧󠁢󠁳󠁣󠁴󠁿 Шотландия
    179: "🏴󠁧󠁢󠁳󠁣󠁴󠁿 Премьершип",
    # 🇦🇹 Австрия
    218: "🇦🇹 Бундеслига",
    # 🇨🇭 Швейцария
    207: "🇨🇭 Суперлига",
    # 🇬🇷 Греция
    197: "🇬🇷 Суперлига",
    # 🇩🇰 Дания
    119: "🇩🇰 Суперлига",
    # 🇳🇴 Норвегия
    103: "🇳🇴 Элитсериен",
    # 🇸🇪 Швеция
    113: "🇸🇪 Аллсвенскан",
    # 🇺🇦 Украина
    333: "🇺🇦 Премьер-лига",
    # 🇵🇱 Польша
    106: "🇵🇱 Экстракласса",
    # 🇨🇿 Чехия
    345: "🇨🇿 Первая лига",
    # 🇷🇴 Румыния
    283: "🇷🇴 Лига 1",
    # 🇭🇷 Хорватия
    210: "🇭🇷 1. ХНЛ",
    # 🇷🇸 Сербия
    286: "🇷🇸 Суперлига",
    # 🏆 Еврокубки
    2:   "🏆 Лига Чемпионов",
    3:   "🏆 Лига Европы",
    848: "🏆 Конференция-лига",
}

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s")
log = logging.getLogger(__name__)

# ============ ХРАНИЛИЩЕ ============
subscribers   = set()
last_snapshot = {}          # fixture_id -> {"sot":int,"corners":int,"dangerous":int}
sent_signals  = {}          # fixture_id -> datetime (чтобы не спамить одним матчем)
daily_counter = {"count": 0, "date": None}
suspended     = {"flag": False, "until": None}
api_lock      = asyncio.Lock()
last_req_time = {"t": 0.0}

# ============ ПРОВЕРКА ВРЕМЕНИ РАБОТЫ ============
def is_work_time():
    """Проверяет, сейчас ли рабочее время (08:00-20:00 UTC = 14:00-02:00 UTC+6)"""
    now_utc = datetime.now(timezone.utc)
    hour = now_utc.hour
    return WORK_HOUR_START_UTC <= hour < WORK_HOUR_END_UTC

# ============ RATE LIMITER ============
async def api_get(path, params):
    # защита: если суспенд — не долбим API
    if suspended["flag"]:
        if suspended["until"] and datetime.now(timezone.utc) >= suspended["until"]:
            suspended["flag"] = False
            suspended["until"] = None
            log.info("Суспенд истёк, пробуем снова")
        else:
            return None
    # сброс дневного счётчика по UTC
    today = datetime.now(timezone.utc).date()
    if daily_counter["date"] != today:
        daily_counter["date"] = today
        daily_counter["count"] = 0
    if daily_counter["count"] >= DAILY_LIMIT:
        log.warning("Дневной лимит исчерпан (%s), стоп до 00:00 UTC", daily_counter["count"])
        return None
    # пауза между запросами
    async with api_lock:
        now = datetime.now().timestamp()
        wait = REQUEST_PAUSE - (now - last_req_time["t"])
        if wait > 0:
            await asyncio.sleep(wait)
        last_req_time["t"] = datetime.now().timestamp()
        daily_counter["count"] += 1
        headers = {"x-apisports-key": API_FOOTBALL_KEY}
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(f"{API_URL}{path}", params=params,
                                 headers=headers, timeout=aiohttp.ClientTimeout(total=20)) as r:
                    data = await r.json()
        except Exception as e:
            log.error("Ошибка запроса %s: %s", path, e)
            return None
    # проверка на суспенд / лимит в ответе
    errs = data.get("errors", {})
    if isinstance(errs, dict):
        msg = str(errs.get("access", "")) + str(errs)
        if "suspended" in msg.lower():
            suspended["flag"] = True
            nxt = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            suspended["until"] = nxt
            log.error("API аккаунт SUSPENDED! Пауза до %s UTC", nxt)
            return None
        if "rate" in msg.lower() or "too many" in msg.lower():
            log.warning("Rate limit, пауза 60 сек")
            await asyncio.sleep(60)
            return None
    return data

# ============ ПОЛУЧЕНИЕ LIVE-МАТЧЕЙ ============
async def get_live():
    data = await api_get("/fixtures", {"live": "all"})
    if not data or not data.get("response"):
        return []
    return data["response"]

async def get_stats(fixture_id):
    data = await api_get("/fixtures/statistics", {"fixture": fixture_id})
    if not data or not data.get("response"):
        return None
    out = {}
    for team in data["response"]:
        tid = team["team"]["id"]
        d = {}
        for st in team.get("statistics", []):
            d[st["type"]] = st.get("value")
        out[tid] = d
    return out

def parse_totals(stats):
    # stats: {team_id: {type: value}} -> суммарно по матчу
    sot = corners = dangerous = 0
    for d in stats.values():
        sot       += int(d.get("Shots on Goal") or 0)
        corners   += int(d.get("Corner") or 0)
        dangerous += int(d.get("Dangerous Attacks") or 0)
    return sot, corners, dangerous

# ============ АНАЛИЗ ЦИКЛА ============
async def analyze_cycle(bot):
    # проверка рабочего времени
    if not is_work_time():
        log.info("Вне рабочего времени (14:00-02:00 UTC+6), пропускаю цикл")
        return
    
    log.info("Начинаю проверку матчей...")
    live = await get_live()
    if not live:
        log.info("Live-матчей нет или ошибка API. Жду %s сек.", CHECK_INTERVAL)
        return
    # ступень 1: бесплатный фильтр по счёту/минуте/лиге
    candidates = []
    for fx in live:
        status = fx.get("status", {})
        if status.get("elapsed") is None:
            continue
        elapsed = status["elapsed"]
        score = fx.get("score", {})
        hg = score.get("goals", {}).get("home")
        ag = score.get("goals", {}).get("away")
        lid = fx.get("league", {}).get("id")
        if elapsed < MIN_MINUTE:
            continue
        if hg != 0 or ag != 0:
            continue
        if ALLOWED_LEAGUES and lid not in ALLOWED_LEAGUES:
            continue
        if fx["fixture"]["id"] in sent_signals:
            continue
        candidates.append(fx)
    log.info("Кандидатов после первичного фильтра: %s", len(candidates))
    # ограничиваем число запросов статистики (берём самый "старший" по минуте)
    candidates.sort(key=lambda f: f["status"]["elapsed"], reverse=True)
    candidates = candidates[:MAX_STATS_PER_CYCLE]

    for fx in candidates:
        fid = fx["fixture"]["id"]
        stats = await get_stats(fid)
        if not stats:
            continue
        sot, corners, dangerous = parse_totals(stats)
        # ступень 2: диапазоны
        if not (SOT_RANGE[0] <= sot <= SOT_RANGE[1]):
            continue
        if not (CORNERS_RANGE[0] <= corners <= CORNERS_RANGE[1]):
            continue
        # активность за последние 10 мин = сравнение с прошлым снапшотом
        prev = last_snapshot.get(fid)
        if prev is None:
            # первый раз видим матч — запоминаем, сигнал пока не шлём
            last_snapshot[fid] = {"sot": sot, "corners": corners, "dangerous": dangerous}
            continue
        d_sot       = sot       - prev["sot"]
        d_corners   = corners   - prev["corners"]
        d_dangerous = dangerous - prev["dangerous"]
        last_snapshot[fid] = {"sot": sot, "corners": corners, "dangerous": dangerous}
        if (d_sot + d_corners + d_dangerous) <= 0:
            log.info("Матч %s: нет активности за 10 мин", fid)
            continue
        await send_signal(bot, fx, sot, corners, d_sot, d_corners)
        sent_signals[fid] = datetime.now(timezone.utc)

async def send_signal(bot, fx, sot, corners, d_sot, d_corners):
    league_name = ALLOWED_LEAGUES.get(fx["league"]["id"], fx["league"].get("name", "?"))
    home = fx["teams"]["home"]["name"]
    away = fx["teams"]["away"]["name"]
    elapsed = fx["status"]["elapsed"]
    act = []
    if d_sot > 0: act.append(f"+{d_sot} уд.")
    if d_corners > 0: act.append(f"+{d_corners} угл.")
    act_str = ", ".join(act) if act else "была активность"
    text = (
        f"🔥 <b>СИГНАЛ: Гол назревает</b>\n\n"
        f"⚽ <b>{home} — {away}</b>\n"
        f"🏆 {league_name}\n"
        f"🕐 {elapsed}' | Счёт <b>0:0</b>\n"
        f"🎯 Удары в створ: <b>{sot}</b> (норма {SOT_RANGE[0]}–{SOT_RANGE[1]})\n"
        f"🚩 Угловые: <b>{corners}</b> (норма {CORNERS_RANGE[0]}–{CORNERS_RANGE[1]})\n"
        f"⚡ Активность за 10 мин: {act_str}\n\n"
        f"💡 Идея: <b>ТБ 0.5 (забьют)</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Взял", callback_data=f"take_{fx['fixture']['id']}"),
         InlineKeyboardButton(text="❌ Мимо", callback_data=f"miss_{fx['fixture']['id']}")],
        [InlineKeyboardButton(text="📊 Матч", url="https://www.api-football.com/")],
    ])
    for cid in list(subscribers):
        try:
            await bot.send_message(cid, text, reply_markup=kb, parse_mode=ParseMode.HTML)
        except Exception as e:
            log.error("Не удалось отправить %s: %s", cid, e)
    log.info("СИГНАЛ отправлен: %s vs %s", home, away)

# ============ ЦИКЛ ============
async def monitor_loop(bot):
    log.info("МОНИТОРИНГ ЗАПУЩЕН (рабочее время: 14:00-02:00 UTC+6)")
    while True:
        try:
            await analyze_cycle(bot)
        except Exception as e:
            log.error("Ошибка цикла: %s", e)
        await asyncio.sleep(CHECK_INTERVAL)

# ============ БОТ ============
dp = Dispatcher()

@dp.message(CommandStart())
async def start(m: types.Message):
    subscribers.add(m.chat.id)
    await m.answer("🤖 Бот сигналов запущен! Присылаю сигналы на гол при 0:0 и активной статистике.\nРаботаю с 14:00 до 02:00 (ваше время).\n/stop — отписаться, /status — лимиты.")

@dp.message(Command("stop"))
async def stop(m: types.Message):
    subscribers.discard(m.chat.id)
    await m.answer("Вы отписались.")

@dp.message(Command("status"))
async def status(m: types.Message):
    nxt = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    now_utc = datetime.now(timezone.utc)
    work = "✅ В рабочем времени" if is_work_time() else "❌ Вне рабочего времени"
    await m.answer(
        f"📊 Статус:\n"
        f"{work}\n"
        f"Запросов сегодня: {daily_counter['count']}/{DAILY_LIMIT}\n"
        f"Суспенд: {'ДА ⛔' if suspended['flag'] else 'нет ✅'}\n"
        f"Сброс лимита: {nxt.strftime('%H:%M')} UTC\n"
        f"Подписчиков: {len(subscribers)}\n"
        f"Мониторится матчей: {len(last_snapshot)}"
    )

@dp.callback_query(F.data.startswith(("take_", "miss_")))
async def fb(c: types.CallbackQuery):
    kind = "✅ Взял" if c.data.startswith("take_") else "❌ Мимо"
    await c.message.edit_reply_markup(reply_markup=None)
    await c.answer(f"Отмечено: {kind}")
    if ADMIN_ID:
        try:
            await c.bot.send_message(ADMIN_ID, f"Фидбек: {kind} — {c.from_user.id}")
        except Exception:
            pass

# ============ WEB-СЕРВЕР (для Render / UptimeRobot) ============
async def health(request):
    return web.Response(text="OK")

async def run_web():
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", 10000)))
    await site.start()
    log.info("HTTP сервер на порту %s запущен", os.getenv("PORT", 10000))

async def main():
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await run_web()
    log.info("=" * 40)
    log.info("ADMIN_ID: %s", ADMIN_ID)
    monitor = asyncio.create_task(monitor_loop(bot))
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

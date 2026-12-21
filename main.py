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

CHECK_INTERVAL = 900      # 15 мин
MIN_MINUTE     = 70       # с какой минуты ищем
SOT_RANGE      = (5, 10)  # удары в створ суммарно
CORNERS_RANGE  = (5, 10)  # угловые суммарно

REQUEST_PAUSE       = 6.5  # 10 req/min => 6 сек, берём с запасом
DAILY_LIMIT         = 95   # буфер от 100
MAX_STATS_PER_CYCLE = 1    # максимум 1 запрос статистики за цикл
SNAPSHOT_TTL_SEC    = 3 * 3600  # чистим память от старых матчей

# Окно работы 14:00-02:00 (UTC+6) = 08:00-20:00 UTC
WORK_HOUR_START_UTC = 8
WORK_HOUR_END_UTC   = 20

# ЛИГИ: без скрытых Unicode-символов!
ALLOWED_LEAGUES = {
    39:  "🇬🇧 Англия Премьер-лига",
    40:  "🇬🇧 Англия Чемпионшип",
    41:  "🇬🇧 Англия Лига 1",
    42:  "🇬🇧 Англия Лига 2",
    140: "🇪🇸 Испания Ла Лига",
    143: "🇪🇸 Испания Сегунда",
    135: "🇮🇹 Италия Серия А",
    136: "🇮🇹 Италия Серия Б",
    78:  "🇩🇪 Германия Бундеслига",
    79:  "🇩🇪 Германия 2. Бундеслига",
    61:  "🇫🇷 Франция Лига 1",
    62:  "🇫🇷 Франция Лига 2",
    235: "🇷🇺 Россия РПЛ",
    236: "🇷🇺 Россия ФНЛ",
    94:  "🇵🇹 Португалия Примейра",
    95:  "🇵🇹 Португалия Лига 2",
    88:  "🇳🇱 Нидерланды Эредивизи",
    89:  "🇳🇱 Нидерланды Эрсте Дивизи",
    203: "🇹🇷 Турция Суперлиг",
    204: "🇹🇷 Турция 1. Лиг",
    144: "🇧🇪 Бельгия Про-лига",
    179: "🇬🇧 Шотландия Премьершип",
    218: "🇦🇹 Австрия Бундеслига",
    207: "🇨🇭 Швейцария Суперлига",
    197: "🇬🇷 Греция Суперлига",
    119: "🇩🇰 Дания Суперлига",
    103: "🇳🇴 Норвегия Элитсериен",
    113: "🇸🇪 Швеция Аллсвенскан",
    333: "🇺🇦 Украина Премьер-лига",
    106: "🇵🇱 Польша Экстракласса",
    345: "🇨🇿 Чехия Первая лига",
    283: "🇷🇴 Румыния Лига 1",
    210: "🇭🇷 Хорватия 1. ХНЛ",
    286: "🇷🇸 Сербия Суперлига",
    2:   "🏆 Лига Чемпионов",
    3:   "🏆 Лига Европы",
    848: "🏆 Конференция-лига",
}

logging.basicConfig(level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s")
log = logging.getLogger(__name__)

# ============ ХРАНИЛИЩЕ ============
subscribers   = set()
last_snapshot = {}   # fid -> {"sot":..,"corners":..,"dangerous":..,"ts":datetime}
sent_signals  = {}   # fid -> datetime
signal_info   = {}   # fid -> данные для кнопки "Матч"
daily_counter = {"count": 0, "date": None}
suspended     = {"flag": False, "until": None}
api_lock      = asyncio.Lock()
last_req_time = {"t": 0.0}

def is_work_time():
    return WORK_HOUR_START_UTC <= datetime.now(timezone.utc).hour < WORK_HOUR_END_UTC

# ============ RATE LIMITER ============
async def api_get(path, params):
    if suspended["flag"]:
        if suspended["until"] and datetime.now(timezone.utc) >= suspended["until"]:
            suspended["flag"] = False
            suspended["until"] = None
            log.info("Суспенд истёк, пробуем снова")
        else:
            return None
    today = datetime.now(timezone.utc).date()
    if daily_counter["date"] != today:
        daily_counter["date"] = today
        daily_counter["count"] = 0
    if daily_counter["count"] >= DAILY_LIMIT:
        log.warning("Дневной лимит исчерпан (%s), стоп до 00:00 UTC", daily_counter["count"])
        return None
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

# ============ API-ДАННЫЕ ============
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
    sot = corners = dangerous = 0
    for d in stats.values():
        sot       += int(d.get("Shots on Goal") or 0)
        corners   += int(d.get("Corner") or 0)
        dangerous += int(d.get("Dangerous Attacks") or 0)
    return sot, corners, dangerous

# ============ ОЧИСТКА ПАМЯТИ ============
def cleanup_memory():
    now = datetime.now(timezone.utc)
    for fid in list(sent_signals):
        if (now - sent_signals[fid]).total_seconds() > SNAPSHOT_TTL_SEC:
            sent_signals.pop(fid, None)
            signal_info.pop(fid, None)
    for fid, snap in list(last_snapshot.items()):
        if (now - snap["ts"]).total_seconds() > SNAPSHOT_TTL_SEC:
            last_snapshot.pop(fid, None)

# ============ АНАЛИЗ ЦИКЛА ============
async def analyze_cycle(bot):
    cleanup_memory()
    if not is_work_time():
        log.info("Вне рабочего времени (14:00-02:00 UTC+6), пропускаю цикл")
        return
    log.info("Начинаю проверку матчей...")
    live = await get_live()
    if not live:
        log.info("Live-матчей нет или ошибка API. Жду %s сек.", CHECK_INTERVAL)
        return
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
    candidates.sort(key=lambda f: f["status"]["elapsed"], reverse=True)
    candidates = candidates[:MAX_STATS_PER_CYCLE]

    for fx in candidates:
        fid = fx["fixture"]["id"]
        stats = await get_stats(fid)
        if not stats:
            continue
        sot, corners, dangerous = parse_totals(stats)
        if not (SOT_RANGE[0] <= sot <= SOT_RANGE[1]):
            continue
        if not (CORNERS_RANGE[0] <= corners <= CORNERS_RANGE[1]):
            continue
        prev = last_snapshot.get(fid)
        if prev is None:
            last_snapshot[fid] = {"sot": sot, "corners": corners,
                                  "dangerous": dangerous, "ts": datetime.now(timezone.utc)}
            continue
        d_sot       = sot - prev["sot"]
        d_corners   = corners - prev["corners"]
        d_dangerous = dangerous - prev["dangerous"]
        last_snapshot[fid] = {"sot": sot, "corners": corners,
                              "dangerous": dangerous, "ts": datetime.now(timezone.utc)}
        if (d_sot + d_corners + d_dangerous) <= 0:
            log.info("Матч %s: нет активности за цикл", fid)
            continue
        await send_signal(bot, fx, sot, corners, d_sot, d_corners)
        sent_signals[fid] = datetime.now(timezone.utc)

async def send_signal(bot, fx, sot, corners, d_sot, d_corners):
    fid = fx["fixture"]["id"]
    league_name = ALLOWED_LEAGUES.get(fx["league"]["id"], fx["league"].get("name", "?"))
    home = fx["teams"]["home"]["name"]
    away = fx["teams"]["away"]["name"]
    elapsed = fx["status"]["elapsed"]
    act = []
    if d_sot > 0: act.append(f"+{d_sot} уд.")
    if d_corners > 0: act.append(f"+{d_corners} угл.")
    act_str = ", ".join(act) if act else "была активность"
    signal_info[fid] = {
        "home": home, "away": away, "league": league_name,
        "elapsed": elapsed, "sot": sot, "corners": corners,
        "d_sot": d_sot, "d_corners": d_corners,
    }
    text = (
        f"🔥 <b>СИГНАЛ: Гол назревает</b>\n\n"
        f"⚽ <b>{home} — {away}</b>\n"
        f"🏆 {league_name}\n"
        f"🕐 {elapsed}' | Счёт <b>0:0</b>\n"
        f"🎯 Удары в створ: <b>{sot}</b> (норма {SOT_RANGE[0]}–{SOT_RANGE[1]})\n"
        f"🚩 Угловые: <b>{corners}</b> (норма {CORNERS_RANGE[0]}–{CORNERS_RANGE[1]})\n"
        f"⚡ Активность за цикл: {act_str}\n\n"
        f"💡 Идея: <b>ТБ 0.5 (забьют)</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Взял", callback_data=f"take_{fid}"),
         InlineKeyboardButton(text="❌ Мимо", callback_data=f"miss_{fid}")],
        [InlineKeyboardButton(text="📊 Матч", callback_data=f"view_{fid}")],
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
    work = "✅ В рабочем времени" if is_work_time() else "❌ Вне рабочего времени"
    await m.answer(
        f"📊 Статус:\n"
        f"{work}\n"
        f"Запросов сегодня: {daily_counter['count']}/{DAILY_LIMIT}\n"
        f"(после рестарта счётчик обнуляется)\n"
        f"Суспенд: {'ДА ⛔' if suspended['flag'] else 'нет ✅'}\n"
        f"Сброс лимита: {nxt.strftime('%H:%M')} UTC\n"
        f"Подписчиков: {len(subscribers)}\n"
        f"Мониторится матчей: {len(last_snapshot)}"
    )

@dp.callback_query(F.data.startswith(("take_", "miss_")))
async def fb(c: types.CallbackQuery):
    kind = "✅ Взял" if c.data.startswith("take_") else "❌ Мимо"
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await c.answer(f"Отмечено: {kind}")
    if ADMIN_ID:
        try:
            await c.bot.send_message(ADMIN_ID, f"Фидбек: {kind} — {c.from_user.id}")
        except Exception:
            pass

@dp.callback_query(F.data.startswith("view_"))
async def view_match(c: types.CallbackQuery):
    fid = int(c.data.split("_")[1])
    info = signal_info.get(fid)
    if not info:
        await c.answer("Данные матча уже устарели", show_alert=True)
        return
    text = (
        f"📊 <b>{info['home']} — {info['away']}</b>\n"
        f"🏆 {info['league']}\n"
        f"🕐 {info['elapsed']}' | счёт был 0:0\n"
        f"🎯 Удары в створ: {info['sot']}\n"
        f"🚩 Угловые: {info['corners']}\n"
        f"⚡ Прирост за цикл: +{info['d_sot']} уд., +{info['d_corners']} угл.\n\n"
        f"ℹ️ Данные из последнего снапшота бота (без запроса к API)."
    )
    try:
        await c.message.reply(text, parse_mode=ParseMode.HTML)
    except Exception as e:
        log.error("view_match: %s", e)
    await c.answer()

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
    asyncio.create_task(monitor_loop(bot))
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

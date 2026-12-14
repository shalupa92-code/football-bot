import os
import logging
from flask import Flask, request
import telebot

# --- Логирование ---
logging.basicConfig(level=logging.INFO)

# --- Инициализация ---
BOT_TOKEN = os.environ["BOT_TOKEN"]
bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

# --- Webhook URL ---
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "https://football-bot-1-21oq.onrender.com")
WEBHOOK_PATH = f"/webhook/{BOT_TOKEN}"

# --- Flask маршруты ---
@app.route("/")
def index():
    return "Bot is running ✅"

@app.route("/health")
def health():
    return "OK", 200

@app.route(WEBHOOK_PATH, methods=["POST"])
def webhook():
    if request.headers.get("content-type") == "application/json":
        json_string = request.get_data().decode("utf-8")
        update = telebot.types.Update.de_json(json_string)
        bot.process_new_updates([update])
        return "", 200
    else:
        return "Invalid content type", 400

# --- Команды бота ---
def get_signals():
    return [
        ("Арсенал - Челси", 78, "1:1", "ТМ 2.5", "1.85"),
        ("Реал - Барселона", 63, "2:0", "ИТБ1 1.5", "2.10"),
        ("Бавария - Дортмунд", 85, "1:2", "ТБ 3.5", "1.95"),
    ]

@bot.message_handler(commands=["start"])
def start(m):
    print("START command received!")
    bot.reply_to(m, "⚽ Бот лайв-сигналов запущен")

@bot.message_handler(commands=["signals"])
def signals(m):
    print("SIGNALS command received!")
    text = "🔥 Сигналы:\n\n"
    for match, min_, score, sig, coef in get_signals():
        text += f"⚽ {match} - {min_}' - {score}\n📈 {sig} (кэф {coef})\n\n"
    bot.reply_to(m, text)

@bot.message_handler(func=lambda message: True)
def echo_all(message):
    bot.reply_to(message, "Я тебя слышу! Напиши /start или /signals")

# --- ВАЖНО: установка webhook на уровне модуля ---
def setup_webhook():
    print("🔧 Начинаю установку webhook...")
    try:
        bot.remove_webhook()
        webhook_url = WEBHOOK_URL + WEBHOOK_PATH
        print(f"📡 URL для webhook: {webhook_url}")
        bot.set_webhook(url=webhook_url)
        print(f"✅ Webhook установлен: {webhook_url}")
    except Exception as e:
        print(f"❌ Ошибка установки webhook: {e}")


setup_webhook()   # <-- вызов здесь, НЕ внутри if __name__

# --- Точка входа (нужна только для локального запуска) ---
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

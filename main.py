import os
import time
import threading
from flask import Flask
import telebot

BOT_TOKEN = os.environ["BOT_TOKEN"]

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

# --- мини-сервер для Render ---
@app.route("/")
def index():
    return "Bot is running ✅"

def run_server():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

# --- команды бота ---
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
    bot.reply_to(message, f"Я тебя слышу! Напиши /start или /signals")

# --- запуск ---
if __name__ == "__main__":
    print("Stopping old webhook...")
    bot.remove_webhook()
    
    print("Waiting 5 seconds for Telegram to release session...")
    time.sleep(5)  # Ждём, пока Telegram освободит предыдущую сессию
    
    print("Starting Flask server in background...")
    threading.Thread(target=run_server, daemon=True).start()
    
    print("Bot starting with polling...")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)

import os
import json
from flask import Flask, request
import telebot

BOT_TOKEN = os.environ["BOT_TOKEN"]
BASE_URL = os.environ["RENDER_EXTERNAL_URL"]
WEBHOOK_URL = BASE_URL + "/webhook/" + BOT_TOKEN

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

def get_signals():
    return [
        ("Арсенал - Челси", 78, "1:1", "ТМ 2.5", "1.85"),
        ("Реал - Барселона", 63, "2:0", "ИТБ1 1.5", "2.10"),
        ("Бавария - Дортмунд", 85, "1:2", "ТБ 3.5", "1.95")
    ]

@bot.message_handler(commands=["start"])
def start(m):
    bot.reply_to(m, "⚽ Бот лайв-сигналов запущен")

@bot.message_handler(commands=["signals"])
def signals(m):
    text = "🔥 Сигналы:\n\n"
    for match, min_, score, sig, coef in get_signals():
        text += f"⚽ {match} - {min_}' - {score}\n📈 {sig} (кэф {coef})\n\n"
    bot.reply_to(m, text)

@app.route("/webhook/<token>", methods=["POST"])
def webhook(token):
    if token == BOT_TOKEN:
        json_str = json.dumps(request.json)
        update = telebot.types.Update.de_json(json_str)
        bot.process_new_updates([update])
        return "ok", 200
    return "forbidden", 403

@app.route("/")
def index():
    return "Bot is running"

try:
    bot.remove_webhook()
    bot.set_webhook(url=WEBHOOK_URL)
except Exception as e:
    print("Webhook setup error:", e)


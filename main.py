import os
from flask import Flask, request
import telebot

BOT_TOKEN = os.environ["BOT_TOKEN"]
BASE_URL = os.environ["RENDER_EXTERNAL_URL"]
WEBHOOK_URL = BASE_URL + "/webhook/" + BOT_TOKEN

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

def get_signals():
    return [
        ("Арсенал — Челси", 78, "1:1", "ТМ 2.5", 1.85),
        ("Реал — Барселона", 63, "2:0", "ИТБ1 (2.5)", 2.10),
        ("Бавария — Дортмунд", 85, "1:2", "ТБ 3.5", 1.70),
    ]

@bot.message_handler(commands=["start"])
def start(m):
    bot.reply_to(m, "⚽ Бот лайв-сигналов запущен!\n/signals — сигналы")

@bot.message_handler(commands=["signals"])
def signals(m):
    text = "🔥 Сигналы:\n\n"
    for match, min_, score, sig, coef in get_signals():
        text += f"⚽ {match} — {min']}' — {score}\n📈 {sig} (кэф {coef})\n\n"
    bot.reply_to(m, text)

@app.route("/webhook/<token>", methods=["POST"])
def webhook(token):
    if token != BOT_TOKEN:
        return "forbidden", 403
    bot.process_new_updates(
        [telebot.types.Update.de_json(request.get_json(force=True))]
    )
    return "ok"

@app.route("/")
def home():
    return "alive", 200

bot.remove_webhook()
bot.set_webhook(url=WEBHOOK_URL)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))

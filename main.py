import os
import telebot

BOT_TOKEN = os.environ["BOT_TOKEN"]

bot = telebot.TeleBot(BOT_TOKEN)

def get_signals():
    return [
        ("Арсенал - Челси", 78, "1:1", "ТМ 2.5", "1.85"),
        ("Реал - Барселона", 63, "2:0", "ИТБ1 1.5", "2.10"),
        ("Бавария - Дортмунд", 85, "1:2", "ТБ 3.5", "1.95")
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
    print(f"Message received: {message.text}")
    bot.reply_to(message, f"Вы написали: {message.text}")

if __name__ == "__main__":
    print("Bot starting with polling...")
    bot.remove_webhook()
    bot.infinity_polling(timeout=60, long_polling_timeout=60)




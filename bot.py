import os
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
from pymongo import MongoClient
from datetime import datetime, timedelta
from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask
from threading import Thread

# --- RENDER KEEP-ALIVE SERVER ---
app = Flask('')
@app.route('/')
def home(): 
    return "Bot is running and healthy!"

def run_web():
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)

def keep_alive():
    Thread(target=run_web).start()

# --- CONFIGURATION (Environment Variables) ---
BOT_TOKEN = os.getenv('BOT_TOKEN')
MONGO_URI = os.getenv('MONGO_URI')
ADMIN_ID = int(os.getenv('ADMIN_ID', 0)) 
UPI_ID = os.getenv('UPI_ID')
CONTACT_USERNAME = os.getenv('CONTACT_USERNAME')

# Set your course price here
COURSE_PRICE = "99" 

bot = telebot.TeleBot(BOT_TOKEN)
client = MongoClient(MONGO_URI)
db = client['f9_academy_db']
channels_col = db['channels']
users_col = db['users']

# --- BOT LOGIC ---

@bot.message_handler(commands=['start'])
def start_handler(message):
    user_id = message.from_user.id
    
    # Check if the user is the Admin
    if user_id == ADMIN_ID:
        bot.send_message(message.chat.id, "✅ *Admin Panel Active!*\n\nUse /add to link your private channel where files will be uploaded.", parse_mode="Markdown")
        return

    # Normal User Flow
    qr_url = f"https://api.qrserver.com/v1/create-qr-code/?size=300x300&data=upi://pay?pa={UPI_ID}%26am={COURSE_PRICE}%26cu=INR"
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("✅ I Have Paid", callback_data="user_paid"))
    markup.add(InlineKeyboardButton("📞 Contact Admin", url=f"https://t.me/{CONTACT_USERNAME}"))
    
    caption_text = (
        f"Welcome to F9 Academy! 🎓\n\n"
        f"*To get access to our premium educational files FOR 365 DAYS, please complete the payment.\n\n*"
        f"💰 *Price:* ₹{COURSE_PRICE}\n"
        f"🏦 *UPI ID:* `{UPI_ID}`\n\n"
        f"Scan the QR code above or copy the UPI ID to make the payment. Once successful, click the *'I Have Paid'* button."
    )
    
    bot.send_photo(
        message.chat.id, 
        photo=qr_url, 
        caption=caption_text, 
        reply_markup=markup, 
        parse_mode="Markdown"
    )

# --- USER PAYMENT ACTION & TXN ID ---
@bot.callback_query_handler(func=lambda call: call.data == "user_paid")
def ask_transaction_id(call):
    ch_data = channels_col.find_one({"admin_id": ADMIN_ID})
    if not ch_data:
        bot.send_message(call.message.chat.id, "⚠️ System is not fully setup yet. Please contact admin.")
        return

    msg = bot.send_message(call.message.chat.id, "📝 Please enter your 12-digit *Transaction ID* (or UTR number) for verification:", parse_mode="Markdown")
    bot.register_next_step_handler(msg, process_transaction_id, call.from_user, ch_data['channel_id'])

def process_transaction_id(message, user, ch_id):
    txn_id = message.text
    access_minutes = 525600 # Access for 1 Year (365 Days = 525600 minutes)
    
    markup = InlineKeyboardMarkup()
    markup.add(InlineKeyboardButton("✅ Approve", callback_data=f"app_{user.id}_{ch_id}_{access_minutes}"))
    markup.add(InlineKeyboardButton("❌ Reject", callback_data=f"rej_{user.id}"))
    
    bot.send_message(ADMIN_ID, f"🔔 *Payment Verification Required!*\n\nUser: {user.first_name} (@{user.username})\n💰 Amount: ₹{COURSE_PRICE}\n📝 *Transaction ID:* `{txn_id}`\n\nPlease verify this transaction in your UPI app.", 
                     reply_markup=markup, parse_mode="Markdown")
    
    bot.send_message(message.chat.id, "✅ Your Transaction ID has been submitted to the Admin. Please wait for approval.")

# --- ADMIN COMMANDS ---
@bot.message_handler(commands=['add'], func=lambda m: m.from_user.id == ADMIN_ID)
def add_channel_start(message):
    msg = bot.send_message(ADMIN_ID, "Please ensure the bot is an **Admin** in your private channel (with 'Invite Users' permission), then FORWARD any message from that channel here.", parse_mode="Markdown")
    bot.register_next_step_handler(msg, finalize_channel)

def finalize_channel(message):
    if message.forward_from_chat:
        ch_id = message.forward_from_chat.id
        ch_name = message.forward_from_chat.title
        
        channels_col.update_one({"admin_id": ADMIN_ID}, {"$set": {"channel_id": ch_id, "name": ch_name}}, upsert=True)
        bot.send_message(ADMIN_ID, f"✅ Setup Successful!\n\nChannel *{ch_name}* is now linked. Approved users will be added here automatically.", parse_mode="Markdown")
    else:
        bot.send_message(ADMIN_ID, "❌ Error: Message was not forwarded. Use /add to try again.")

# --- ADMIN APPROVAL/REJECTION ---
@bot.callback_query_handler(func=lambda call: call.data.startswith('app_'))
def approve_now(call):
    parts = call.data.split('_')
    u_id = int(parts[1])
    ch_id = int(parts[2])
    mins = int(parts[3])
    
    try:
        expiry_datetime = datetime.now() + timedelta(minutes=mins)
        expiry_ts = int(expiry_datetime.timestamp())

        # Create single-use invite link
        link = bot.create_chat_invite_link(ch_id, member_limit=1, expire_date=expiry_ts)
        
        users_col.update_one({"user_id": u_id, "channel_id": ch_id}, {"$set": {"expiry": expiry_datetime.timestamp()}}, upsert=True)
        
        bot.send_message(u_id, f"🥳 *Payment Approved!*\n\nHere is your private join link:\n{link.invite_link}\n\n⚠️ Note: This link is single-use and your access will be valid for *1 Year*.", parse_mode="Markdown")
        bot.edit_message_text(f"✅ Approved user {u_id}.", call.message.chat.id, call.message.message_id)
        
    except Exception as e:
        bot.send_message(ADMIN_ID, f"❌ Error: {e}\n(Make sure the bot has 'Invite Users' permission in the channel!)")

@bot.callback_query_handler(func=lambda call: call.data.startswith('rej_'))
def reject_payment(call):
    u_id = int(call.data.split('_')[1])
    bot.send_message(u_id, "❌ Your payment was not found or has been rejected by the admin. Please contact support.")
    bot.edit_message_text(f"❌ Rejected user {u_id}.", call.message.chat.id, call.message.message_id)

# --- AUTOMATED KICK (Background Task) ---
def kick_expired_users():
    now = datetime.now().timestamp()
    expired_users = users_col.find({"expiry": {"$lte": now}})
    
    for user in expired_users:
        try:
            bot.ban_chat_member(user['channel_id'], user['user_id'])
            bot.unban_chat_member(user['channel_id'], user['user_id']) 
            bot.send_message(user['user_id'], "⚠️ Your subscription has expired. Send /start to renew and get access again.")
            users_col.delete_one({"_id": user['_id']})
        except Exception:
            pass

# --- STARTUP ---
if __name__ == '__main__':
    keep_alive()
    scheduler = BackgroundScheduler()
    scheduler.add_job(kick_expired_users, 'interval', minutes=10)
    scheduler.start()
    bot.remove_webhook()
    bot.infinity_polling(timeout=20, long_polling_timeout=10)

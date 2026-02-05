import os
import asyncio
import threading
import logging
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputFile
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
from dotenv import load_dotenv
from queue import Queue
from werkzeug.utils import secure_filename
import io

# Disable logs
logging.getLogger("httpx").setLevel(logging.CRITICAL)

load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-secret-key')
app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL', 'sqlite:///bot.db').replace('postgres://', 'postgresql://')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'static/uploads'
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024  # 10MB

db = SQLAlchemy(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

BOT_TOKEN = os.getenv('BOT_TOKEN')
ADMIN_ID = int(os.getenv('ADMIN_ID', 7555901401))
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD', 'admin123')

# Global bot instance
bot_app = None
message_queue = Queue()
upload_queue = Queue()

# Models
class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    telegram_id = db.Column(db.Integer, unique=True, nullable=False)
    username = db.Column(db.String(100))
    balance = db.Column(db.Float, default=0.0)
    withdrawal_number = db.Column(db.String(20), default='')
    phone = db.Column(db.String(20))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Transaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.telegram_id'))
    type = db.Column(db.String(20))  # 'sell', 'buy', 'withdrawal'
    quantity = db.Column(db.Integer)
    amount = db.Column(db.Float)
    details = db.Column(db.Text)
    screenshot = db.Column(db.String(200))
    status = db.Column(db.String(20), default='pending')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Settings(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    buy_price = db.Column(db.Float, default=15.0)
    sell_price = db.Column(db.Float, default=12.0)
    nagad_number = db.Column(db.String(20), default='01700000000')
    bkash_number = db.Column(db.String(20), default='01700000000')

class AdminUser(UserMixin):
    def __init__(self, id=1):
        self.id = id

admin_user = AdminUser()

@login_manager.user_loader
def load_user(user_id):
    return admin_user

# Bot Functions
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    with app.app_context():
        user = User.query.filter_by(telegram_id=user_id).first()
        if not user:
            user = User(telegram_id=user_id, username=update.effective_user.username)
            db.session.add(user)
            db.session.commit()
    
    if not context.user_data.get('welcome_sent'):
        welcome = """
🔥 **UNLIMITED GMAIL ACCOUNTS** 🔥

✅ ১০০% Fresh Gmail Accounts
✅ Phone Verified
✅ No Software/Bot Used

💰 **BUY PRICE:** ১৫ টাকা/প্রতি Gmail
💰 **SELL PRICE:** ১২ টাকা/প্রতি Gmail

👇 **Main Menu**
        """
        context.user_data['welcome_sent'] = True
        keyboard = [[InlineKeyboardButton("🔴 SELL", callback_data='sell')], 
                   [InlineKeyboardButton("🟢 BUY", callback_data='buy')],
                   [InlineKeyboardButton("💳 WITHDRAWAL", callback_data='withdraw')],
                   [InlineKeyboardButton("📞 HELP", callback_data='help')]]
        await update.message.reply_text(welcome, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    
    user_id = query.from_user.id
    with app.app_context():
        user = User.query.filter_by(telegram_id=user_id).first()
        settings = Settings.query.first()
        if not settings:
            settings = Settings()
            db.session.add(settings)
            db.session.commit()
    
    if data == 'sell':
        await query.edit_message_text("📤 **কতগুলো Gmail SELL করবেন?**\n\nশুধু সংখ্যা লিখুন:", parse_mode='Markdown')
        context.user_data['state'] = 'sell_qty'
        
    elif data == 'buy':
        total_price = settings.buy_price
        await query.edit_message_text(f"🛒 **Gmail কিনুন**\n\n💰 দাম: {total_price} টাকা/প্রতি\n\nকতগুলো কিনবেন?", parse_mode='Markdown')
        context.user_data['state'] = 'buy_qty'
        
    elif data == 'withdraw':
        balance = user.balance
        number = user.withdrawal_number or "Not Set"
        await query.edit_message_text(f"💰 **ব্যালেন্স:** {balance} টাকা\n\n📱 **Number:** `{number}`\n\nনতুন নাম্বার সেট করতে লিখুন:", parse_mode='Markdown')
        context.user_data['state'] = 'set_number'
        
    elif data == 'help':
        await query.edit_message_text("📞 **সাপোর্ট আসছে...**")

async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text
    state = context.user_data.get('state')
    
    with app.app_context():
        user = User.query.filter_by(telegram_id=user_id).first()
        settings = Settings.query.first()
    
    if state == 'sell_qty':
        try:
            qty = int(text)
            context.user_data['sell_qty'] = qty
            await update.message.reply_text("📧 **Gmail Accounts পাঠান:**\n\n`email:pass` ফরম্যাটে সবগুলো পাঠান:", parse_mode='Markdown')
            context.user_data['state'] = 'sell_accounts'
        except:
            await update.message.reply_text("❌ সঠিক সংখ্যা দিন!")
            
    elif state == 'sell_accounts':
        # Save transaction
        qty = context.user_data['sell_qty']
        amount = qty * settings.sell_price
        
        trans = Transaction(
            user_id=user_id,
            type='sell',
            quantity=qty,
            amount=amount,
            details=text,
            status='pending'
        )
        db.session.add(trans)
        db.session.commit()
        
        # Notify admin
        message_queue.put({
            'action': 'notify_admin',
            'type': 'sell',
            'user_id': user_id,
            'trans_id': trans.id
        })
        
        await update.message.reply_text("✅ **Accounts রেকর্ড হয়েছে!**\nঅপেক্ষা করুন ভেরিফিকেশনের জন্য।")
        del context.user_data['state']
        
    elif state == 'buy_qty':
        try:
            qty = int(text)
            amount = qty * settings.buy_price
            context.user_data['buy_qty'] = qty
            context.user_data['buy_amount'] = amount
            
            msg = f"""
💳 **পেমেন্ট করুন:** {amount} টাকা

**নগদ:** `{settings.nagad_number}`
**বকাশ:** `{settings.bkash_number}`

✅ **স্ক্রিনশট পাঠান**
            """
            await update.message.reply_text(msg, parse_mode='Markdown')
            context.user_data['state'] = 'buy_screenshot'
        except:
            await update.message.reply_text("❌ সঠিক সংখ্যা দিন!")
            
    elif state == 'buy_screenshot':
        # Save screenshot info (actual file handling in web)
        qty = context.user_data['buy_qty']
        amount = context.user_data['buy_amount']
        
        trans = Transaction(
            user_id=user_id,
            type='buy',
            quantity=qty,
            amount=amount,
            details=f"Screenshot: {text}",
            status='pending'
        )
        db.session.add(trans)
        db.session.commit()
        
        message_queue.put({
            'action': 'notify_admin',
            'type': 'buy',
            'user_id': user_id,
            'trans_id': trans.id
        })
        
        await update.message.reply_text("✅ **পেমেন্ট রেকর্ড!** ভেরিফিকেশনের জন্য অপেক্ষা করুন।")
        del context.user_data['state']

# Flask Routes
@app.route('/')
@login_required
def dashboard():
    stats = {
        'users': User.query.count(),
        'pending': Transaction.query.filter_by(status='pending').count(),
        'total_balance': db.session.query(db.func.sum(User.balance)).scalar() or 0
    }
    return render_template('dashboard.html', stats=stats)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        if request.form['password'] == ADMIN_PASSWORD:
            login_user(admin_user)
            return redirect(url_for('dashboard'))
        flash('❌ Wrong Password!')
    return '''
    <!DOCTYPE html>
    <html><head><title>Login</title><style>body{font-family:sans-serif;padding:50px;background:#1a1a1a;color:white;text-align:center}input{padding:10px;margin:10px;font-size:18px;border-radius:5px;border:none}button{padding:12px 30px;background:#00ff88;color:black;font-weight:bold;border:none;border-radius:5px;cursor:pointer;font-size:16px}</style></head>
    <body>
        <h1>🔐 Admin Login</h1>
        <form method="post">
            <input type="password" name="password" placeholder="Password" required>
            <br><button type="submit">Login</button>
        </form>
    </body></html>
    '''

@app.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/users')
@login_required
def users_list():
    users = User.query.all()
    return render_template('users.html', users=users)

@app.route('/transactions')
@login_required
def transactions():
    trans = Transaction.query.order_by(Transaction.created_at.desc()).all()
    return render_template('transactions.html', transactions=trans)

@app.route('/verify/<int:trans_id>')
@login_required
def verify(trans_id):
    trans = Transaction.query.get(trans_id)
    user = User.query.get(trans.user_id)
    
    if trans.type == 'sell':
        user.balance += trans.amount
    elif trans.type == 'buy':
        user.balance += trans.quantity * 10  # Give Gmails logic here
    
    trans.status = 'verified'
    db.session.commit()
    
    # Notify user
    message_queue.put({'action': 'notify_user', 'user_id': user.telegram_id, 'message': '✅ Verified! Balance updated.'})
    flash('✅ Verified!')
    return redirect(url_for('transactions'))

@app.route('/reject/<int:trans_id>')
@login_required
def reject(trans_id):
    trans = Transaction.query.get(trans_id)
    trans.status = 'rejected'
    db.session.commit()
    flash('❌ Rejected!')
    return redirect(url_for('transactions'))

@app.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    sett = Settings.query.first()
    if request.method == 'POST':
        sett.buy_price = float(request.form['buy_price'])
        sett.sell_price = float(request.form['sell_price'])
        sett.nagad_number = request.form['nagad']
        sett.bkash_number = request.form['bkash']
        db.session.commit()
        flash('✅ Settings Updated!')
    return render_template('settings.html', sett=sett)

# Background processors
def run_bot():
    global bot_app
    application = Application.builder().token(BOT_TOKEN).build()
    
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))
    
    bot_app = application
    print("🤖 Bot Started!")
    application.run_polling(drop_pending_updates=True)

def process_queues():
    global bot_app
    while True:
        try:
            # Process message queue
            if not message_queue.empty():
                msg = message_queue.get_nowait()
                if bot_app and msg.get('action') == 'notify_user':
                    asyncio.run_coroutine_threadsafe(
                        bot_app.bot.send_message(msg['user_id'], msg['message']),
                        bot_app.loop
                    )
        except:
            pass
        asyncio.sleep(0.1)

def init_db():
    with app.app_context():
        db.create_all()
        if not Settings.query.first():
            db.session.add(Settings())
            db.session.commit()
    print("✅ Database Ready!")

if __name__ == '__main__':
    init_db()
    
    # Start bot thread
    bot_thread = threading.Thread(target=run_bot, daemon=True)
    bot_thread.start()
    
    # Start queue processor
    queue_thread = threading.Thread(target=process_queues, daemon=True)
    queue_thread.start()
    
    print("🚀 Server Starting...")
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
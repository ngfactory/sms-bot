import asyncio
import requests
import pandas as pd
import io
import re
import sqlite3
import os
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, ContextTypes, CommandHandler, MessageHandler, CallbackQueryHandler, filters

# ==========================================
# ⭐ Render가 요구하는 가짜 웹서버 (Flask)
# ==========================================
from flask import Flask
import threading

app = Flask(__name__)

@app.route('/')
def home():
    return "Bot is running"

def run_web():
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port, use_reloader=False)

threading.Thread(target=run_web, daemon=True).start()

# ==========================================
# ⚠️ 설정
# ==========================================
TELEGRAM_TOKEN = os.getenv('TELEGRAM_TOKEN')
SMS_API_KEY = os.getenv('SMS_API_KEY')
MY_WALLET_ADDRESS = 'TGoVNkwzjyN8NZyMQtnEwuwwx9wAKGdMaN'
USDT_TO_KRW = 1350
ADMIN_TELEGRAM = 'ngfactory'
ADMIN_ID = 8543165368
GIF_PATH = '너굴공장.gif'

PRICE_SHORT = 50
PRICE_LONG = 150
MIN_CHARGE_USDT = 30

def get_kst_now():
    return datetime.now() + timedelta(hours=9)

# ==========================================
# DB 초기화
# ==========================================
def init_db():
    conn = sqlite3.connect('transactions.db')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS used_txids (
                    txid TEXT PRIMARY KEY,
                    user_id INTEGER,
                    amount REAL,
                    sender_address TEXT,
                    used_at TIMESTAMP
                 )''')
    c.execute('''CREATE TABLE IF NOT EXISTS user_balance (
                    user_id INTEGER PRIMARY KEY,
                    balance_krw REAL DEFAULT 0,
                    balance_usdt REAL DEFAULT 0,
                    last_updated TIMESTAMP
                 )''')
    conn.commit()
    conn.close()

def is_txid_used(txid):
    conn = sqlite3.connect('transactions.db')
    c = conn.cursor()
    c.execute("SELECT * FROM used_txids WHERE txid = ?", (txid,))
    result = c.fetchone()
    conn.close()
    return result is not None

def save_txid(txid, user_id, amount, sender_address):
    conn = sqlite3.connect('transactions.db')
    c = conn.cursor()
    c.execute("INSERT INTO used_txids VALUES (?, ?, ?, ?, ?)", (txid, user_id, amount, sender_address, get_kst_now()))
    conn.commit()
    conn.close()

def get_balance(user_id):
    conn = sqlite3.connect('transactions.db')
    c = conn.cursor()
    c.execute("SELECT balance_krw, balance_usdt FROM user_balance WHERE user_id = ?", (user_id,))
    result = c.fetchone()
    conn.close()
    return result if result else (0, 0)

def update_balance(user_id, krw_amount, usdt_amount):
    conn = sqlite3.connect('transactions.db')
    c = conn.cursor()
    c.execute("SELECT balance_krw, balance_usdt FROM user_balance WHERE user_id = ?", (user_id,))
    result = c.fetchone()
    if result:
        c.execute("UPDATE user_balance SET balance_krw = ?, balance_usdt = ?, last_updated = ? WHERE user_id = ?", (result[0] + krw_amount, result[1] + usdt_amount, get_kst_now(), user_id))
    else:
        c.execute("INSERT INTO user_balance VALUES (?, ?, ?, ?)", (user_id, krw_amount, usdt_amount, get_kst_now()))
    conn.commit()
    conn.close()

# ==========================================
# 사장님 알림 전송 함수
# ==========================================
async def send_admin_alert(context: ContextTypes.DEFAULT_TYPE, message: str):
    try:
        await context.bot.send_message(chat_id=ADMIN_ID, text=message, parse_mode='Markdown')
    except Exception as e:
        print(f"관리자 알림 전송 실패: {e}")

# ==========================================
# 버튼 생성
# ==========================================
def get_main_keyboard():
    keyboard = [
        [InlineKeyboardButton("💬 문자 발송", callback_data='menu_send'), InlineKeyboardButton("💰 요금안내", callback_data='price_info')],
        [InlineKeyboardButton("💳 충전방법안내", callback_data='charge_info'), InlineKeyboardButton("💵 보유금", callback_data='my_balance')],
        [InlineKeyboardButton("🎧 고객센터", url=f"https://t.me/{ADMIN_TELEGRAM}")]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_send_keyboard():
    keyboard = [
        [InlineKeyboardButton("📝 단문 (70자 이하)", callback_data='type_short'), InlineKeyboardButton("📄 장문 (70자 초과)", callback_data='type_long')],
        [InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_name_option_keyboard(sms_type):
    keyboard = [
        [InlineKeyboardButton("👤 이름 포함", callback_data=f'name_yes_{sms_type}'), InlineKeyboardButton("🚫 이름 미포함", callback_data=f'name_no_{sms_type}')],
        [InlineKeyboardButton("🔙 뒤로가기", callback_data='menu_send'), InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_back_keyboard():
    keyboard = [
        [InlineKeyboardButton("🔙 뒤로가기", callback_data='back_to_main')],
        [InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_contact_found_keyboard():
    keyboard = [
        [InlineKeyboardButton("🔙 뒤로가기", callback_data='menu_send'), InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_final_keyboard():
    keyboard = [
        [InlineKeyboardButton("🎧 관리자 문의", url=f"https://t.me/{ADMIN_TELEGRAM}")],
        [InlineKeyboardButton("🏠 처음으로", callback_data='back_to_main')]
    ]
    return InlineKeyboardMarkup(keyboard)

# ==========================================
# 1. /start 명령어 (인삿말 볼드체 적용)
# ==========================================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    customer_name = user.first_name or "고객"
    username = f"@{user.username}" if user.username else "아이디 없음"
    
    now_kst = get_kst_now().strftime('%Y-%m-%d %H:%M:%S')
    
    admin_msg = (
        f"👤 [고객 입장 알림]\n"
        f"• 이름: {customer_name}\n"
        f"• 아이디: {username}\n"
        f"• 고유 ID: {user.id}\n"
        f"• 시간: {now_kst}"
    )
    await send_admin_alert(context, admin_msg)
    
    # ⭐ 볼드체 적용
    caption = (
        "🦝 **24시 너굴공장**에 오신 것을 환영합니다.\n\n"
        "✅ **국내 최저가** 대량문자 발송 서비스\n"
        "✅ **24시간** 자동 발송 시스템 운영\n"
        "✅ **실시간** 잔액 및 발송 내역 확인\n\n"
        "아래 메뉴에서 원하시는 항목을 선택해주세요."
    )
    try:
        with open(GIF_PATH, 'rb') as gif:
            await update.message.reply_animation(animation=gif, caption=caption, reply_markup=get_main_keyboard(), parse_mode='Markdown')
    except FileNotFoundError:
        await update.message.reply_text(caption, reply_markup=get_main_keyboard(), parse_mode='Markdown')

# ==========================================
# 2. 버튼 콜백
# ==========================================
async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = update.effective_user.id

    if data == 'menu_send':
        bal_krw, bal_usdt = get_balance(user_id)
        text = (
            "💬 문자 발송\n\n발송하실 문자 유형을 선택해주세요.\n\n"
            "• 단문: 내용이 70자 이하일 때\n"
            "• 장문: 내용이 70자를 초과할 때\n\n"
            f"💰 현재 잔액: {bal_krw:,.0f}원 (약 {bal_usdt:.2f} USDT)"
        )
        await query.message.reply_text(text=text, reply_markup=get_send_keyboard())
        
    elif data == 'price_info':
        text = (
            "💰 요금안내\n\n"
            "• 단문 (70자 이하): 건당 50원\n"
            "• 장문 (70자 초과): 건당 150원"
        )
        await query.message.reply_text(text=text, reply_markup=get_back_keyboard())
        
    elif data == 'charge_info':
        text = (
            "💳 충전방법안내\n\n"
            "1. 충전 안내\n"
            "• 테더(USDT)를 TRC-20 (트론 네트워크) 로만 받습니다.\n"
            f"• 최소 충전 금액: {MIN_CHARGE_USDT} USDT 입니다. (미만 입금 시 충전 불가)\n"
            "• 충전하신 잔액은 소멸되지 않으며, 이용 기한이 없습니다.\n"
            "• 발송 실패한 건수만큼은 잔액으로 남아 다음 발송에 사용하실 수 있습니다.\n\n"
            "2. 입금 방법\n"
            f"아래 지갑 주소로 원하시는 금액을 보내주세요.\n\n"
            f"지갑 주소 (TRC-20):\n"
            f"`{MY_WALLET_ADDRESS}`\n\n"
            "3. 입금 후 안내\n"
            "⚠️ 중복 방지를 위해 아래 두 가지를 입력해주셔야 충전이 완료됩니다.\n"
            "• 트랜잭션 해시 (TxID)\n"
            "• 본인의 지갑 주소 (보낸 주소)\n\n"
            "입금 후 아래 [입금 완료 (TxID 입력)] 버튼을 눌러주세요."
        )
        keyboard = [[InlineKeyboardButton("✅ 입금 완료 (TxID 입력)", callback_data='charge_txid')],
                    [InlineKeyboardButton("🔙 뒤로가기", callback_data='back_to_main'), InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]]
        await query.message.reply_text(text=text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='Markdown')

    elif data == 'charge_txid':
        context.user_data['waiting_txid'] = True
        context.user_data['charge_step'] = 'txid'
        text = (
            "📝 **1단계: 트랜잭션 해시(TxID) 입력**\n\n"
            "입금하실 때 사용한 트랜잭션 해시(긴 영문+숫자)를 복사해서 붙여넣어 주세요."
        )
        keyboard = [[InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]]
        await query.message.reply_text(text=text, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == 'my_balance':
        bal_krw, bal_usdt = get_balance(user_id)
        text = (
            f"💵 내 보유금 잔액\n\n"
            f"• 원화: {bal_krw:,.0f}원\n"
            f"• 테더: {bal_usdt:.2f} USDT\n\n"
            f"(잔액은 충전 후 자동으로 누적되며, 발송 시 차감됩니다.)"
        )
        await query.message.reply_text(text=text, reply_markup=get_back_keyboard())

    elif data == 'resume_order':
        pending = context.user_data.get('pending_order')
        if not pending:
            await query.message.reply_text("❌ 이어서 할 주문이 없습니다. 처음부터 다시 시작해주세요.")
            return
        
        await execute_send(update, context, pending['content'], pending['contacts'], pending['include_name'], pending['unit_price'], user_id)
        context.user_data.pop('pending_order', None)
        return

    elif data.startswith('type_'):
        sms_type = data.split('_')[1]
        if sms_type == 'photo':
            return
        type_name = {'short': '단문', 'long': '장문'}.get(sms_type, '문자')
        text = (
            f"📝 {type_name} 발송을 선택하셨습니다.\n\n"
            f"전화번호가 적힌 엑셀 파일(.xlsx)을 업로드하거나,\n"
            f"채팅창에 번호를 복사+붙여넣기 해주세요.\n\n"
            f"👉 아래 버튼을 눌러 이름 포함 여부를 선택한 뒤, 파일을 올려주세요."
        )
        await query.message.reply_text(text=text, reply_markup=get_name_option_keyboard(sms_type))

    elif data.startswith('name_'):
        parts = data.split('_')
        name_option = parts[1]
        sms_type = parts[2]
        context.user_data['include_name'] = (name_option == 'yes')
        context.user_data['sms_type'] = sms_type
        type_name = {'short': '단문', 'long': '장문'}.get(sms_type, '문자')
        name_text = "이름 포함" if context.user_data['include_name'] else "이름 미포함"
        text = (
            f"✅ {type_name} 발송 / {name_text} 설정 완료!\n\n"
            f"이제 전화번호 파일(.xlsx)을 업로드하거나,\n"
            f"채팅창에 번호를 붙여넣기 해주세요."
        )
        keyboard = [[InlineKeyboardButton("🔙 뒤로가기", callback_data='menu_send'), InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]]
        await query.message.reply_text(text=text, reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == 'back_to_main':
        text = "🦝 24시 너굴공장에 오신 것을 환영합니다.\n\n아래 메뉴에서 원하시는 항목을 선택해주세요."
        await query.message.reply_text(text=text, reply_markup=get_main_keyboard())

# ==========================================
# 3. 번호 추출기
# ==========================================
def extract_contacts(raw_texts):
    results = []
    phone_pattern = re.compile(r'01[016789][\s\.\-]?\d{3,4}[\s\.\-]?\d{4}')
    for text in raw_texts:
        text = str(text).strip()
        if not text or text.lower() == 'nan': continue
        match = phone_pattern.search(text)
        if not match: continue
        phone = re.sub(r'[\s\.\-]', '', match.group())
        name_part = text.replace(match.group(), '').strip(' |,.\t')
        if '|' in name_part: name_part = name_part.split('|')[0].strip()
        if re.fullmatch(r'[\d\s\.\-]+', name_part): name_part = ''
        results.append({'number': phone, 'name': name_part})
    seen = set()
    unique_results = []
    for r in results:
        if r['number'] not in seen:
            seen.add(r['number'])
            unique_results.append(r)
    return unique_results

# ==========================================
# 4. 트랜잭션 검증
# ==========================================
def verify_transaction(txid, expected_amount_usdt, sender_address):
    try:
        url = f"https://api.trongrid.io/v1/transactions/{txid}"
        res = requests.get(url, timeout=10)
        if res.status_code != 200: return False, "입금 내역을 확인할 수 없습니다.", 0
        data = res.json()
        if 'data' not in data or len(data['data']) == 0: return False, "입금 내역을 찾을 수 없습니다.", 0
        tx = data['data'][0]
        if is_txid_used(txid): return False, "이미 사용된 트랜잭션입니다.", 0
        if not tx.get('ret', [{}])[0].get('contractRet') == 'SUCCESS': return False, "실패한 트랜잭션입니다.", 0
        
        contract = tx.get('raw_data', {}).get('contract', [{}])[0]
        if contract.get('type') != 'TriggerSmartContract': return False, "USDT(TRC-20) 전송 트랜잭션이 아닙니다.", 0
        
        contract_data = contract.get('parameter', {}).get('value', {})
        owner_hex = contract_data.get('owner_address', '')
        
        if owner_hex:
            try:
                convert_url = f"https://api.trongrid.io/wallet/validateaddress"
                convert_res = requests.post(convert_url, json={"address": owner_hex}, timeout=5)
                if convert_res.status_code == 200:
                    owner_base58 = convert_res.json().get('base58checkAddress', '')
                    if owner_base58.lower() != sender_address.lower():
                        return False, f"보낸 주소가 일치하지 않습니다.\n(입력한 주소: {sender_address}, 실제 보낸 주소: {owner_base58})", 0
            except:
                pass
        
        trc20_url = f"https://api.trongrid.io/v1/accounts/{MY_WALLET_ADDRESS}/transactions/trc20?limit=50"
        trc20_res = requests.get(trc20_url, timeout=10)
        if trc20_res.status_code != 200: return False, "지갑 내역을 확인할 수 없습니다.", 0
        trc20_data = trc20_res.json()
        if 'data' in trc20_data:
            for t in trc20_data['data']:
                if t.get('transaction_id') == txid:
                    amount = int(t.get('value', 0)) / 1_000_000
                    return True, "입금 확인 완료", amount
        return False, "지갑 주소로 입금된 내역이 없습니다.", 0
    except Exception:
        return False, "검증 오류가 발생했습니다.", 0

# ==========================================
# 5. 실제 발송 로직
# ==========================================
async def execute_send(update: Update, context: ContextTypes.DEFAULT_TYPE, content: str, contacts: list, include_name: bool, unit_price: int, user_id: int):
    total = len(contacts)
    total_cost = total * unit_price
    bal_krw, bal_usdt = get_balance(user_id)
    
    if bal_krw < total_cost:
        keyboard = [
            [InlineKeyboardButton("💳 충전방법안내 바로가기", callback_data='charge_info')],
            [InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]
        ]
        await update.message.reply_text(
            f"❌ **잔액이 부족합니다.**\n\n"
            f"• 필요 금액: {total_cost:,}원\n"
            f"• 현재 잔액: {bal_krw:,.0f}원\n\n"
            f"충전 후, 아까 주문을 이어서 하실 수 있습니다.\n"
            f"아래 버튼을 눌러 충전해주세요.",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        context.user_data['pending_order'] = {
            'content': content,
            'contacts': contacts,
            'include_name': include_name,
            'unit_price': unit_price
        }
        return
    
    progress_messages = []
    msg = await update.message.reply_text(f"✅ 총 {total}건 발송을 시작합니다...\n\n(발송에는 시간이 다소 소요될 수 있습니다.)")
    progress_messages.append(msg)

    success_count = 0
    fail_count = 0
    url = "https://smsworld.org/api/sms/send"
    headers = {"Content-Type": "application/json", "X-API-Key": SMS_API_KEY}
    loop = asyncio.get_running_loop()

    chunk_size = 3
    for i in range(0, total, chunk_size):
        chunk = contacts[i:i+chunk_size]
        async def send_one(contact):
            final_content = f"{contact['name']}님, {content}" if include_name and contact['name'] else content
            data = {"recipient": contact['number'], "content": final_content}
            try:
                res = await loop.run_in_executor(None, lambda: requests.post(url, headers=headers, json=data, timeout=10))
                return res.status_code == 200
            except: return False
        
        results = await asyncio.gather(*(send_one(c) for c in chunk))
        for r in results:
            if r: success_count += 1
            else: fail_count += 1
        
        if (i + chunk_size) % max(1, total // 4) == 0 or (i + chunk_size) >= total:
            percent = min(100, int(((i + chunk_size) / total) * 100))
            new_msg = await update.message.reply_text(f"⏳ 발송 진행 중... {percent}% ({i+chunk_size}/{total})")
            for m in progress_messages:
                try: await m.delete()
                except: pass
            progress_messages = [new_msg]
        await asyncio.sleep(0.2)

    actual_cost = success_count * unit_price
    update_balance(user_id, -actual_cost, -(actual_cost / USDT_TO_KRW))
    new_bal_krw, new_bal_usdt = get_balance(user_id)
    
    result_text = (
        "📜 [거래 완료증]\n"
        "━━━━━━━━━━━━━━━\n"
        f"✅ 최종 발송 성공: {success_count}건\n"
        f"❌ 발송 실패: {fail_count}건\n"
        f"📊 총 시도: {total}건\n"
        "━━━━━━━━━━━━━━━\n"
        f"💰 사용 금액: {actual_cost:,}원\n"
        f"💵 남은 잔액: {new_bal_krw:,.0f}원\n"
        f"🪙 테더 환산: {new_bal_usdt:.2f} USDT\n"
        "━━━━━━━━━━━━━━━\n"
    )
    if fail_count > 0:
        result_text += f"⚠️ 실패한 {fail_count}건은 잔액으로 보존되었습니다.\n\n"
    result_text += "이용해주셔서 감사합니다 고객님. 다음에 또 찾아주세요🦝"
    
    for m in progress_messages:
        try: await m.delete()
        except: pass
    await update.message.reply_text(result_text, reply_markup=get_final_keyboard())
    
    user = update.effective_user
    customer_name = user.first_name or "고객"
    username = f"@{user.username}" if user.username else "아이디 없음"
    now_kst = get_kst_now().strftime('%Y-%m-%d %H:%M:%S')
    admin_msg = (
        f"🔔 [거래 완료 알림]\n"
        f"• 고객: {customer_name} ({username})\n"
        f"• 고유 ID: {user_id}\n"
        f"• 발송 성공: {success_count}건\n"
        f"• 발송 실패: {fail_count}건\n"
        f"• 사용 금액: {actual_cost:,}원\n"
        f"• 남은 잔액: {new_bal_krw:,.0f}원 ({new_bal_usdt:.2f} USDT)\n"
        f"• 시간: {now_kst}"
    )
    await send_admin_alert(context, admin_msg)

# ==========================================
# 6. 파일 처리 핸들러
# ==========================================
async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    document = update.message.document
    if not document.file_name.endswith(('.xlsx', '.xls')):
        await update.message.reply_text("⚠️ 엑셀 파일(.xlsx)만 업로드해주세요!")
        return
    loading_msg = await update.message.reply_text("📥 파일을 확인하고 있습니다...")
    try:
        file = await context.bot.get_file(document.file_id)
        file_bytes = await file.download_as_bytearray()
        df = pd.read_excel(io.BytesIO(file_bytes), header=None)
        all_texts = df.astype(str).values.flatten().tolist()
        contacts = extract_contacts(all_texts)
        if not contacts:
            await loading_msg.edit_text("⚠️ 유효한 전화번호가 없습니다.")
            return
        context.user_data['contacts'] = contacts
        await loading_msg.edit_text(f"✅ 총 {len(contacts)}건의 번호를 찾았습니다.\n\n이제 보내실 문자 내용을 입력해주세요.", reply_markup=get_contact_found_keyboard())
    except Exception as e:
        await loading_msg.edit_text(f"❌ 파일 처리 중 에러: {str(e)}")

# ==========================================
# 7. 텍스트 메시지 처리
# ==========================================
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    if text.startswith('/'): return
    user_id = update.effective_user.id

    if context.user_data.get('waiting_txid'):
        charge_step = context.user_data.get('charge_step', 'txid')
        
        if charge_step == 'txid':
            context.user_data['charge_txid'] = text.strip()
            context.user_data['charge_step'] = 'address'
            keyboard = [[InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]]
            await update.message.reply_text(
                "📝 **2단계: 본인 지갑 주소 입력**\n\n"
                "입금하실 때 사용한 **본인의 지갑 주소(보낸 주소)** 를 입력해주세요.\n"
                "(예: T로 시작하는 주소)",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            return
            
        elif charge_step == 'address':
            txid = context.user_data.get('charge_txid', '')
            sender_address = text.strip()
            
            checking_msg = await update.message.reply_text("⏳ 입금 확인 중입니다. 시간이 다소 소요될 수 있으니 잠시만 기다려주세요...")
            
            success, message, amount = verify_transaction(txid, 0, sender_address)
            
            if not success:
                await checking_msg.edit_text(
                    f"❌ 입금이 확인되지 않았습니다.\n\n"
                    f"입력에 착오가 있다면 다시 한 번 확인해주세요.\n\n"
                    f"사유: {message}"
                )
                context.user_data.clear()
                return
            if amount < MIN_CHARGE_USDT:
                await checking_msg.edit_text(
                    f"❌ 최소 충전 금액 미달\n\n"
                    f"• 입금하신 금액: {amount:.2f} USDT\n"
                    f"• 최소 충전 금액: {MIN_CHARGE_USDT} USDT\n\n"
                    f"30테더 미만 입금 시에는 충전이 불가합니다. 다시 확인해주세요."
                )
                context.user_data.clear()
                return
                
            save_txid(txid, user_id, amount, sender_address)
            charge_krw = round(amount * USDT_TO_KRW, 0)
            update_balance(user_id, charge_krw, amount)
            
            new_bal_krw, new_bal_usdt = get_balance(user_id)
            
            pending = context.user_data.get('pending_order')
            if pending:
                keyboard = [[InlineKeyboardButton("🔄 아까 주문 이어서 하기", callback_data='resume_order')],
                            [InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]]
                await checking_msg.edit_text(
                    f"✅ 충전이 완료되었습니다!\n\n"
                    f"• 충전 금액: {amount:.2f} USDT (약 {charge_krw:,.0f}원)\n"
                    f"• 현재 잔액: {new_bal_krw:,.0f}원 (약 {new_bal_usdt:.2f} USDT)\n\n"
                    f"아까 진행하시던 주문이 있습니다.\n"
                    f"아래 버튼을 눌러 이어서 진행해주세요.",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
            else:
                await checking_msg.edit_text(
                    f"✅ 충전이 완료되었습니다!\n\n"
                    f"• 충전 금액: {amount:.2f} USDT (약 {charge_krw:,.0f}원)\n"
                    f"• 현재 잔액: {new_bal_krw:,.0f}원 (약 {new_bal_usdt:.2f} USDT)\n\n"
                    f"이제 [💬 문자 발송] 메뉴에서 주문을 넣어주세요!"
                )
            
            user = update.effective_user
            customer_name = user.first_name or "고객"
            username = f"@{user.username}" if user.username else "아이디 없음"
            now_kst = get_kst_now().strftime('%Y-%m-%d %H:%M:%S')
            admin_msg = (
                f"💰 [충전 완료 알림]\n"
                f"• 고객: {customer_name} ({username})\n"
                f"• 고유 ID: {user_id}\n"
                f"• 충전 금액: {amount:.2f} USDT (약 {charge_krw:,.0f}원)\n"
                f"• 보낸 주소: {sender_address}\n"
                f"• 현재 잔액: {new_bal_krw:,.0f}원 ({new_bal_usdt:.2f} USDT)\n"
                f"• 시간: {now_kst}"
            )
            await send_admin_alert(context, admin_msg)
            
            context.user_data.pop('waiting_txid', None)
            context.user_data.pop('charge_step', None)
            context.user_data.pop('charge_txid', None)
            return

    if not context.user_data.get('contacts'):
        raw_texts = text.split('\n')
        contacts = extract_contacts(raw_texts)
        if contacts:
            context.user_data['contacts'] = contacts
            await update.message.reply_text(f"✅ 총 {len(contacts)}건의 번호를 찾았습니다.\n\n이제 보내실 문자 내용을 입력해주세요.", reply_markup=get_contact_found_keyboard())
        return

    if context.user_data.get('contacts') and not context.user_data.get('total_price'):
        temp_contacts = extract_contacts(text.split('\n'))
        if len(temp_contacts) >= 2:
            context.user_data['contacts'] = temp_contacts
            await update.message.reply_text(f"🔄 전화번호를 새로 입력하신 것 같아 다시 세팅했습니다.\n\n✅ 총 {len(temp_contacts)}건의 번호를 찾았습니다.\n\n이제 보내실 문자 내용을 입력해주세요.", reply_markup=get_contact_found_keyboard())
            return

    if context.user_data.get('contacts') and not context.user_data.get('total_price'):
        byte_len = len(text.encode('utf-8'))
        sms_type = context.user_data.get('sms_type', 'short')
        if sms_type == 'short' and byte_len > 70:
            keyboard = [[InlineKeyboardButton("🔙 뒤로가기", callback_data='menu_send'), InlineKeyboardButton("🏠 메인으로", callback_data='back_to_main')]]
            await update.message.reply_text(f"⚠️ 입력하신 내용은 {byte_len}자로, 단문 기준(70자)을 초과했습니다.\n\n70자가 초과되는 장문 내용은 [장문] 버튼을 클릭해주세요.\n\n아래 버튼을 눌러 메뉴로 돌아가실 수 있습니다.", reply_markup=InlineKeyboardMarkup(keyboard))
            return
        
        context.user_data['content'] = text
        total_count = len(context.user_data['contacts'])
        if sms_type == 'short': unit_price = PRICE_SHORT
        elif sms_type == 'long': unit_price = PRICE_LONG
        context.user_data['unit_price'] = unit_price
        context.user_data['total_price'] = total_count * unit_price
        
        await execute_send(update, context, text, context.user_data['contacts'], context.user_data.get('include_name', False), unit_price, user_id)
        context.user_data.clear()

# ==========================================
# 8. 봇 실행
# ==========================================
if __name__ == '__main__':
    init_db()
    print("봇이 실행 중입니다. /start 를 눌러보세요!")
    application = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    application.add_handler(CommandHandler('start', start))
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    application.run_polling()
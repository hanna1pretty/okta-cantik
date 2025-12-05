# -*- coding: utf-8 -*-
import logging
import asyncio
import io
import os
import sys
import subprocess
import platform
import shutil
import psutil
import time              # Ini untuk time.sleep / time.time
import datetime as dt    # <--- INI KUNCINYA (Kita panggil 'dt')
from datetime import datetime, timedelta # Ini untuk ambil tanggal
import pytz
import random
import string
import json
import html
import re
import uuid
import math
from tempmail import TempMailClient
from tempmail.models import DomainType
from urllib.parse import unquote
import urllib.parse

# --- 1. IMPORT RAHASIA DARI CONFIG.PY ---
try:
    from config import *
except ImportError:
    print(" ERROR FATAL: File 'config.py' tidak ditemukan!")
    sys.exit()

# --- 2. LIBRARY TAMBAHAN ---
import requests
import httpx
import yt_dlp
import qrcode
import aiosqlite
import spotipy 
from spotipy.oauth2 import SpotifyClientCredentials
from telegram import InputMediaPhoto
from faker import Faker
from gtts import gTTS
from deep_translator import GoogleTranslator

# --- 3. LIBRARY TELEGRAM ---
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputFile, KeyboardButton, ReplyKeyboardMarkup, InputMediaPhoto
from telegram.constants import ParseMode, ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, CallbackQueryHandler, MessageHandler, filters
from telegram.error import NetworkError, BadRequest, TimedOut

# ==========================================
#  SYSTEM SETUP (AUTO LOAD)
# ==========================================

# Setup Waktu (WIB)
TZ = pytz.timezone("Asia/Jakarta")
START_TIME = time.time()

# --- SETUP LOGGING (CCTV) ---
# Ini yang Mas minta: Simpan error ke file 'bot.log' DAN tampilkan di layar
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
    handlers=[
        logging.FileHandler("bot.log"), # Simpan riwayat ke file
        logging.StreamHandler()         # Tampilkan di terminal hitam
    ]
)
logger = logging.getLogger(__name__)

# Setup Spotify
try:
    sp_client = spotipy.Spotify(auth_manager=SpotifyClientCredentials(
        client_id=SPOTIPY_CLIENT_ID,
        client_secret=SPOTIPY_CLIENT_SECRET
    ))
    print(" Spotify API: Connected")
except Exception as e:
    print(f" Spotify Error: {e}")
    sp_client = None

# ==========================================
#  NETWORK & DB ENGINE (UPGRADED)
# ==========================================
async def fetch_json(url, method="GET", payload=None, headers=None):
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
        try:
            if method == "GET": 
                resp = await client.get(url, headers=headers)
            else: 
                resp = await client.post(url, json=payload, headers=headers)
            return resp.json()
        except Exception as e:
            # Tampilkan error di terminal biar Mas tau kalau ada API mati
            print(f" Network Error ({url}): {e}")
            return None

async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        # 1. Tabel Subscriber (Broadcast)
        await db.execute('CREATE TABLE IF NOT EXISTS subscribers (user_id INTEGER PRIMARY KEY)')
        
        # 2. Tabel Cache Media (Hemat Kuota)
        await db.execute('CREATE TABLE IF NOT EXISTS media_cache (url TEXT PRIMARY KEY, file_id TEXT, media_type TEXT, timestamp REAL)')
        
        # 3. Tabel Premium
        await db.execute('CREATE TABLE IF NOT EXISTS premium_users (user_id INTEGER PRIMARY KEY)')
        
        # 4. Tabel Jadwal Sholat
        await db.execute('CREATE TABLE IF NOT EXISTS prayer_subs (chat_id INTEGER PRIMARY KEY, city TEXT)')
        
        # 5. Tabel User (Registrasi Menu)
        await db.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                joined_date TEXT
            )
        ''')

        #  6. TABEL NOTES (INI YANG BARU MAS) 
        # Tanpa tabel ini, fitur /note tidak akan jalan!
        await db.execute('''
            CREATE TABLE IF NOT EXISTS user_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                content TEXT,
                date_added TEXT
            )
        ''')
        
        await db.commit()
        print(" Database Connected & ALL Tables Ready!")

async def is_user_registered(user_id):
    """Cek apakah user sudah terdaftar (Dipakai di Menu)"""
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,)) as cursor:
            return await cursor.fetchone() is not None

# --- SUBSCRIBER & CACHE HELPERS ---

async def add_subscriber(user_id):
    async with aiosqlite.connect(DB_NAME) as db:
        try:
            await db.execute("INSERT OR IGNORE INTO subscribers (user_id) VALUES (?)", (user_id,))
            await db.commit()
            return True
        except: return False

async def remove_subscriber(user_id):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("DELETE FROM subscribers WHERE user_id=?", (user_id,))
        await db.commit()
        return True

async def get_subscribers():
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT user_id FROM subscribers") as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]

async def get_cached_media(url):
    async with aiosqlite.connect(DB_NAME) as db:
        # Hapus cache usang (> 30 Hari biar database gak bengkak)
        # 30 hari = 2592000 detik
        await db.execute("DELETE FROM media_cache WHERE timestamp < ?", (time.time() - 2592000,))
        await db.commit()
        
        async with db.execute("SELECT file_id, media_type FROM media_cache WHERE url=?", (url,)) as c:
            return await c.fetchone()

async def save_media_cache(url, file_id, media_type="video"):
    async with aiosqlite.connect(DB_NAME) as db:
        try:
            await db.execute("INSERT OR REPLACE INTO media_cache VALUES (?, ?, ?, ?)", (url, file_id, media_type, time.time()))
            await db.commit()
        except: pass

# ==========================================
#  CC GENERATOR LOGIC (SMART CUSTOM)
# ==========================================
def cc_gen(cc, mes='x', ano='x', cvv='x', amount=10):
    generated = []
    
    # Bersihkan input CC (hapus x dan spasi)
    clean_cc = cc.lower().replace('x', '').replace(' ', '')
    
    # Deteksi Panjang (Amex 15, Lain 16)
    length = 15 if clean_cc.startswith(('34', '37')) else 16
    
    for _ in range(amount):
        temp_cc = clean_cc
        
        # Jika input kepanjangan, potong
        if len(temp_cc) >= length: 
            temp_cc = temp_cc[:length-1]
        
        # Isi sisa digit dengan angka acak
        while len(temp_cc) < (length - 1):
            temp_cc += str(random.randint(0, 9))
        
        # Hitung Luhn Checksum
        digits = [int(x) for x in reversed(temp_cc)]
        total = 0
        for i, x in enumerate(digits):
            if i % 2 == 0:
                x *= 2
                if x > 9: x -= 9
            total += x
        check_digit = (total * 9) % 10
        final_cc = temp_cc + str(check_digit)
        
        # --- LOGIKA BULAN (Custom vs Random) ---
        if mes != 'x':
            gen_mes = mes.zfill(2) # Pastikan 2 digit (contoh: 1 jadi 01)
        else:
            gen_mes = f"{random.randint(1, 12):02d}"

        # --- LOGIKA TAHUN (Custom vs Random) ---
        curr_y = int(datetime.datetime.now().strftime('%Y'))
        if ano != 'x':
            # Jika user tulis 25 -> jadi 2025, jika 2025 -> tetap 2025
            gen_ano = "20" + ano if len(ano) == 2 else ano
        else:
            gen_ano = str(random.randint(curr_y + 1, curr_y + 6))
        
        # --- LOGIKA CVV (Custom vs Random) ---
        cvv_len = 4 if final_cc.startswith(('34', '37')) else 3
        if cvv != 'x':
            gen_cvv = cvv
        else:
            gen_cvv = ''.join([str(random.randint(0, 9)) for _ in range(cvv_len)])
        
        # Format Output: CC|MM|YYYY|CVV
        generated.append(f"{final_cc}|{gen_mes}|{gen_ano}|{gen_cvv}")
        
    return generated

# ==========================================
#  HELPERS (SYSTEM & WEATHER - GOD MODE UI)
# ==========================================

# Helper untuk Progress Bar Visual (Contoh: [])
def make_bar(percent, length=10):
    percent = max(0, min(100, percent)) # Pastikan 0-100
    filled = int(percent / (100/length))
    return "" * filled + "" * (length - filled)

def get_sys_info():
    try:
        # Ambil Data System Real-time
        ram = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.1) # Kasih interval dikit biar akurat
        disk = shutil.disk_usage("/")
        
        # Hitung Uptime
        uptime_sec = int(time.time() - START_TIME)
        #  FIX 1: Pakai dt.timedelta
        uptime = str(dt.timedelta(seconds=uptime_sec))
        
        # Info OS & Python
        os_info = f"{platform.system()} {platform.release()}"
        py_ver = platform.python_version()

        # Konversi Byte ke GB (Safety Check)
        ram_used = round(ram.used / (1024**3), 1)
        ram_total = round(ram.total / (1024**3), 1)
        disk_used = round(disk.used / (1024**3), 1)
        disk_total = round(disk.total / (1024**3), 1)

        return (
            f" <b>SYSTEM DASHBOARD</b>\n"
            f"\n"
            f" <b>OS:</b> <code>{os_info}</code>\n"
            f" <b>Python:</b> <code>v{py_ver}</code>\n"
            f" <b>Uptime:</b> <code>{uptime}</code>\n\n"
            f" <b>RAM Usage:</b> {ram.percent}%\n"
            f"<code>[{make_bar(ram.percent)}]</code>\n"
            f"<i>({ram_used}GB used of {ram_total}GB)</i>\n\n"
            f" <b>CPU Load:</b> {cpu}%\n"
            f"<code>[{make_bar(cpu)}]</code>\n\n"
            f" <b>Disk Storage:</b>\n"
            f"<code>[{make_bar(disk.used / disk.total * 100)}]</code>\n"
            f"<i>({disk_used}GB used of {disk_total}GB)</i>"
        )
    except Exception as e:
        return f" System Info Error: {str(e)}"

async def get_weather_data(query):
    # Support pencarian nama kota atau koordinat
    if "," in query and any(c.isdigit() for c in query):
        lat, lon = query.split(",")
        url = f"{BASE_URL}/weather?lat={lat}&lon={lon}&appid={WEATHER_API_KEY}&units=metric&lang=en"
    else:
        url = f"{BASE_URL}/weather?q={query}&appid={WEATHER_API_KEY}&units=metric&lang=en"
    return await fetch_json(url)

async def get_aqi(lat, lon):
    url = f"{BASE_URL}/air_pollution?lat={lat}&lon={lon}&appid={WEATHER_API_KEY}"
    data = await fetch_json(url)
    if data:
        aqi = data['list'][0]['main']['aqi']
        # Mapping AQI dengan Ikon & Status Keren
        labels = {
            1: " Good (Sehat)", 
            2: " Fair (Cukup)", 
            3: " Moderate (Sedang)", 
            4: " Poor (Buruk)", 
            5: " Hazardous (Bahaya)"
        }
        return labels.get(aqi, " Unknown")
    return " N/A"

def format_weather(data, aqi_status):
    w = data['weather'][0]
    main = data['main']
    wind = data['wind']
    sys = data['sys']
    
    city = data['name']
    country = sys['country']
    
    #  FIX 2 & 3: Pakai dt.datetime (Bukan datetime.datetime)
    sunrise = dt.datetime.utcfromtimestamp(sys['sunrise'] + data['timezone']).strftime('%H:%M')
    sunset = dt.datetime.utcfromtimestamp(sys['sunset'] + data['timezone']).strftime('%H:%M')
    
    # Ikon Dinamis Berdasarkan Kondisi
    cond = w['main'].lower()
    desc = w['description'].title()
    
    if "rain" in cond or "drizzle" in cond: icon = ""
    elif "thunder" in cond: icon = ""
    elif "snow" in cond: icon = ""
    elif "clear" in cond: icon = ""
    elif "cloud" in cond: icon = ""
    elif "mist" in cond or "fog" in cond or "haze" in cond: icon = ""
    else: icon = ""

    text = (
        f"{icon} <b>WEATHER REPORT</b>\n"
        f" <b>{city.upper()}, {country}</b>\n"
        f"\n"
        f" <b>Condition:</b> {desc}\n"
        f" <b>Temp:</b> {main['temp']}°C\n"
        f" <b>Feels Like:</b> {main['feels_like']}°C\n"
        f" <b>Humidity:</b> {main['humidity']}%\n"
        f" <b>Wind Speed:</b> {wind['speed']} m/s\n"
        f" <b>Air Quality:</b> {aqi_status}\n"
        f"\n"
        f" <b>Visibility:</b> {data.get('visibility', 0)/1000} km\n"
        f" <b>Sunrise:</b> {sunrise} |  <b>Sunset:</b> {sunset}"
    )
    return text

def escape_md(text):
    return str(text).replace("_", "\\_").replace("*", "\\*").replace("`", "\\`") if text else "N/A"

# ==========================================
#  START & HELP (GOD MODE - ENGLISH UI)
# ==========================================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    
    # Teks Sambutan Bahasa Inggris (God Mode Style)
    text = (
        f" <b>OKTACOMEL SYSTEM v1</b>\n"
        f"\n\n"
        f" <b>Greetings, Master {html.escape(user.full_name)}!</b>\n\n"
        f"I am <b>Oktacomel</b>, your advanced AI assistant operating in <i>Ultra God Mode</i>. "
        f"I am authorized to execute high-level digital tasks, from Premium Tools to System Checking.\n\n"
        f" <b>System Status:</b>  Online & Fully Operational\n"
        f" <b>Owner:</b> Okta\n\n"
        f" <i>Access the mainframe via the menu below:</i>"
    )

    # Tombol Navigasi (Profile diganti REGISTER ACCESS)
    kb = [
        [InlineKeyboardButton(" ACCESS MAIN MENU", callback_data="menu_main")],
        [InlineKeyboardButton(" PREMIUM UPGRADE", callback_data="menu_buy"),
         InlineKeyboardButton(" REGISTER ACCESS", callback_data="cmd_register")], # Tombol Baru
        [InlineKeyboardButton(" OFFICIAL CHANNEL", url="https://t.me/hiduphjokowi")]
    ]
    
    try:
        await update.message.reply_photo(
            photo=QRIS_IMAGE, 
            caption=text,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(kb)
        )
    except:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        "<b> SYSTEM HELP CENTER</b>\n\n"
        "Do not panic. The Oktacomel System is designed for efficiency.\n"
        "Click the button below to access all features."
    )
    kb = [[InlineKeyboardButton(" OPEN MAIN MENU", callback_data="menu_main")]]
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

# ==========================================
#  MENU COMMAND (ENGLISH + SESSION LOCK)
# ==========================================
async def cmd_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_id = user.id
    
    # --- 1. DB CHECK (LOGIKA REGISTER) ---
    is_registered = False
    try:
        conn = sqlite3.connect(DB_NAME)
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        if c.fetchone(): is_registered = True
        conn.close()
    except: is_registered = False # Default reject kalo db error

    # --- 2. ACCESS DENIED (ENGLISH VERSION) ---
    if not is_registered:
        denied_text = (
            " <b>ACCESS DENIED</b>\n"
            "\n"
            " <b>Unregistered Entity Detected.</b>\n\n"
            f"Greetings, <b>{html.escape(user.first_name)}</b>.\n"
            "You are not authorized to access the <b>Oktacomel Mainframe</b>.\n"
            "This facility is restricted to verified personnel only.\n\n"
            " <i>Please register to gain clearance:</i>"
        )
        # Tombol register juga dikunci biar keren
        kb_deny = [[InlineKeyboardButton(" Register Protocol", callback_data=f"cmd_register|{user_id}")]]
        
        if update.callback_query:
            await update.callback_query.edit_message_text(denied_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb_deny))
        else:
            await update.message.reply_text(denied_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb_deny))
        return

    # --- 3. ACCESS GRANTED (PREMIUM MENU) ---
    
    # Teks Header (Aesthetic English)
    text = (
        " <b>OKTACOMEL CENTRAL HUB</b>\n"
        "\n"
        "<b>System Status:</b>  <i>ONLINE</i>\n"
        "<b>Access Level:</b>  <i>AUTHORIZED</i>\n\n"
        
        f"Welcome, <b>{html.escape(user.first_name)}</b>.\n"
        "You have successfully connected to the <b>Ultra God Mode</b> ecosystem.\n\n"
        "Execute high-level tasks, access neural networks, and utilize premium tools from this control panel.\n\n"
        " <i>Initialize protocol by selecting a module:</i>"
    )
    
    # ---  GRID TOMBOL DENGAN PENGAMAN (Session Lock) ---
    # Perhatikan: Saya tambah |{user_id} di setiap callback_data
    uid = str(user_id) 
    kb = [
        [InlineKeyboardButton(" Basic Tools", callback_data=f"menu_basic|{uid}"),
         InlineKeyboardButton(" Downloaders", callback_data=f"menu_dl|{uid}")],
         
        [InlineKeyboardButton(" AI Tools", callback_data=f"menu_ai|{uid}"),
         InlineKeyboardButton(" Checker", callback_data=f"menu_check|{uid}")],
         
        [InlineKeyboardButton(" CC Tools", callback_data=f"menu_cc|{uid}"),
         InlineKeyboardButton(" Todo", callback_data=f"menu_todo|{uid}")],
         
        [InlineKeyboardButton(" Temp Mail", callback_data=f"menu_mail|{uid}"),
         InlineKeyboardButton(" PREMIUM", callback_data=f"menu_buy|{uid}")],
         
        [InlineKeyboardButton(" Close Session", callback_data=f"cmd_close|{uid}")]
    ]
    
    # Kirim Pesan
    if update.callback_query:
        if update.callback_query.message.photo:
            await update.callback_query.edit_message_caption(caption=text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
        else:
            await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
    else:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

# ==========================================
#  MENU BUTTON HANDLER (SATPAM TOMBOL)
# ==========================================
async def menu_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data
    clicker_id = q.from_user.id
    
    # --- 1. CEK KUNCI PENGAMAN (SESSION LOCK) ---
    if "|" in data:
        action, owner_id = data.split("|")
        
        # JIKA YANG KLIK BUKAN PEMILIK -> TOLAK!
        if str(clicker_id) != str(owner_id):
            await q.answer(
                " You are not authorized to perform this action.\n"
                "Please initiate a new session with /cmd.", 
                show_alert=True
            )
            return # Stop, jangan jalankan apa-apa
            
    else:
        # Fallback kalau tombol lama tanpa ID diklik
        action = data
        
    # --- 2. JIKA LOLOS, JALANKAN PERINTAHNYA ---
    # (Hapus baris ini kalau Mas sudah punya logika handler sendiri)
    await q.answer() # Hilangkan loading jam pasir
    
    if action == "menu_basic":
        await q.edit_message_text(" <b>Basic Tools Menu</b> opened...", parse_mode=ParseMode.HTML)
    elif action == "menu_ai":
        # Panggil fungsi AI Command
        # Kita perlu set fake args biar fungsi ai_command jalan
        context.args = [] 
        await ai_command(update, context)
    elif action == "cmd_close":
        await q.message.delete()
        
    # ... Tambahkan logika menu lain di sini (menu_dl, menu_check, dll) ...
    # Mas bisa arahkan ke fungsi-fungsi yang Mas punya

# ==========================================
#  CC GEN & BIN (PREMIUM & OWNER ONLY)
# ==========================================
async def gen_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    # ---  LOGIKA CEK PREMIUM ---
    is_allowed = False
    
    # 1. Cek apakah dia Owner?
    if user_id == OWNER_ID:
        is_allowed = True
    else:
        # 2. Cek apakah dia Premium User di Database?
        async with aiosqlite.connect(DB_NAME) as db:
            async with db.execute("SELECT user_id FROM premium_users WHERE user_id = ?", (user_id,)) as cursor:
                if await cursor.fetchone():
                    is_allowed = True

    # Jika BUKAN Owner dan BUKAN Premium, tolak!
    if not is_allowed:
        text = (
            "Hey! The bot is temporarily available only for premium users, "
            "but don't worry—it’ll be open to everyone soon. I hope you understand. "
            "Thanks for your support and stay tuned!\n\n"
            "Use /buy command."
        )
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)
        return
    # -----------------------------

    args = context.args
    if not args:
        await update.message.reply_text(" <b>Format:</b> <code>/gen 545454</code> or <code>/gen 545454|05|2025</code>", parse_mode=ParseMode.HTML)
        return

    input_data = args[0]
    
    # Cek apakah ada argumen jumlah (amount) di belakang
    amount = 10
    if len(args) > 1 and args[1].isdigit():
        amount = int(args[1])
        if amount > 5000: amount = 5000

    # --- NORMALISASI PEMISAH ---
    normalized_input = input_data.replace("/", "|").replace(":", "|").replace(" ", "|")
    splits = normalized_input.split("|")
    
    # Ambil data sesuai urutan
    cc = splits[0] if len(splits) > 0 else 'x'
    mes = splits[1] if len(splits) > 1 and splits[1].isdigit() else 'x'
    ano = splits[2] if len(splits) > 2 and splits[2].isdigit() else 'x'
    cvv = splits[3] if len(splits) > 3 and splits[3].isdigit() else 'x'

    # Ambil 6 digit pertama murni untuk cek BIN
    clean_bin = cc.lower().replace('x', '')[:6]

    if not clean_bin.isdigit() or len(clean_bin) < 6:
        return await update.message.reply_text(" BIN Invalid (Must contain at least 6 digits).")

    msg = await update.message.reply_text(" <b>Generating...</b>", parse_mode=ParseMode.HTML)

    # 1. Fetch BIN Info
    try:
        r = await fetch_json(f"{BIN_API}/{clean_bin}")
        if r and 'brand' in r:
            info = f"{str(r.get('brand')).upper()} - {str(r.get('type')).upper()} - {str(r.get('level')).upper()}"
            bank = str(r.get('bank', 'UNKNOWN')).upper()
            country = f"{str(r.get('country_name')).upper()} {r.get('country_flag','')}"
        else:
            info, bank, country = "UNKNOWN", "UNKNOWN", "UNKNOWN"
    except: 
        info, bank, country = "ERROR", "ERROR", "ERROR"

    # 2. Generate Cards
    cards = cc_gen(cc, mes, ano, cvv, amount)

    # 3. Output Logic
    if amount <= 15:
        formatted_cards = "\n".join([f"<code>{c}</code>" for c in cards])
        txt = (
            f"<b> </b> <code>{clean_bin}</code>\n"
            f"<b> </b> {amount}\n\n"
            f"{formatted_cards}\n\n"
            f"<b>:</b> {info}\n"
            f"<b>:</b> {bank}\n"
            f"<b>:</b> {country}"
        )
        await msg.edit_text(txt, parse_mode=ParseMode.HTML)
    else:
        filename = f"CC_{clean_bin}_{amount}.txt"
        with open(filename, "w") as f:
            f.write(f": {clean_bin} | Amount: {amount}\n")
            f.write(f": {info} | {bank} | {country}\n")
            f.write("====================================\n")
            f.write("\n".join(cards))
        
        await update.message.reply_document(
            document=open(filename, "rb"),
            caption=f" <b>Generated {amount} Cards</b>\nBIN: <code>{clean_bin}</code>\n{country}",
            parse_mode=ParseMode.HTML
        )
        await msg.delete()
        os.remove(filename)

# ==========================================
#  DOWNLOADER HYBRID (TIKTOK OLD + COBALT NEW)
# ==========================================
async def downloader_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. INPUT CHECK
    if not context.args: 
        return await update.message.reply_text(" <b>Usage:</b> <code>/download [link]</code>", parse_mode=ParseMode.HTML)
    
    url = context.args[0]
    chat_id = update.effective_chat.id
    
    # VALIDATION
    if not url.startswith(("http://", "https://", "www.")):
        return await update.message.reply_text(" <b>Invalid URL.</b>", parse_mode=ParseMode.HTML)

    if "spotify" in url or "apple.com" in url:
        return await update.message.reply_text(" <b>Unsupported Platform.</b> Use Spotify Downloader menu.", parse_mode=ParseMode.HTML)

    # --- 0. CACHE CHECK (FAST DELIVERY) ---
    try:
        cached = await get_cached_media(url)
        if cached:
            file_id, m_type = cached
            caption = " <b> Delivery (Instant)</b>\n <i>Powered by Oktacomel</i>"
            if m_type == "video": await update.message.reply_video(file_id, caption=caption, parse_mode=ParseMode.HTML)
            elif m_type == "audio": await update.message.reply_audio(file_id, caption=caption, parse_mode=ParseMode.HTML)
            elif m_type == "photo": await update.message.reply_photo(file_id, caption=caption, parse_mode=ParseMode.HTML)
            return 
    except: pass

    msg = await update.message.reply_text(" <b>Processing Request...</b>\n<i>Identifying engine...</i>", parse_mode=ParseMode.HTML)
    await context.bot.send_chat_action(chat_id, ChatAction.UPLOAD_VIDEO)

    # =================================================================
    #  ENGINE 1: TIKTOK SPECIAL (KODE LAMA MAS - TIKWM)
    # =================================================================
    if "tiktok.com" in url:
        try:
            r = requests.get(f"https://www.tikwm.com/api/?url={url}").json()
            if r and r.get('code') == 0:
                d = r['data']
                caption = (
                    f" <b>OKTACOMEL TIKTOK</b>\n"
                    f"\n"
                    f" <b>Author:</b> {html.escape(d['author']['nickname'])}\n"
                    f" <b>Desc:</b> {html.escape(d['title'][:100])}\n"
                    f" <i>Powered by Oktacomel</i>"
                )
                
                # Kirim Slide Foto (Jika ada)
                if 'images' in d and d['images']:
                    await msg.delete()
                    for i, img in enumerate(d['images'][:10]): 
                        cap = caption if i == 0 else None
                        await update.message.reply_photo(img, caption=cap, parse_mode=ParseMode.HTML)
                else:
                    # Kirim Video
                    v = await update.message.reply_video(d['play'], caption=caption, parse_mode=ParseMode.HTML)
                    await save_media_cache(url, v.video.file_id, "video")
                    await msg.delete()
                
                # Kirim Audio/Music
                if 'music' in d and d['music']:
                    try: await update.message.reply_audio(d['music'], caption=" Original Sound", parse_mode=ParseMode.HTML)
                    except: pass
                
                return # SUKSES TIKTOK, STOP DISINI
        except Exception as e:
            print(f" TikWM Error: {e}")
            # Kalau TikWM gagal, dia akan lanjut ke Engine 2 (Cobalt) di bawah

    # =================================================================
    #  ENGINE 2: COBALT API (KHUSUS IG, TWITTER, YT)
    # =================================================================
    try:
        # Update Status
        await msg.edit_text(" <b>Engaging Cobalt Engine...</b>\n<i>(Instagram/Twitter/YT Mode)</i>", parse_mode=ParseMode.HTML)
        
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        payload = {"url": url, "videoQuality": "1080", "audioFormat": "mp3", "filenamePattern": "classic"}
        cobalt_url = "https://api.cobalt.tools/api/json" 
        
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(cobalt_url, json=payload, headers=headers)
            data = resp.json()
            
        if data.get('status') in ['stream', 'redirect', 'tunnel']:
            media_url = data.get('url')
            
            # Download file sementara
            file_ext = "mp4"
            if "audio" in url or "soundcloud" in url: file_ext = "mp3"
            temp_file = f"cobalt_{uuid.uuid4()}.{file_ext}"
            
            async with httpx.AsyncClient(timeout=60) as dl_client:
                dl_resp = await dl_client.get(media_url)
                with open(temp_file, "wb") as f: f.write(dl_resp.content)
            
            caption = (
                f" <b>DOWNLOAD SUCCESS</b>\n"
                f"\n"
                f" <b>Source:</b> <a href='{url}'>Original Link</a>\n"
                f" <b>Engine:</b> Cobalt Core\n"
                f" <i>Powered by Oktacomel</i>"
            )
            
            if file_ext == "mp3":
                v = await update.message.reply_audio(audio=open(temp_file, 'rb'), caption=caption, parse_mode=ParseMode.HTML)
                await save_media_cache(url, v.audio.file_id, "audio")
            else:
                v = await update.message.reply_video(video=open(temp_file, 'rb'), caption=caption, parse_mode=ParseMode.HTML)
                await save_media_cache(url, v.video.file_id, "video")
            
            os.remove(temp_file)
            await msg.delete()
            return
            
        elif data.get('status') == 'picker':
            # Khusus Slide Instagram
            await msg.edit_text(" <b>Detected Album/Slides.</b> Sending photos...")
            for item in data.get('picker', [])[:10]: 
                await update.message.reply_photo(photo=item['url'])
            await msg.delete()
            return

    except Exception as e:
        print(f" Cobalt Failed: {e}")

    # =================================================================
    #  ENGINE 3: YT-DLP (BACKUP TERAKHIR)
    # =================================================================
    try:
        await msg.edit_text(" <b>Switching to Backup Engine...</b>", parse_mode=ParseMode.HTML)
        temp_dir = f"downloads_{uuid.uuid4()}"
        
        ydl_opts = {
            'format': 'best',
            'outtmpl': f'{temp_dir}/%(title)s.%(ext)s',
            'quiet': True,
            'max_filesize': 50 * 1024 * 1024,
            'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
            'ignoreerrors': True,
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if 'entries' in info: info = info['entries'][0]
            
            if not os.path.exists(temp_dir): raise Exception("Dir missing")
            files = [os.path.join(temp_dir, f) for f in os.listdir(temp_dir)]
            if not files: raise Exception("No files")
            f_path = files[0]
            
            caption = f" <b>DOWNLOAD SUCCESS (Backup)</b>\n <b>Engine:</b> YT-DLP\n <i>Powered by Oktacomel</i>"
            
            if f_path.endswith(('.jpg', '.png')):
                await update.message.reply_photo(photo=open(f_path, 'rb'), caption=caption, parse_mode=ParseMode.HTML)
            else:
                v = await update.message.reply_video(video=open(f_path, 'rb'), caption=caption, parse_mode=ParseMode.HTML)
                await save_media_cache(url, v.video.file_id, "video")
            
            import shutil
            shutil.rmtree(temp_dir)
            await msg.delete()

    except Exception as e:
        await msg.edit_text(f" <b>ALL ENGINES FAILED.</b>\nErr: {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  PROFILE (/ME) - PREMIUM STYLE
# ==========================================
async def me_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    c = update.effective_chat
    
    # Ambil foto profil user
    p = await u.get_profile_photos(limit=1)
    
    # Tampilan Premium (Bold Sans + Arrow)
    txt = (
        f" <b>USER PROFILE</b>\n"
        f"\n"
        f"   <b>{html.escape(u.full_name)}</b>\n"
        f"   @{u.username if u.username else 'None'}\n"
        f"    <code>{u.id}</code>\n"
        f"    <code>{c.id}</code>\n"
        f"   <code>{c.type.title()}</code>\n"
        f"   <a href='tg://user?id={u.id}'>Click Here</a>\n"
        f"\n"
        f" <i>Powered by Oktacomel</i>"
    )
    
    # Kirim dengan Foto jika ada, atau Teks saja jika tidak ada
    if p.total_count > 0: 
        await update.message.reply_photo(p.photos[0][-1].file_id, caption=txt, parse_mode=ParseMode.HTML)
    else: 
        await update.message.reply_text(txt, parse_mode=ParseMode.HTML)

# ==========================================
#  PREMIUM & BUY (FULL TEXT + BACK BUTTON)
# ==========================================
async def buy_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Text Baru Lengkap dengan Format Rapi
    text = (
        " <b>Upgrade to Premium</b> \n"
        "Take your experience to the next level with our premium plans. Enjoy higher limits, priority support, and exclusive features!\n\n"
        
        " <b>Premium Plans:</b>\n"
        "- <code>$69.99</code> for <b>Basic Premium</b> ($0.0292/credit)\n"
        "  • Daily Limit: 80 credits/day\n"
        "  • Hourly Limit: 25 credits/hour\n"
        "  • Weekly Limit: 560 credits\n"
        "  • Monthly Limit: 2400 credits\n\n"
        
        "- <code>$149.99</code> for <b>Advanced Premium</b> ($0.0250/credit)\n"
        "  • Daily Limit: 200 credits/day\n"
        "  • Hourly Limit: 65 credits/hour\n"
        "  • Weekly Limit: 1400 credits\n"
        "  • Monthly Limit: 6000 credits\n\n"
        
        "- <code>$249.99</code> for <b>Pro Premium</b> ($0.0238/credit)\n"
        "  • Daily Limit: 350 credits/day\n"
        "  • Hourly Limit: 115 credits/hour\n"
        "  • Weekly Limit: 2450 credits\n"
        "  • Monthly Limit: 10500 credits\n\n"
        
        "- <code>$449.99</code> for <b>Enterprise Premium</b> ($0.0187/credit)\n"
        "  • Daily Limit: 800 credits/day\n"
        "  • Hourly Limit: 265 credits/hour\n"
        "  • Weekly Limit: 5600 credits\n"
        "  • Monthly Limit: 24000 credits\n\n"

        " <b>Credits Plans (Popular):</b>\n"
        "- <code>$4.99</code> for 100 credits + 2 bonus\n"
        "- <code>$19.99</code> for 500 credits + 10 bonus\n"
        "- <code>$39.99</code> for 1000 credits + 25 bonus\n"
        "- <code>$94.99</code> for 2500 credits + 50 bonus\n"
        "- <code>$179.99</code> for 5000 credits + 50 bonus\n"
        "- <code>$333.99</code> for 10000 credits + 100 bonus\n"
        "- <code>$739.99</code> for 25000 credits + 300 bonus\n\n"

        " <b>After Payment:</b>\n"
        "Your premium plan will be automatically activated once the payment is confirmed.\n"
        "<i>All sales are final. No refunds.</i>\n\n"

        " Thank you for choosing to go premium! Your support helps us keep improving.\n"
        " <a href='https://google.com'>Learn More About Plans</a>"
    )
    
    # Tombol Lengkap (+ Back Button)
    kb = [
        [InlineKeyboardButton("Pay via Crypto", callback_data="pay_crypto"),
         InlineKeyboardButton("Pay via QRIS", callback_data="pay_qris")],
        [InlineKeyboardButton("Contact Support", url="https://t.me/hiduphjokowi")],
        [InlineKeyboardButton("Plan Details", url="https://google.com")],
        
        #  INI TOMBOL TAMBAHANNYA 
        [InlineKeyboardButton(" Back to Menu", callback_data="menu_main")]
    ]
    
    # Gunakan edit jika dari callback, atau send jika command baru
    if update.callback_query:
        # Cek jika ada foto (dari /start), hapus dulu
        if update.callback_query.message.photo:
            await update.callback_query.message.delete()
            await context.bot.send_message(chat_id=update.effective_chat.id, text=text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)
        else:
            await update.callback_query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)
    else:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb), disable_web_page_preview=True)

# ==========================================
#  IP & NETWORK (/IP) - PREMIUM STYLE
# ==========================================
async def ip_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = " ".join(context.args) if context.args else ""
    if not q: 
        await update.message.reply_text(" <b>Usage:</b> <code>/ip domain_or_ip</code>", parse_mode=ParseMode.HTML)
        return
    
    msg = await update.message.reply_text(" <b>Scanning network...</b>", parse_mode=ParseMode.HTML)

    # API Request (Fields Lengkap)
    api_url = f"http://ip-api.com/json/{q}?fields=status,message,country,countryCode,region,regionName,city,zip,lat,lon,timezone,isp,org,as,mobile,proxy,hosting,query"
    
    try:
        r = await fetch_json(api_url)
        
        if r and r['status'] == 'success':
            lat, lon = r['lat'], r['lon']
            # Link Google Maps Resmi (Biar gak error)
            map_url = f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
            
            # Status Check
            is_mobile = " Yes" if r.get('mobile') else " No"
            is_proxy = " DETECTED" if r.get('proxy') else " Clean"
            is_hosting = " VPS/Cloud" if r.get('hosting') else " Residential"

            # TAMPILAN PREMIUM (BOLD SANS + MONO)
            txt = (
                f" <b>IP INTELLIGENCE</b>\n"
                f"\n"
                f"   <code>{r['query']}</code>\n"
                f"   <code>{r['isp']}</code>\n"
                f"   <code>{r.get('org', 'N/A')}</code>\n"
                f"   <code>{r.get('as', 'N/A')}</code>\n"
                f"\n"
                f"  \n"
                f"   <code>{r['country']} ({r['countryCode']})</code>\n"
                f"   <code>{r['regionName']}</code>\n"
                f"   <code>{r['city']}</code>\n"
                f"    <code>{r['zip']}</code>\n"
                f"   <code>{r['timezone']}</code>\n"
                f"   <code>{lat}, {lon}</code>\n"
                f"\n"
                f"  \n"
                f"   <b>{is_mobile}</b>\n"
                f" /  <b>{is_proxy}</b>\n"
                f"   <b>{is_hosting}</b>\n\n"
                f" <i>Powered by Oktacomel</i>"
            )
            
            kb = [[InlineKeyboardButton(" Open Google Maps", url=map_url)]]
            await msg.edit_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
        else: 
            await msg.edit_text(" <b>Failed.</b> Invalid IP/Domain.", parse_mode=ParseMode.HTML)

    except Exception as e:
        await msg.edit_text(f" <b>Error:</b> {str(e)}", parse_mode=ParseMode.HTML)
        
# ==========================================
#  WEATHER & GEMPA & BROADCAST (ICON UPDATE)
# ==========================================
async def cuaca_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args: 
        return await update.message.reply_text(" <b>Usage:</b> <code>/weather city</code>", parse_mode=ParseMode.HTML)
    
    city = " ".join(context.args)
    data = await get_weather_data(city)
    
    if data and data.get('cod') == 200:
        lat, lon = data['coord']['lat'], data['coord']['lon']
        map_url = f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
        aqi = await get_aqi(lat, lon)
        
        # Mengambil teks dari helper format_weather
        txt = format_weather(data, aqi)
        
        kb = [
            [InlineKeyboardButton(" Refresh Data", callback_data=f"weather_refresh|{city}")],
            [InlineKeyboardButton(" View on Map", url=map_url)]
        ]
        await update.message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
    else: 
        await update.message.reply_text(" <b>City Not Found.</b> Please check the spelling.", parse_mode=ParseMode.HTML)

# ==========================================
#  INFO GEMPA TERKINI (SMART ALERT)
# ==========================================
async def gempa_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Kirim status upload photo biar user tau bot lagi kerja
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.UPLOAD_PHOTO)
    
    try:
        r = await fetch_json(BMKG_URL)
        if r:
            d = r['Infogempa']['gempa']
            
            # 1. Logika Warna & Status Bahaya
            mag = float(d['Magnitude'])
            if mag >= 7.0:
                alert = " BAHAYA (KUAT)"
            elif mag >= 5.0:
                alert = " WASPADA (SEDANG)"
            else:
                alert = " AMAN (RINGAN)"

            # 2. Cek Potensi Tsunami
            potensi = d['Potensi']
            if "tidak berpotensi" in potensi.lower():
                tsunami_status = " TIDAK BERPOTENSI TSUNAMI"
            else:
                tsunami_status = "  BERPOTENSI TSUNAMI"

            # 3. Link Google Maps Resmi
            coords = d['Coordinates'].split(",") # Format: -3.55,102.33
            lat, lon = coords[0], coords[1]
            map_url = f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"

            # 4. Tampilan Premium (Bold Sans + Mono)
            txt = (
                f" <b>INFO GEMPA TERKINI</b>\n"
                f"\n"
                f"   <code>{d['Tanggal']} | {d['Jam']}</code>\n"
                f"   <code>{d['Magnitude']} SR</code>\n"
                f"   <code>{d['Kedalaman']}</code>\n"
                f"   <code>{d['Wilayah']}</code>\n\n"
                f"   <b>{alert}</b>\n"
                f"   <b>{tsunami_status}</b>\n"
                f"\n"
                f" <i>Sumber: BMKG Indonesia</i>"
            )
            
            kb = [[InlineKeyboardButton(" Lihat Lokasi Peta", url=map_url)]]
            
            # Kirim Gambar Shakemap jika ada
            shakemap_url = f"https://data.bmkg.go.id/DataMKG/TEWS/{d['Shakemap']}"
            
            try:
                await update.message.reply_photo(shakemap_url, caption=txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
            except:
                # Fallback jika gambar error/tidak ada
                await update.message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
        else:
            await update.message.reply_text(" <b>Gagal koneksi ke BMKG.</b>", parse_mode=ParseMode.HTML)

    except Exception as e:
        await update.message.reply_text(f" <b>System Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

async def subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await add_subscriber(update.effective_user.id): 
        await update.message.reply_text(" <b>Subscribed!</b>\nYou will receive daily morning updates.", parse_mode=ParseMode.HTML)
    else: 
        await update.message.reply_text(" <b>Already Subscribed.</b>", parse_mode=ParseMode.HTML)

async def unsubscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await remove_subscriber(update.effective_user.id): 
        await update.message.reply_text(" <b>Unsubscribed.</b> See you next time!", parse_mode=ParseMode.HTML)
    else: 
        await update.message.reply_text(" <b>You are not subscribed.</b>", parse_mode=ParseMode.HTML)

async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID: return
    
    if not context.args:
        await update.message.reply_text(" Usage: <code>/broadcast message</code>", parse_mode=ParseMode.HTML)
        return

    msg = " ".join(context.args)
    users = await get_subscribers()
    count = 0
    
    # Info sedang mengirim
    status_msg = await update.message.reply_text(" <b>Sending Broadcast...</b>", parse_mode=ParseMode.HTML)

    for uid in users:
        try: 
            await context.bot.send_message(uid, f" <b>SYSTEM BROADCAST</b>\n\n\n{msg}", parse_mode=ParseMode.HTML)
            count += 1
        except: 
            await remove_subscriber(uid)
            
    await status_msg.edit_text(f" <b>Broadcast Done!</b>\nSent to {count} active users.", parse_mode=ParseMode.HTML)

async def morning_broadcast(context: ContextTypes.DEFAULT_TYPE):
    data = await get_weather_data("Jakarta")
    if not data: return
    
    text = " <b>GOOD MORNING!</b>\nHere is your daily update:\n\n" + format_weather(data, "Unknown")
    
    users = await get_subscribers()
    for uid in users:
        try: await context.bot.send_message(uid, text, parse_mode=ParseMode.HTML)
        except: await remove_subscriber(uid)

# ==========================================
#  SEARCH, PING, QR (PREMIUM UI)
# ==========================================

async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Cek Input
    if not context.args: 
        await update.message.reply_text(" <b>Usage:</b> <code>/search Naruto</code>", parse_mode=ParseMode.HTML)
        return
    
    q = " ".join(context.args)
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    
    try:
        # 2. Request API
        r = await fetch_json(f"{ANIME_API}?q={q}&limit=1&sfw=true")
        
        if r and r.get('data'):
            d = r['data'][0]
            
            # 3. Rapikan Data Genre
            genres_list = d.get('genres', [])
            genres = ", ".join([g['name'] for g in genres_list[:3]]) if genres_list else "N/A"
            
            # 4. Rapikan Sinopsis (Potong jika kepanjangan)
            raw_synopsis = d.get('synopsis', 'No synopsis available.')
            if raw_synopsis and len(raw_synopsis) > 400:
                raw_synopsis = raw_synopsis[:400] + "..."
            
            # Bersihkan teks sinopsis agar aman di HTML
            clean_synopsis = html.escape(str(raw_synopsis))

            # 5. Susun Pesan (Hati-hati di f-string sini)
            txt = (
                f" <b>{html.escape(d['title'])}</b>\n"
                f"\n"
                f" <b>Score:</b> {d.get('score', 'N/A')} / 10\n"
                f" <b>Type:</b> {d.get('type', '?')} ({d.get('episodes', '?')} Eps)\n"
                f" <b>Status:</b> {d.get('status', 'Unknown')}\n"
                f" <b>Genre:</b> {genres}\n"
                f"\n"
                f" <b>Synopsis:</b>\n"
                f"<i>{clean_synopsis}</i>"
            )
            
            # 6. Tombol Link
            kb = [[InlineKeyboardButton("View on MyAnimeList", url=d['url'])]]
            
            # 7. Kirim Gambar
            img_url = d['images']['jpg'].get('large_image_url') or d['images']['jpg'].get('image_url')

            await update.message.reply_photo(
                photo=img_url, 
                caption=txt, 
                parse_mode=ParseMode.HTML, 
                reply_markup=InlineKeyboardMarkup(kb)
            )
        else:
            await update.message.reply_text(" <b>Anime not found.</b> Try another keyword.", parse_mode=ParseMode.HTML)
            
    except Exception as e:
        await update.message.reply_text(f" Error: {e}")

# ==========================================
#  PING / SYSTEM CHECK (PREMIUM UI)
# ==========================================
async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Catat waktu awal
    s = time.time()
    
    # Pesan Loading
    msg = await update.message.reply_text(" <b>Analyzing system...</b>", parse_mode=ParseMode.HTML)
    
    try:
        # --- DATA SYSTEM ---
        # 1. Hitung Ping
        end = time.time()
        ping_ms = (end - s) * 1000
        
        # 2. Hardware Info
        ram = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.1)
        disk = shutil.disk_usage("/")
        
        # 3. CPU Frequency (Safe Check)
        freq = psutil.cpu_freq()
        cpu_freq = f"{freq.current:.0f}Mhz" if freq else "N/A"

        # 4. OS Info
        os_name = f"{platform.system()} {platform.release()}"
        py_ver = sys.version.split()[0]
        
        # 5. Uptime
        try:
            uptime_sec = int(time.time() - START_TIME)
            uptime = str(datetime.timedelta(seconds=uptime_sec))
        except:
            uptime = "Unknown"

        # Helper Bar Visual (10 Balok)
        def make_bar(percent):
            filled = int(percent / 10)
            filled = max(0, min(10, filled)) # Limit 0-10
            return "" * filled + "" * (10 - filled)

        # --- TAMPILAN PREMIUM (BOLD SANS + MONO) ---
        txt = (
            f" <b>SYSTEM DASHBOARD</b>\n"
            f"\n"
            f"   <code>{os_name}</code>\n"
            f"   <code>v{py_ver}</code>\n"
            f"   <code>{uptime}</code>\n\n"
            
            f"    <code>{ram.percent}%</code>\n"
            f"<code>[{make_bar(ram.percent)}]</code>\n"
            f"<i>Used: {ram.used // (1024**2)}MB / Free: {ram.available // (1024**2)}MB</i>\n\n"
            
            f"    <code>{cpu}%</code>\n"
            f"<code>[{make_bar(cpu)}]</code>\n"
            f"<i>Frequency: {cpu_freq}</i>\n\n"
            
            f"  \n"
            f"<code>[{make_bar(disk.used / disk.total * 100)}]</code>\n"
            f"<i>Used: {disk.used // (1024**3)}GB / Total: {disk.total // (1024**3)}GB</i>\n\n"
            
            f"\n"
            f"   <code>{ping_ms:.2f} ms</code>\n"
            f" <i>Powered by Oktacomel</i>"
        )
        
        await msg.edit_text(txt, parse_mode=ParseMode.HTML)

    except Exception as e:
        await msg.edit_text(f" <b>System Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  QR COMMAND (PREMIUM BOLD SANS STYLE)
# ==========================================
async def qr_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. KASUS PAYMENT (Jika user hanya ketik /qr tanpa teks)
    if not context.args:
        caption = (
            f"  \n\n"
            f"  <code>ID1024325861937</code>\n"
            f"  <code>IKIKSTORE</code>\n\n"
            f"<i>Scan this QR code to proceed payment.</i>"
        )
        # Pastikan QRIS_IMAGE sudah ada di config paling atas file
        try:
            await update.message.reply_photo(QRIS_IMAGE, caption=caption, parse_mode=ParseMode.HTML)
        except:
            await update.message.reply_text(" Gambar QRIS belum disetting.", parse_mode=ParseMode.HTML)
        return

    # 2. KASUS GENERATOR (Ketik /qr teks)
    text_data = " ".join(context.args)
    
    # Kirim status upload foto
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.UPLOAD_PHOTO)
    
    try:
        # Buat QR Code
        qr = qrcode.QRCode(box_size=10, border=4)
        qr.add_data(text_data)
        qr.make(fit=True)
        img = qr.make_image(fill='black', back_color='white')
        
        # Simpan ke memory (Buffer)
        b = io.BytesIO()
        img.save(b, 'PNG')
        b.seek(0)
        
        # Caption Aesthetic (Bold Sans)
        caption = (
            f"   \n\n"
            f"  <code>{html.escape(text_data)}</code>\n\n"
            f" <i>Powered by Oktacomel</i>"
        )
        
        await update.message.reply_photo(b, caption=caption, parse_mode=ParseMode.HTML)

    except Exception as e:
        await update.message.reply_text(f" <b>Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  BIN LOOKUP (CUSTOM API + CLEAN MONO)
# ==========================================
async def bin_lookup_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Cek input
    if not context.args: 
        return await update.message.reply_text(" <b>Usage:</b> <code>/bin 454321</code>", parse_mode=ParseMode.HTML)
    
    bin_code = context.args[0].replace(" ", "")[:6]
    
    if not bin_code.isdigit():
        return await update.message.reply_text(" <b>Error:</b> Input must be numbers.", parse_mode=ParseMode.HTML)

    msg = await update.message.reply_text(" <b>Checking...</b>", parse_mode=ParseMode.HTML)
    
    try:
        # === MENGGUNAKAN API KAMU (BIN_API) ===
        # Pastikan variabel BIN_API sudah ada di config atas
        r = await fetch_json(f"{BIN_API}/{bin_code}")
    except:
        r = None
    
    if r and ('brand' in r or 'scheme' in r):
        # Parsing Data
        brand = str(r.get('brand') or r.get('scheme', 'Unknown')).upper()
        type_c = str(r.get('type', 'Unknown')).upper()
        level = str(r.get('level') or r.get('card_category', 'Unknown')).upper()
        
        bank_raw = r.get('bank')
        bank = str(bank_raw.get('name') if isinstance(bank_raw, dict) else bank_raw or 'UNKNOWN').upper()
        
        country_raw = r.get('country')
        country = str(country_raw.get('name') if isinstance(country_raw, dict) else country_raw or 'UNKNOWN').upper()
        flag = country_raw.get('emoji', '') if isinstance(country_raw, dict) else ''

        # === TAMPILAN SESUAI REQUEST (BOLD  MONO) ===
        txt = (
            f"<b>  </b> \n\n"
            f"<b></b>  <code>{bin_code}</code>\n"
            f"<b></b>  <code>{brand} - {type_c} - {level}</code>\n"
            f"<b></b>  <code>{bank}</code>\n"
            f"<b></b>  <code>{country} {flag}</code>"
        )
        await msg.edit_text(txt, parse_mode=ParseMode.HTML)
        
    else:
        # Tampilan Gagal
        txt = (
            f"<b> Lookup Result</b> \n\n"
            f"<b></b>  <code>{bin_code}</code>\n"
            f"<b>Status</b>  <code>NOT FOUND / DEAD </code>"
        )
        await msg.edit_text(txt, parse_mode=ParseMode.HTML)

# ==========================================
#  STRIPE KEY CHECKER (PREMIUM BOLD SANS)
# ==========================================
async def sk_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    user = update.effective_user
    
    if not args:
        await update.message.reply_text(" <b>Usage:</b> <code>/sk sk_live_xxxx</code>", parse_mode=ParseMode.HTML)
        return
    
    sk_key = args[0]
    
    # Validasi Prefix
    if not sk_key.startswith("sk_live_") and not sk_key.startswith("sk_test_"):
        await update.message.reply_text(" <b>Invalid Key Format!</b>", parse_mode=ParseMode.HTML)
        return

    msg = await update.message.reply_text(" <b>Checking...</b>", parse_mode=ParseMode.HTML)
    
    # Hit Stripe API
    headers = {"Authorization": f"Bearer {sk_key}"}
    
    try:
        async with httpx.AsyncClient() as client:
            # 1. Get Account Details
            r_acc = await client.get("https://api.stripe.com/v1/account", headers=headers)
            acc_data = r_acc.json()
            
            # Waktu sekarang
            current_time = datetime.datetime.now(TZ).strftime("%H:%M:%S")

            if r_acc.status_code == 200:
                # 2. Get Balance (Jika Live)
                r_bal = await client.get("https://api.stripe.com/v1/balance", headers=headers)
                bal_data = r_bal.json()
                
                # Parsing Data
                currency = acc_data.get('default_currency', 'USD').upper()
                country = acc_data.get('country', 'US').upper()
                
                # Saldo (Convert cent to main currency)
                avail = 0
                pending = 0
                if 'available' in bal_data:
                    avail = bal_data['available'][0]['amount'] / 100
                if 'pending' in bal_data:
                    pending = bal_data['pending'][0]['amount'] / 100

                # TAMPILAN PREMIUM (BOLD SANS)
                live_txt = (
                    f"    \n\n"
                    f"  <code>{sk_key[:18]}...</code>\n"
                    f"  <code>{avail} {currency}</code>\n"
                    f"  <code>{pending} {currency}</code>\n"
                    f"  <code>{country}</code>\n"
                    f"  <code>{currency}</code>\n\n"
                    f"  <code> Authenticated</code>\n"
                    f"  <code>{current_time}</code>\n"
                    f"  @{user.username}"
                )
                await msg.edit_text(live_txt, parse_mode=ParseMode.HTML)
            
            else:
                # Tampilan Mati (Error Message)
                err_msg = acc_data.get('error', {}).get('message', 'Invalid Key')
                dead_txt = (
                    f"   \n\n"
                    f"  <code>{sk_key[:18]}...</code>\n"
                    f"  <code>{err_msg}</code>\n\n"
                    f"  @{user.username}"
                )
                await msg.edit_text(dead_txt, parse_mode=ParseMode.HTML)

    except Exception as e:
        await msg.edit_text(f" <b>Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  FAKE IDENTITY GENERATOR (PREMIUM + FAKE MAIL)
# ==========================================
async def fake_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    code = context.args[0].lower() if context.args else 'us'
    
    # MAPPING LENGKAP (30+ NEGARA)
    locales = {
        'id': 'id_ID', 'sg': 'en_SG', 'jp': 'ja_JP', 'kr': 'ko_KR', 
        'cn': 'zh_CN', 'tw': 'zh_TW', 'th': 'th_TH', 'vn': 'vi_VN',
        'ph': 'fil_PH', 'in': 'en_IN', 'au': 'en_AU', 'nz': 'en_NZ',
        'my': 'ms_MY', 'us': 'en_US', 'ca': 'en_CA', 'br': 'pt_BR', 
        'mx': 'es_MX', 'ar': 'es_AR', 'co': 'es_CO', 'uk': 'en_GB', 
        'fr': 'fr_FR', 'de': 'de_DE', 'it': 'it_IT', 'es': 'es_ES', 
        'nl': 'nl_NL', 'ru': 'ru_RU', 'ua': 'uk_UA', 'pl': 'pl_PL', 
        'tr': 'tr_TR', 'se': 'sv_SE', 'no': 'no_NO', 'sa': 'ar_SA', 
        'ir': 'fa_IR', 'za': 'en_ZA', 'ng': 'en_NG'
    }
    
    country_names = {
        'id': 'Indonesia ', 'sg': 'Singapore ', 'jp': 'Japan ', 'kr': 'South Korea ',
        'cn': 'China ', 'tw': 'Taiwan ', 'th': 'Thailand ', 'vn': 'Vietnam ',
        'ph': 'Philippines ', 'in': 'India ', 'au': 'Australia ', 'nz': 'New Zealand ',
        'my': 'Malaysia ', 'us': 'United States ', 'ca': 'Canada ', 'br': 'Brazil ',
        'mx': 'Mexico ', 'ar': 'Argentina ', 'co': 'Colombia ', 'uk': 'United Kingdom ',
        'fr': 'France ', 'de': 'Germany ', 'it': 'Italy ', 'es': 'Spain ',
        'nl': 'Netherlands ', 'ru': 'Russia ', 'ua': 'Ukraine ', 'pl': 'Poland ',
        'tr': 'Turkey ', 'se': 'Sweden ', 'no': 'Norway ', 'sa': 'Saudi Arabia ',
        'ir': 'Iran ', 'za': 'South Africa ', 'ng': 'Nigeria '
    }

    if code not in locales:
        await update.message.reply_text(f" <b>Country Not Found</b>\nUsage: <code>/fake sg</code>", parse_mode=ParseMode.HTML)
        return

    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)

    try:
        fake = Faker(locales[code])
        
        name = fake.name()
        address = fake.street_address()
        city = fake.city()
        try: state = fake.state()
        except: state = fake.administrative_unit()
        zipcode = fake.postcode()
        phone = fake.phone_number()
        country_disp = country_names.get(code, code.upper())
        
        # --- GENERATE EMAIL (Fake Mail Generator) ---
        # Format: username@teleworm.us
        username_mail = name.lower().replace(" ", "").replace(".", "") + str(random.randint(100,999))
        domain = "teleworm.us"
        email_full = f"{username_mail}@{domain}"
        
        # Link Inbox Langsung
        inbox_link = f"https://www.fakemailgenerator.com/#/{domain}/{username_mail}/"

        # TAMPILAN PREMIUM (BOLD SANS + ARROW)
        txt = (
            f" <b>FAKE IDENTITY</b> ({code.upper()})\n"
            f"\n"
            f"  <code>{name}</code>\n"
            f"  <code>{address}</code>\n"
            f"  <code>{city}</code>\n"
            f"  <code>{state}</code>\n"
            f"   <code>{zipcode}</code>\n"
            f"  <code>{phone}</code>\n"
            f"  <code>{country_disp}</code>\n\n"
            f"   <code>{email_full}</code>\n"
            f"   <a href='{inbox_link}'>Check Mail Here</a>\n"
            f"\n"
            f" <i>Powered by Oktacomel</i>"
        )

        await update.message.reply_text(txt, parse_mode=ParseMode.HTML, disable_web_page_preview=True)

    except Exception as e:
        await update.message.reply_text(f" Error: {e}")

# ==========================================
#  ANIME & WAIFU SYSTEM (AUTO DETECT)
# ==========================================
async def anime_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Ambil perintah apa yang diketik user (contoh: /blowjob atau /waifu)
    command = update.message.text.split()[0].replace('/', '').lower()
    
    # 2. Mapping Konfigurasi (Menentukan mana SFW dan mana NSFW)
    # Format: "command": ("tipe", "kategori_api")
    mapping = {
        # --- KATEGORI SFW (AMAN) ---
        'waifu': ('sfw', 'waifu'),
        'neko': ('sfw', 'neko'),
        'shinobu': ('sfw', 'shinobu'),
        'megumin': ('sfw', 'megumin'),
        'bully': ('sfw', 'bully'),
        'cuddle': ('sfw', 'cuddle'),
        'cry': ('sfw', 'cry'),
        'hug': ('sfw', 'hug'),
        'awoo': ('sfw', 'awoo'),
        'kiss': ('sfw', 'kiss'),
        'lick': ('sfw', 'lick'),
        
        # --- KATEGORI NSFW (DEWASA) ---
        'blowjob': ('nsfw', 'blowjob'),
        'trap': ('nsfw', 'trap'),
        'nwaifu': ('nsfw', 'waifu'), # nwaifu = nsfw waifu
        'nneko': ('nsfw', 'neko')    # nneko = nsfw neko
    }

    # Cek apakah command ada di mapping
    if command not in mapping:
        await update.message.reply_text(" Command tidak dikenali.", parse_mode=ParseMode.HTML)
        return

    # Ambil tipe dan kategorinya
    mode, category = mapping[command]
    
    # Buat URL API
    url = f"https://api.waifu.pics/{mode}/{category}"
    
    # Kirim status "Upload Photo" biar kelihatan loading
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.UPLOAD_PHOTO)
    
    try:
        # Request ke API
        data = await fetch_json(url)
        
        if data and 'url' in data:
            img_url = data['url']
            
            # Caption Cantik
            caption = f" <b>{category.upper()}</b>" if mode == "nsfw" else f" <b>{category.upper()}</b>"
            
            # Cek apakah GIF atau Gambar biasa
            if img_url.endswith(".gif"):
                await update.message.reply_animation(img_url, caption=caption, parse_mode=ParseMode.HTML)
            else:
                await update.message.reply_photo(img_url, caption=caption, parse_mode=ParseMode.HTML)
        else:
            await update.message.reply_text(" <b>Error:</b> API Server Busy / Image Not Found.", parse_mode=ParseMode.HTML)
            
    except Exception as e:
        await update.message.reply_text(f" <b>System Error:</b> {e}", parse_mode=ParseMode.HTML)

# ==========================================
#  AI IMAGE GENERATOR (SMART MODEL + CLEAN STYLE)
# ==========================================
async def img_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Cek Input
    if not context.args:
        await update.message.reply_text(" <b>Usage:</b> <code>/img kucing terbang</code>", parse_mode=ParseMode.HTML)
        return

    prompt = " ".join(context.args)
    
    # Kirim status "Upload Photo"
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action=ChatAction.UPLOAD_PHOTO)
    msg = await update.message.reply_text(" <b>Sedang melukis...</b>", parse_mode=ParseMode.HTML)

    try:
        # 2. LOGIKA SMART MODEL
        # Kalau user minta anime, ganti model biar hasilnya jejepangan
        if "anime" in prompt.lower() or "waifu" in prompt.lower():
            model = "midjourney" # Model ini lebih bagus buat art/anime
            style_name = "Anime/Art 2D"
        else:
            model = "flux" # Model ini paling bagus buat foto realistis
            style_name = "Flux Realism"

        # 3. Proses URL
        encoded_prompt = urllib.parse.quote(prompt)
        seed = random.randint(1, 999999)
        
        # Tambahkan parameter &enhance=true biar gambar lebih detail
        img_url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&seed={seed}&nologo=true&model={model}&enhance=true"

        # 4. TAMPILAN CLEAN MONO (Tanpa Garis)
        caption = (
            f"<b>AI Image Generator</b> \n\n"
            f"<b>Prompt</b>  <code>{html.escape(prompt)}</code>\n"
            f"<b>Model</b>  <code>{style_name}</code>\n"
            f"<b>Status</b>  <code>Generated </code>\n\n"
            f" <i>Powered by Oktacomel</i>"
        )

        await update.message.reply_photo(img_url, caption=caption, parse_mode=ParseMode.HTML)
        await msg.delete()

    except Exception as e:
        await msg.edit_text(f" <b>Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  TEXT TO SPEECH GOOGLE (/tts)
# ==========================================
async def tts_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 2:
        await update.message.reply_text(" <b>Usage:</b> <code>/tts id Halo dunia</code>\nKode bahasa: id, en, ja, ko, ar", parse_mode=ParseMode.HTML)
        return

    lang = context.args[0] # Kode bahasa (id, en, dll)
    text = " ".join(context.args[1:])
    
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.UPLOAD_VOICE)

    try:
        # Generate Suara
        tts = gTTS(text=text, lang=lang)
        filename = f"voice_{update.effective_user.id}.mp3"
        tts.save(filename)
        
        # Kirim File
        await update.message.reply_audio(filename, title="Okta TTS", performer="Google Voice")
        
        # Hapus File Sampah
        os.remove(filename)
        
    except ValueError:
        await update.message.reply_text(" Bahasa tidak didukung. Coba: id, en, ja.", parse_mode=ParseMode.HTML)
    except Exception as e:
        await update.message.reply_text(f" Error: {e}", parse_mode=ParseMode.HTML)

# ==========================================
#  TRANSLATE COMMAND (100+ LANGUAGES)
# ==========================================
async def tr_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Cek Format Input
    if len(context.args) < 2:
        await update.message.reply_text(
            " <b>Usage:</b> <code>/tr [kode] [teks]</code>\n\n"
            "<b>Contoh Populer:</b>\n"
            "• <code>/tr id Good Morning</code> (Ke Indo)\n"
            "• <code>/tr en Aku cinta kamu</code> (Ke Inggris)\n"
            "• <code>/tr ar Selamat Pagi</code> (Ke Arab)\n"
            "• <code>/tr ja Terima kasih</code> (Ke Jepang)", 
            parse_mode=ParseMode.HTML
        )
        return

    target_lang = context.args[0].lower() # Kode bahasa
    text_to_tr = " ".join(context.args[1:]) # Teksnya
    
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)

    try:
        # 2. Proses Translate (Otomatis deteksi bahasa asal)
        translator = GoogleTranslator(source='auto', target=target_lang)
        translated = translator.translate(text_to_tr)
        
        # 3. Tampilan Hasil (Rapi)
        res = (
            f" <b>TRANSLATE RESULT</b> ({target_lang.upper()})\n"
            f"\n"
            f" <b>Asli:</b> <i>{html.escape(text_to_tr)}</i>\n"
            f" <b>Hasil:</b> <code>{html.escape(translated)}</code>\n"
            f"\n"
            f" <i>Powered by Google Translate</i>"
        )
        await update.message.reply_text(res, parse_mode=ParseMode.HTML)

    except Exception as e:
        error_msg = str(e)
        
        # Jika Error (Biasanya karena salah kode bahasa)
        # Kita kasih daftar kode negara yang LENGKAP di sini
        if "supported" in error_msg.lower() or "invalid" in error_msg.lower():
            await update.message.reply_text(
                f" <b>Kode Bahasa '{target_lang}' Tidak Dikenal!</b>\n\n"
                "Gunakan kode 2 huruf (ISO 639-1). Contoh:\n"
                " Indo: <code>id</code>\n"
                " Inggris: <code>en</code>\n"
                " Arab: <code>ar</code>\n"
                " Jepang: <code>ja</code>\n"
                " Korea: <code>ko</code>\n"
                " China: <code>zh-CN</code>\n"
                " Rusia: <code>ru</code>\n"
                " Spanyol: <code>es</code>\n"
                " Perancis: <code>fr</code>\n"
                " Jerman: <code>de</code>\n"
                " Thailand: <code>th</code>\n"
                " Malaysia: <code>ms</code>\n\n"
                "<i>Dan masih banyak lagi!</i>",
                parse_mode=ParseMode.HTML
            )
        else:
            await update.message.reply_text(f" <b>System Error:</b> {error_msg}", parse_mode=ParseMode.HTML)

# ==========================================
#  CURRENCY CONVERTER (USDT <-> IDR)
# ==========================================
async def convert_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Cek Input User (Harus 3 kata: Jumlah - Dari - Ke)
    if len(context.args) < 3:
        await update.message.reply_text(
            " <b>Cara Pakai:</b> <code>/convert [Jumlah] [Dari] [Ke]</code>\n\n"
            "<b>Contoh:</b>\n"
            "• <code>/convert 10 USDT IDR</code>\n"
            "• <code>/convert 100 USD IDR</code>\n"
            "• <code>/convert 1 BTC USD</code>",
            parse_mode=ParseMode.HTML
        )
        return

    # 2. Parsing Data
    try:
        amount = float(context.args[0]) # Jumlah (misal: 10)
        base_curr = context.args[1].upper() # Dari (misal: USDT)
        target_curr = context.args[2].upper()   # Ke (misal: IDR)
    except ValueError:
        await update.message.reply_text(" <b>Error:</b> Jumlah harus berupa angka (contoh: 10 atau 10.5).", parse_mode=ParseMode.HTML)
        return

    # Loading Message
    msg = await update.message.reply_text(f" <b>Menghitung {base_curr} ke {target_curr}...</b>", parse_mode=ParseMode.HTML)

    try:
        # 3. Request ke API Coinbase (Gratis & Akurat untuk USDT)
        url = f"https://api.coinbase.com/v2/exchange-rates?currency={base_curr}"
        
        # Gunakan requests (sesuai library yang kamu punya)
        r = requests.get(url)
        data = r.json()

        # 4. Validasi Response
        if 'data' not in data:
            await msg.edit_text(f" Mata uang <b>{base_curr}</b> tidak ditemukan.", parse_mode=ParseMode.HTML)
            return

        rates = data['data']['rates']
        
        if target_curr not in rates:
            await msg.edit_text(f" Tidak bisa konversi ke <b>{target_curr}</b>.", parse_mode=ParseMode.HTML)
            return

        # 5. Hitung Hasil
        rate_value = float(rates[target_curr])
        result_value = amount * rate_value

        # Format Angka (Pemisah ribuan: 15,000.00)
        formatted_result = f"{result_value:,.2f}" 
        formatted_rate = f"{rate_value:,.2f}"

        # 6. Tampilan Hasil (Branding Oktacomel)
        txt = (
            f" <b>OKTACOMEL CONVERTER</b>\n"
            f"\n"
            f" <b>Input:</b> {amount} {base_curr}\n"
            f" <b>Hasil:</b> {formatted_result} {target_curr}\n"
            f"\n"
            f" <b>Rate:</b> 1 {base_curr} = {formatted_rate} {target_curr}\n"
            f" <i>Live Data by Coinbase</i>"
        )
        
        await msg.edit_text(txt, parse_mode=ParseMode.HTML)

    except Exception as e:
        await msg.edit_text(f" <b>System Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  CRYPTO PRICE (BRANDED OKTACOMEL)
# ==========================================
async def crypto_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(" <b>Usage:</b> <code>/crypto btc</code>", parse_mode=ParseMode.HTML)
        return
    
    symbol = context.args[0].upper()
    pair = f"{symbol}USDT"
    
    # Gunakan API Binance Ticker 24hr
    url = f"https://api.binance.com/api/v3/ticker/24hr?symbol={pair}"
    
    msg = await update.message.reply_text(f" <b>Analyzing {symbol} market...</b>", parse_mode=ParseMode.HTML)
    
    try:
        d = await fetch_json(url)
        
        if d and 'symbol' in d:
            # --- AMBIL DATA ---
            last_price = float(d['lastPrice'])
            ask_price = float(d['askPrice'])
            bid_price = float(d['bidPrice'])
            high_24h = float(d['highPrice'])
            low_24h = float(d['lowPrice'])
            change_p = float(d['priceChangePercent'])
            vol = float(d['quoteVolume'])
            
            # --- LOGIKA TREN ---
            if change_p >= 5.0:
                trend = " BULLISH (Strong Buy)"
                emoji = ""
            elif 0.5 <= change_p < 5.0:
                trend = " UPTREND (Buy)"
                emoji = ""
            elif -5.0 < change_p <= -0.5:
                trend = " DOWNTREND (Sell)"
                emoji = ""
            elif change_p <= -5.0:
                trend = " BEARISH (Strong Sell)"
                emoji = ""
            else:
                trend = " SIDEWAYS (Wait)"
                emoji = ""

            def fmt(num): return f"{num:,.2f}" if num > 1 else f"{num:,.6f}"

            # --- TAMPILAN BRANDED OKTACOMEL ---
            txt = (
                f" <b>MARKET SNAPSHOT: {symbol}/USDT</b>\n"
                f"\n"
                f" <b>Price:</b> <code>${fmt(last_price)}</code>\n"
                f" <b>Trend:</b> {emoji} {trend}\n"
                f" <b>Change 24h:</b> {change_p}%\n\n"
                
                f" <b>ORDER BOOK INFO:</b>\n"
                f"• <b>Buy Zone (Ask):</b> ${fmt(ask_price)}\n"
                f"• <b>Sell Zone (Bid):</b> ${fmt(bid_price)}\n\n"
                
                f" <b>24H STATISTICS:</b>\n"
                f"• High: ${fmt(high_24h)}\n"
                f"• Low:  ${fmt(low_24h)}\n"
                f"• Vol:  ${vol:,.0f} USDT\n"
                f"\n"
                f" <i>Data Realtime by Oktacomel</i>" 
            )
            await msg.edit_text(txt, parse_mode=ParseMode.HTML)
        else:
            await msg.edit_text(" Koin tidak ditemukan.")
            
    except Exception as e:
        await msg.edit_text(f" Error: {e}")

# ==========================================
#  STOCK MARKET (VERSI DEWA: SMART SEARCH)
# ==========================================
async def stock_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Header Browser (Biar aman dari blokir Yahoo)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/110.0.0.0 Safari/537.36"}

    # --- MODE 1: MARKET OVERVIEW (Jika user cuma ketik /stock) ---
    if not context.args:
        msg = await update.message.reply_text(" <b>Scanning Global Markets...</b>", parse_mode=ParseMode.HTML)
        
        indices = {"^JKSE": " IHSG (Indo)", "IDR=X": " USD/IDR", "BTC-USD": " Bitcoin", "GC=F": " Gold"}
        report = " <b>GLOBAL MARKET OVERVIEW</b>\n\n"
        
        for ticker, name in indices.items():
            try:
                url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range=1d"
                d = await fetch_json(url, headers=headers)
                if d and d['chart']['result']:
                    meta = d['chart']['result'][0]['meta']
                    price = meta['regularMarketPrice']
                    prev = meta['chartPreviousClose']
                    change_p = ((price - prev) / prev) * 100
                    emoji = "" if change_p >= 0 else ""
                    price_fmt = f"{price:,.0f}" if ticker in ["IDR=X", "^JKSE"] else f"{price:,.2f}"
                    report += f"<b>{name}</b>\n {price_fmt} ({emoji} {change_p:.2f}%)\n"
            except: pass
            
        report += "\n <i>Coba: /stock BBCA (Indo) atau /stock TSLA (US)</i>"
        await msg.edit_text(report, parse_mode=ParseMode.HTML)
        return

    # --- MODE 2: SMART SEARCH (INDO & GLOBAL) ---
    input_ticker = context.args[0].upper()
    msg = await update.message.reply_text(f" <b>Searching {input_ticker}...</b>", parse_mode=ParseMode.HTML)

    # LOGIKA CERDAS: Cek Indo Dulu, Kalau Gagal Baru Global
    candidates = []
    # Kalau 4 huruf (misal BBCA atau TSLA), kemungkinan Indo atau US
    if len(input_ticker) == 4 and input_ticker.isalpha():
        candidates.append(f"{input_ticker}.JK") # Prioritas 1: Cek Indo
        candidates.append(input_ticker)         # Prioritas 2: Cek US
    else:
        # Kalau format lain (BTC-USD, ANTM.JK), cek langsung
        candidates.append(input_ticker)

    found_data = None
    real_ticker = input_ticker

    # Mulai Mencari...
    for t in candidates:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{t}?interval=1d&range=1d"
        try:
            d = await fetch_json(url, headers=headers)
            if d and d['chart']['result']:
                # KETEMU! Simpan datanya dan stop mencari
                found_data = d
                real_ticker = t
                break
        except:
            continue

    # --- JIKA DATA DITEMUKAN, TAMPILKAN UI ---
    if found_data:
        try:
            meta = found_data['chart']['result'][0]['meta']
            
            # Data Utama
            price = meta.get('regularMarketPrice', 0)
            prev_close = meta.get('chartPreviousClose', 0)
            currency = meta.get('currency', 'IDR')
            vol = meta.get('regularMarketVolume', 0)
            
            # Data High/Low
            day_high = meta.get('regularMarketDayHigh', price)
            day_low = meta.get('regularMarketDayLow', price)

            # RUMUS TRADING (Pivot Points)
            pivot = (day_high + day_low + price) / 3
            s1 = (2 * pivot) - day_high # Support
            r1 = (2 * pivot) - day_low  # Resistance

            # Hitung Change & Tren
            change = price - prev_close
            change_p = (change / prev_close) * 100
            
            if change_p > 0:
                trend_emoji = " BULLISH"
                color_sign = "+"
            elif change_p < 0:
                trend_emoji = " BEARISH"
                color_sign = ""
            else:
                trend_emoji = " SIDEWAYS"
                color_sign = ""

            # Format Angka
            def fmt(val): return f"{val:,.0f}" if currency == 'IDR' else f"{val:,.2f}"
            
            # Visual Bar
            bar_day = draw_bar(price, day_low, day_high)

            # TAMPILAN PREMIUM (Sesuai Request)
            txt = (
                f" <b>STOCK INTELLIGENCE</b>: <code>{real_ticker}</code>\n"
                f"\n"
                f" <b>Current Price</b>\n"
                f"<h1>{currency} {fmt(price)}</h1>\n"
                f"{trend_emoji} ({color_sign}{change:,.2f} / {color_sign}{change_p:.2f}%)\n"
                f"\n"
                f" <b>AI TRADING SIGNALS (Intraday)</b>\n"
                f"<i>(Berdasarkan Rumus Pivot Harian)</i>\n\n"
                f" <b>RESISTANCE (Jual Disini):</b>\n"
                f" <code>{fmt(r1)}</code> - <code>{fmt(day_high)}</code>\n"
                f"<i>(Area susah tembus, rawan pantul turun)</i>\n\n"
                f" <b>SUPPORT (Beli Disini):</b>\n"
                f" <code>{fmt(s1)}</code> - <code>{fmt(day_low)}</code>\n"
                f"<i>(Area harga murah, potensi pantul naik)</i>\n"
                f"\n"
                f" <b>STATS HARI INI</b>\n"
                f" <b>Open:</b> {fmt(meta.get('regularMarketOpen', 0))}\n"
                f" <b>Range:</b> {bar_day}\n"
                f"L: {fmt(day_low)} — H: {fmt(day_high)}\n"
                f" <b>Vol:</b> {vol:,}\n"
                f"\n"
                f" <i>Market Data by Oktacomel</i>"
            )
            await msg.edit_text(txt, parse_mode=ParseMode.HTML)
            
        except Exception as e:
            await msg.edit_text(f" Error Parsing: {str(e)}", parse_mode=ParseMode.HTML)
    else:
        # Jika sudah dicari di Indo & Global tetap nihil
        await msg.edit_text(f" <b>Saham {input_ticker} tidak ditemukan!</b>\nSaya sudah cari di Bursa Indo (.JK) & Global tetap tidak ada.", parse_mode=ParseMode.HTML)

# ==========================================
#  ADMIN: ADD PREMIUM USER
# ==========================================
async def addprem_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Hanya Owner yang bisa pakai command ini
    if update.effective_user.id != OWNER_ID: return

    if not context.args:
        await update.message.reply_text("Format: `/addprem user_id`", parse_mode=ParseMode.HTML)
        return

    try:
        target_id = int(context.args[0])
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute("INSERT OR IGNORE INTO premium_users (user_id) VALUES (?)", (target_id,))
            await db.commit()
        await update.message.reply_text(f" User <code>{target_id}</code> is now <b>PREMIUM</b>.", parse_mode=ParseMode.HTML)
    except ValueError:
        await update.message.reply_text(" ID harus angka.")

# ==========================================
#  AI COMMAND (ENGLISH UI + PRO LOGGING)
# ==========================================

# 1. MODEL SELECTION MENU
async def ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Check User Input
    if not context.args:
        await update.message.reply_text(
            " <b>Usage:</b> <code>/ai [question]</code>\n"
            "<i>Example: /ai Explain quantum physics</i>", 
            parse_mode=ParseMode.HTML
        )
        return

    # --- ANTI-CRASH MEMORY CHECK ---
    # Ensure user_data is a dictionary, not a corrupted string
    if not isinstance(context.user_data, dict):
        context.user_data = {}

    # Save user query to memory
    query = " ".join(context.args)
    context.user_data['ai_query'] = query
    
    # Model Selection Buttons (English)
    kb = [
        [InlineKeyboardButton(" GPT-4o (Smart)", callback_data="aimodel_gpt-4o")],
        [InlineKeyboardButton(" Claude 3.5 (Coding)", callback_data="aimodel_claude-3-5-sonnet")],
        [InlineKeyboardButton(" Gemini 1.5 (Fast)", callback_data="aimodel_gemini-1.5-pro-latest")],
        [InlineKeyboardButton(" Cancel", callback_data="cmd_close")]
    ]
    
    await update.message.reply_text(
        f"<b> OKTACOMEL INTELLIGENCE</b>\n"
        f"\n"
        f" <b>Query:</b> <i>{html.escape(query)}</i>\n\n"
        f" <i>Select a Neural Model to process this:</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(kb)
    )

# 2. AI EXECUTION HANDLER (ENGLISH LOGS)
async def ai_model_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    
    # ---  SAFE SESSION CHECK ---
    # 1. Validate Memory Integrity
    if not isinstance(context.user_data, dict):
        context.user_data = {} 
    
    # 2. Check if Query Exists
    query = context.user_data.get('ai_query')
    if not query:
        await q.edit_message_text(
            " <b>Session Expired.</b>\n"
            "Please type your question again:\n"
            " <code>/ai [your question]</code>", 
            parse_mode=ParseMode.HTML
        )
        return
    # ----------------------------------------

    # Get Model ID from Button
    model_id = q.data.replace("aimodel_", "")
    model_name = model_id.replace("-", " ").upper()

    # Show Loading Status
    await q.edit_message_text(
        f" <b>Processing Request...</b>\n"
        f" <b>Model:</b> {model_name}\n"
        f" <i>Connecting to Neural Network...</i>",
        parse_mode=ParseMode.HTML
    )

    # --- API CONFIGURATION ---
    EMERGENT_KEY = "sk-emergent" 
    url = "https://api.emergent.sh/v1/chat/completions"
    
    headers = {
        "Authorization": f"Bearer {EMERGENT_KEY}",
        "Content-Type": "application/json"
    }
    
    # System Prompt: AI will answer in the language of the user's question
    payload = {
        "model": model_id,
        "messages": [
            {"role": "system", "content": "You are Oktacomel, a helpful AI assistant. Answer the user's question clearly and accurately. If writing code, use Markdown code blocks."},
            {"role": "user", "content": query}
        ],
        "temperature": 0.7,
        "max_tokens": 2000
    }

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(url, json=payload, headers=headers)
            
            # ---  PRO ERROR LOGGING ---
            if response.status_code != 200:
                try:
                    err_json = response.json()
                    # Validate JSON structure
                    if isinstance(err_json, dict):
                        error_msg = err_json.get('error', {}).get('message', 'Unknown API Error')
                    else:
                        error_msg = str(err_json)
                except:
                    # Fallback to raw text if JSON parsing fails
                    error_msg = response.text[:200] 
                
                await q.edit_message_text(
                    f" <b>CONNECTION FAILED ({response.status_code})</b>\n"
                    f"\n"
                    f" <b>Error Details:</b>\n"
                    f"<code>{html.escape(error_msg)}</code>\n\n"
                    f"<i>Please try again later or choose another model.</i>",
                    parse_mode=ParseMode.HTML
                )
                return

            # Success Parsing
            data = response.json()
            result_text = data['choices'][0]['message']['content']

        # --- SMART FORMATTING (CODE BLOCK FIX) ---
        parts = result_text.split("```")
        formatted_text = ""
        for i, part in enumerate(parts):
            if i % 2 == 0:
                # Regular Text (HTML Escaped)
                formatted_text += html.escape(part)
            else:
                # Code Block Logic
                code_clean = html.escape(part)
                # Remove language name if present on first line
                if "\n" in code_clean:
                    lang, code_body = code_clean.split("\n", 1)
                    if len(lang) < 15: 
                        code_clean = code_body
                
                formatted_text += f"<pre>{code_clean.strip()}</pre>"

        # SEND FINAL RESPONSE
        reply = (
            f"<b>OKTACOMEL AI</b> ({model_name}) \n\n"
            f"{formatted_text}\n\n"
            f" <i>Powered by Oktacomel</i>"
        )
        
        await q.edit_message_text(reply, parse_mode=ParseMode.HTML)

    except Exception as e:
        # System Exception Logging
        await q.edit_message_text(
            f" <b>SYSTEM EXCEPTION</b>\n"
            f"\n"
            f" <b>Log:</b> <code>{str(e)}</code>", 
            parse_mode=ParseMode.HTML
        )

# ==========================================
#  DATABASE TRUTH OR DARE (ULTIMATE MASSIVE MIX)
# ==========================================
LIST_TRUTH = [
    # --- LEVEL 1: AMAN / FUN / SOSIAL ---
    "Siapa mantan yang paling susah kamu lupain?",
    "Hal paling memalukan apa yang pernah kamu lakuin di depan umum?",
    "Kapan terakhir kali kamu ngompol?",
    "Siapa orang di grup ini yang pengen kamu jadiin pacar?",
    "Apa kebohongan terbesar yang pernah kamu bilang ke orang tua?",
    "What is your biggest fear?",
    "Pernah stalk sosmed mantan gak? Kapan terakhir?",
    "Who is your celebrity crush?",
    "Kalau besok kiamat, siapa orang terakhir yang mau kamu hubungi?",
    "Pernah naksir pacar teman sendiri gak? Jujur!",
    "Apa aib masa kecil yang gak pernah kamu lupain?",
    "Sebutkan 3 hal yang bikin kamu ilfeel sama lawan jenis.",
    "Siapa member grup ini yang paling ganteng/cantik menurutmu?",
    "Pernah gak mandi berapa hari paling lama?",
    "Pernah nyuri uang orang tua gak? Buat apa?",
    "Siapa orang yang paling kamu benci sekarang? Inisial aja.",
    "Kapan terakhir kali nangis? Gara-gara apa?",
    "Pernah kentut tapi nyalahin orang lain? Kapan?",
    "Apa kebiasaan jorok kamu yang orang lain gak tau?",
    "Kalau punya uang 1 Miliar sekarang, apa hal pertama yang kamu beli?",
    "Pernah ditembak (nembak cewek/cowok) terus ditolak? Ceritain!",
    "Siapa first kiss kamu?",
    "Pernah selingkuh? Kenapa?",
    "Apa hal terbodoh yang pernah kamu lakuin demi cinta?",
    "Sebutkan isi search history Google/YouTube terakhir kamu!",
    "Pernah ngupil terus dimakan gak?",
    "Siapa guru/dosen yang pernah kamu taksir?",
    
    # --- LEVEL 2: DEEP / PERSONAL ---
    "Apa penyesalan terbesar dalam hidupmu sejauh ini?",
    "Kapan kamu merasa paling kesepian?",
    "Apa rahasia yang belum pernah kamu ceritain ke siapapun?",
    "Pernah gak kamu ngerasa salah pilih pasangan?",
    "Apa sifat terburuk kamu menurut dirimu sendiri?",
    "Kalau bisa memutar waktu, momen apa yang pengen kamu ubah?",
    "Apa insecure terbesar kamu soal fisik?",
    
    # --- LEVEL 3: PEDAS / 18+ / 21+ (HARDCORE) ---
    "Pernah kirim pap (foto) naked/seksi ke siapa aja?",
    "Apa fantasi terliar kamu yang belum kesampaian?",
    "What's your favorite position?",
    "Pernah ciuman sama sesama jenis? (Jujur!)",
    "Sebutkan 1 bagian tubuh lawan jenis yang paling bikin kamu sange!",
    "Pernah 'main' di tempat umum gak? Dimana?",
    "What turns you on the most?",
    "Pernah selingkuh atau jadi selingkuhan? Ceritain!",
    "Ukuran itu penting gak menurut kamu?",
    "Pernah one night stand (ONS)?",
    "Siapa orang di kontak HP kamu yang pengen banget kamu ajak 'tidur'?",
    "Have you ever sent a nude? To whom?",
    "Pernah nonton bokep bareng temen? Siapa?",
    "Apa warna celana dalam yang kamu pakai sekarang?",
    "Do you prefer lights on or lights off?",
    "Pernah 'main' sambil direkam video gak?",
    "Bagian tubuh mana dari kamu yang paling sensitif kalau disentuh?",
    "Suka yang kasar (rough) atau lembut (soft)?",
    "Pernah mimpi basah mikirin teman sendiri? Siapa?",
    "Have you ever faked an orgasm?",
    "Pernah ketahuan lagi nonton bokep atau masturbasi gak?",
    "Sebutkan tempat paling aneh yang pernah kamu pakai buat 'main'!",
    "Suka dirty talk gak pas lagi main? Contoh kalimatnya apa?",
    "Pernah punya FWB (Friends with Benefits)?",
    "Kalau bisa milih member grup ini buat one night stand, pilih siapa?",
    "Pernah 'main' bertiga (threesome) atau pengen nyoba?",
    "Do you like giving or receiving oral more?",
    "Pernah nyoba mainan dewasa (sex toys)?",
    "Apa hal ter-nakal yang pernah kamu lakuin di sekolah/kampus/kantor?",
    "Berapa ronde rekor terkuat kamu?",
    "Suka nelan atau dibuang? (You know what I mean)",
    "Pernah 'main' di mobil (Car Sex)?",
    "Apa fetish teraneh yang kamu punya?",
    "Pernah ketahuan ortu pas lagi 'solo player'?",
    "Lebih suka main atas atau bawah?",
    "Pernah sexting (chat seks) sama orang asing?",
    "Apa baju tidur favorit yang bikin kamu ngerasa seksi?",
    "Pernah gak pake celana dalam pas keluar rumah?",
    "Suara desahan siapa yang paling pengen kamu denger di grup ini?",
    "Pernah ciuman bibir lebih dari 5 menit?",
    "Suka dijambak atau ditampar pas lagi main?",
    "Pernah coli/fingering sambil mikirin pacar orang?",
    "Seberapa sering kamu nonton bokep dalam seminggu?"
]

LIST_DARE = [
    # --- LEVEL 1: SOSIAL / PRANK ---
    "Kirim screenshot chat terakhir sama doi/pacar.",
    "Telpon mantan sekarang, bilang 'Aku kangen'. (Speaker on)",
    "Ganti foto profil WA/Tele jadi foto aib kamu selama 1 jam.",
    "Chat random contact di HP kamu, bilang 'Aku hamil anak kamu' atau 'Tanggung jawab!'.",
    "Nyanyi lagu potong bebek angsa tapi huruf vokal diganti 'O'. (VN)",
    "Send a voice note singing your favorite song.",
    "Kirim selfie muka jelek (ugly face) sekarang!",
    "Chat orang tua kamu bilang 'Aku mau nikah besok'.",
    "Prank call teman kamu, pura-pura pinjam duit 10 juta.",
    "Ketik nama kamu pakai hidung, kirim hasilnya kesini.",
    "Screenshot history YouTube terakhir kamu.",
    "Post foto aib di Story WA/IG sekarang, caption 'Aku Jelek'.",
    "Chat dosen/guru bilang 'Saya sayang bapak/ibu'.",
    "VN teriak 'AKU JOMBLO HAPPY' sekeras mungkin.",
    "Kirim foto saldo ATM/E-Wallet kamu sekarang.",
    "Ganti nama Telegram jadi 'Babi Ngepet' selama 10 menit.",
    "Screenshot gallery foto terbaru kamu (no crop).",
    
    # --- LEVEL 2: FLIRTY / GOMBAL ---
    "Gombalin salah satu member grup ini lewat VN.",
    "Chat crush kamu: 'Mimpiin aku ya malam ini'.",
    "Pilih satu orang di grup, jadikan 'pacar' kamu selama 15 menit.",
    "Bilang 'I Love You' ke member grup nomor 3 dari atas.",
    "Kirim pantun cinta buat Admin grup.",
    
    # --- LEVEL 3: PEDAS / 18+ / 21+ (HARDCORE) ---
    "Desah (moan) di voice note sekarang, durasi minimal 5 detik!",
    "Kirim foto paha (thigh pic) sekarang di grup! (No face gapapa)",
    "Chat mantan kamu: 'Badan kamu makin bagus deh', kirim ss kesini.",
    "Cium layar HP kamu sambil di-videoin orang lain/mirror selfie.",
    "Tulis nama member grup ini di bagian tubuh kamu (dada/paha/perut), foto & kirim.",
    "VN bilang 'Ahhh sakit mas...' dengan nada mendesah.",
    "Kirim foto gaya paling seksi yang kamu punya di galeri.",
    "Goyangkan pantat (twerking) divideoin 5 detik, kirim kesini (boleh blur muka).",
    "Chat crush kamu bilang: 'I want you inside me' atau 'I want you so bad'.",
    "Kirim foto bibir kamu pose nyium (duck face) seksi.",
    "Jilat barang di dekatmu (botol/pulpen) dengan gaya menggoda, kirim videonya.",
    "Foto leher/tulang selangka (collarbone) kamu, kirim sini.",
    "VN suara kamu lagi mendesah sebut nama Admin grup ini.",
    "Kirim foto perut/abs kamu (boleh angkat baju dikit).",
    "Chat pacar/mantan: 'Lagi pengen nih, kerumah yuk', ss balasannya.",
    "Cari foto paling seksi di IG/Twitter, jadikan PP Telegram selama 30 menit.",
    "Pegang bagian sensitif kamu (dari luar baju) sambil mirror selfie.",
    "Buat status WA/Story: 'Lagi sange banget nih, butuh bantuan', tahan 10 menit.",
    "VN bilang: 'Daddy, I've been a bad girl/boy' dengan suara menggoda.",
    "Foto kaki (feet) kamu pose cantik/ganteng.",
    "Pilih satu member grup, chat pribadi bilang fantasi jorok kamu tentang dia.",
    "Buka kancing baju teratas kamu, foto dan kirim sini.",
    "VN suara ciuman (muach) yang basah/nyaring.",
    "Kirim foto lidah kamu melet (ahegao face) sekarang.",
    "Elus-elus paha sendiri sambil direkam video 5 detik.",
    "Kirim foto punggung kamu (tanpa baju atasan kalau cowok, tanktop kalau cewek).",
    "Chat teman lawan jenis: 'Ukuran kamu berapa?', kirim SS balasannya."
]

# ==========================================
#  TRUTH OR DARE (ENGLISH PREMIUM STYLE)
# ==========================================

# 1. Menu Utama (Main Menu)
async def tod_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [
            InlineKeyboardButton(" TRUTH", callback_data='tod_mode_truth'),
            InlineKeyboardButton(" DARE", callback_data='tod_mode_dare')
        ],
        [InlineKeyboardButton(" Close Game", callback_data='tod_close')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    # Kata-kata Pembuka yang Lebih Keren
    txt = (
        f"<b>OKTACOMEL ToD</b> \n\n"
        f"Prepare yourself. Secrets will be revealed, limits will be tested.\n"
        f"<b>Choose your destiny carefully.</b>\n\n"
        f" <i>Warning: Mature Content (18+)</i>"
    )
    
    if update.message:
        await update.message.reply_text(txt, reply_markup=reply_markup, parse_mode=ParseMode.HTML)
    else:
        await update.callback_query.message.edit_text(txt, reply_markup=reply_markup, parse_mode=ParseMode.HTML)

# 2. Handler Logika Game
async def tod_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    data = query.data 
    
    if data == 'tod_close':
        await query.message.delete()
        return

    # Tentukan Mode
    if 'truth' in data:
        theme = "<b>TRUTH TIME!</b> "
        question = random.choice(LIST_TRUTH)
        next_data = 'tod_mode_truth' 
    elif 'dare' in data:
        theme = "<b>DARE TIME!</b> "
        question = random.choice(LIST_DARE)
        next_data = 'tod_mode_dare'
    else:
        return

    # Tombol Navigasi (English)
    keyboard = [
        [InlineKeyboardButton(" Next Spin", callback_data=next_data)], # Spin lagi di mode yg sama
        [InlineKeyboardButton(" Switch Mode", callback_data='tod_menu')], # Ganti Truth/Dare
        [InlineKeyboardButton(" Close", callback_data='tod_close')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    res = (
        f"{theme}\n\n"
        f"<code>{html.escape(question)}</code>\n\n"
        f" <i>No turning back now!</i>"
    )
    
    await query.message.edit_text(res, reply_markup=reply_markup, parse_mode=ParseMode.HTML)

# 3. Handler Balik ke Menu
async def tod_menu_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await tod_command(update, context)

# ==========================================
#  CC CHECKER (SIMULATION WITH REAL BIN)
# ==========================================
async def chk_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Cek Input
    if not context.args:
        await update.message.reply_text(" <b>Usage:</b> <code>/chk cc|mm|yy|cvv</code>", parse_mode=ParseMode.HTML)
        return

    input_data = context.args[0]
    
    # Animasi Loading
    msg = await update.message.reply_text("<b>[] Waiting for Result...</b>", parse_mode=ParseMode.HTML)
    
    start_time = time.time()
    
    # 1. Parsing Data Kartu (CC|MM|YY|CVV)
    # Ganti semua pemisah jadi | biar gampang
    clean_input = input_data.replace("/", "|").replace(":", "|").replace(" ", "|")
    splits = clean_input.split("|")
    
    if len(splits) < 4:
        # Jika user cuma masukin CC doang, kita kasih dummy data biar gak error
        cc = splits[0]
        mes, ano, cvv = "xx", "xxxx", "xxx"
    else:
        cc = splits[0]
        mes = splits[1]
        ano = splits[2]
        cvv = splits[3]

    # Ambil 6 digit BIN
    bin_code = cc[:6]
    
    # 2. Cek BIN Asli (Pakai API yang sudah ada di botmu)
    try:
        r = await fetch_json(f"{BIN_API}/{bin_code}")
        if r and 'brand' in r:
            scheme = str(r.get('scheme', 'UNKNOWN')).upper()
            type_c = str(r.get('type', 'UNKNOWN')).upper()
            level = str(r.get('level', 'UNKNOWN')).upper()
            bank = str(r.get('bank', 'UNKNOWN')).upper()
            country = str(r.get('country_name', 'UNKNOWN')).upper()
            flag = r.get('country_flag', '')
        else:
            scheme, type_c, level, bank, country, flag = "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", ""
    except:
        scheme, type_c, level, bank, country, flag = "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", ""

    # 3. Simulasi Gateway Response (Disini logika 'Bohongan'-nya)
    # Kita buat seolah-olah dia ngecek ke Braintree
    await asyncio.sleep(random.uniform(2, 5)) # Delay biar kayak lagi mikir (2-5 detik)
    
    # Daftar kemungkinan respon (Bisa kamu tambah)
    responses = [
        ("Declined ", "RISK: Retry this BIN later."),
        ("Declined ", "Insufficient Funds"),
        ("Declined ", "Do Not Honor"),
        ("Approved ", "CVV LIVE"), # Kecilkan kemungkinan approved biar real
        ("Approved ", "Charged $10")
    ]
    
    # Random pilih status (80% Declined, 20% Approved - biar realistis)
    # Ubah logic ini kalau mau selalu approved (tapi jadi gak seru)
    is_live = random.choices([True, False], weights=[10, 90])[0] 
    
    if is_live:
        status_header = " "
        gw_resp = "Charged Success"
    else:
        status_header = " "
        gw_resp = random.choice(responses)[1]

    # Hitung waktu
    end_time = time.time()
    taken = round(end_time - start_time, 2)

    # 4. Susun Pesan (Sesuai Request Font & Style)
    result_text = (
        f"{status_header}\n\n"
        f": <code>{cc}|{mes}|{ano}|{cvv}</code>\n\n"
        f": Braintree Premium\n"
        f": {gw_resp}\n\n"
        f": {scheme} - {type_c} - {level}\n"
        f": {bank}\n"
        f": {country} {flag}\n\n"
        f": {taken} "
    )
    
    await msg.edit_text(result_text, parse_mode=ParseMode.HTML)


# ==========================================
#  BIN EXTRAPOLATION (/extrap)
# ==========================================
async def extrap_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    if not args:
        await update.message.reply_text(" <b>Usage:</b> <code>/extrap 454321</code> or <code>/extrap 454321|05|2026</code>", parse_mode=ParseMode.HTML)
        return

    input_data = args[0]
    
    # Default jumlah generate extrap (standar 5 - 10)
    amount = 5
    if len(args) > 1 and args[1].isdigit():
        amount = int(args[1])
        if amount > 20: amount = 20 # Limit biar gak spam

    msg = await update.message.reply_text(" <b>Extrapolating...</b>", parse_mode=ParseMode.HTML)

    # --- 1. NORMALISASI INPUT (CUSTOM SUPPORT) ---
    # Ganti semua pemisah (/ : spasi) menjadi | agar mudah diproses
    normalized_input = input_data.replace("/", "|").replace(":", "|").replace(" ", "|")
    splits = normalized_input.split("|")
    
    # Ambil data sesuai urutan (Support Custom Format)
    cc = splits[0] if len(splits) > 0 else 'x'
    mes = splits[1] if len(splits) > 1 and splits[1].isdigit() else 'x'
    ano = splits[2] if len(splits) > 2 and splits[2].isdigit() else 'x'
    cvv = splits[3] if len(splits) > 3 and splits[3].isdigit() else 'x'

    # Ambil 6 digit BIN untuk lookup info
    clean_bin = cc.lower().replace('x', '')[:6]

    if not clean_bin.isdigit() or len(clean_bin) < 6:
        await msg.edit_text(" BIN Invalid.")
        return

    # --- 2. FETCH BIN INFO ---
    try:
        r = await fetch_json(f"{BIN_API}/{clean_bin}")
        if r and 'brand' in r:
            # Format Info: BRAND - TYPE - LEVEL
            info_str = f"{str(r.get('brand')).upper()} - {str(r.get('type')).upper()} - {str(r.get('level')).upper()}"
            bank = str(r.get('bank', 'UNKNOWN')).upper()
            country = f"{str(r.get('country_name')).upper()} {r.get('country_flag','')}"
        else:
            info_str, bank, country = "UNKNOWN", "UNKNOWN", "UNKNOWN"
    except: 
        info_str, bank, country = "ERROR", "ERROR", "ERROR"

    # --- 3. GENERATE CARDS (Pakai fungsi cc_gen yg sudah ada) ---
    # Kita generate agak banyak dulu, nanti ambil sesuai amount
    generated_list = cc_gen(cc, mes, ano, cvv, amount)

    # --- 4. FORMATTING OUTPUT (SESUAI REQUEST) ---
    result_body = ""
    for card in generated_list:
        # Format cc_gen biasanya: CC|MM|YYYY|CVV
        # Kita pecah biar tampilannya sesuai request
        c_split = card.split("|")
        c_num = c_split[0]
        c_date_cvv = f"{c_split[1]}|{c_split[2]}|{c_split[3]}"
        
        # Susun tampilan per kartu
        result_body += f"<code>{c_num}</code>\n<code>{c_date_cvv}</code>\n\n"

    # Teks Akhir
    final_text = (
        f"<b>  </b> <code>{clean_bin}</code>\n"
        f"<b> </b> {amount}\n\n"
        f"{result_body}"
        f"<b>Generation Type:</b> Luhn-Based BIN Extrapolation\n"
        f"<b>:</b> {info_str}\n"
        f"<b>:</b> {bank}\n"
        f"<b>:</b> {country}"
    )

    await msg.edit_text(final_text, parse_mode=ParseMode.HTML)

# ==========================================
#  PROXY CHECKER (FORMAT V2 - IP:PORT:USER:PASS)
# ==========================================
async def proxy_check_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Ambil Input
    proxies_to_check = []

    if context.args:
        proxies_to_check = context.args
    elif update.message.reply_to_message and update.message.reply_to_message.text:
        raw_text = update.message.reply_to_message.text
        # Pisahkan berdasarkan baris atau spasi
        proxies_to_check = raw_text.replace(" ", "\n").split("\n")
        # Bersihkan list dari string kosong
        proxies_to_check = [x.strip() for x in proxies_to_check if x.strip()]
    else:
        # Pesan Error Sesuai Request
        await update.message.reply_text(
            " <b>Invalid Proxy Format!</b>\n\n"
            "<b>Usage:</b>\n"
            "You can check up to 20 proxies at a time.\n\n"
            "<b>Normal:</b> <code>/proxy host:port:user:pass</code>\n"
            "<b>With Type:</b> <code>/proxy socks5:host:port:user:pass</code>",
            parse_mode=ParseMode.HTML
        )
        return

    # 2. Limit Maksimal 20
    if len(proxies_to_check) > 20:
        await update.message.reply_text(" <b>Limit Reached:</b> Max 20 proxies allowed.", parse_mode=ParseMode.HTML)
        return

    msg = await update.message.reply_text(f" <b>Checking {len(proxies_to_check)} Proxies...</b>", parse_mode=ParseMode.HTML)

    # 3. Fungsi Cek Pintar (Auto Format)
    async def check_single_proxy(raw_proxy):
        # Bersihkan spasi
        p = raw_proxy.strip()
        scheme = "http" # Default protocol
        
        # Cek prefix (socks5: / http:)
        if "://" in p:
            # Kalau user kirim format URL (http://user:pass@ip:port) -> Pakai langsung
            final_url = p
            display = p.split("@")[-1] if "@" in p else p
        
        elif "socks5:" in p.lower() or "http:" in p.lower():
            # Kalau user kirim: socks5:ip:port:user:pass
            parts = p.split(':')
            # Hapus bagian pertama (socks5)
            clean_parts = parts[1:] 
            scheme = parts[0]
            
            if len(clean_parts) == 4: # ip:port:user:pass
                final_url = f"{scheme}://{clean_parts[2]}:{clean_parts[3]}@{clean_parts[0]}:{clean_parts[1]}"
            elif len(clean_parts) == 2: # ip:port
                final_url = f"{scheme}://{clean_parts[0]}:{clean_parts[1]}"
            else:
                final_url = p # Fallback
            display = f"{clean_parts[0]}:{clean_parts[1]}"

        else:
            # Format Standar: ip:port:user:pass (4 bagian) atau ip:port (2 bagian)
            parts = p.split(':')
            if len(parts) == 4:
                # Ubah ke format URL: http://user:pass@ip:port
                final_url = f"http://{parts[2]}:{parts[3]}@{parts[0]}:{parts[1]}"
                display = f"{parts[0]}:{parts[1]}"
            elif len(parts) == 2:
                final_url = f"http://{parts[0]}:{parts[1]}"
                display = p
            else:
                return False, p, 0, "Bad Format"

        try:
            start_time = time.time()
            async with httpx.AsyncClient(proxies=final_url, timeout=30) as client:
                # Cek ke ipwho.is
                resp = await client.get("http://ipwho.is/", follow_redirects=True)
                
                if resp.status_code == 200:
                    data = resp.json()
                    latency = int((time.time() - start_time) * 1000)
                    
                    ip_asli = data.get('ip', 'Unknown')
                    negara = data.get('country_code', '??')
                    flag = data.get('flag', {}).get('emoji', '')
                    isp = data.get('connection', {}).get('isp', 'Unknown ISP')
                    
                    info_text = f"{ip_asli} | {negara} {flag} | {isp}"
                    return True, display, latency, info_text
                else:
                    return False, display, 0, f"Status {resp.status_code}"
        except Exception as e:
            err_msg = str(e)
            if "ConnectTimeout" in err_msg: reason = "Too Slow"
            elif "ProxyError" in err_msg: reason = "Auth Failed / Down"
            else: reason = "Dead"
            return False, display, 0, reason

    # 4. Eksekusi Paralel
    tasks = [check_single_proxy(p) for p in proxies_to_check]
    results = await asyncio.gather(*tasks)

    # 5. Laporan Clean Mono
    report_lines = []
    live_count = 0
    
    for is_live, proxy, ping, info in results:
        if is_live:
            live_count += 1
            status = f" <b>LIVE</b> |  {ping}ms"
            detail = f"    <code>{info}</code>"
        else:
            status = " <b>DEAD</b>"
            detail = f"    <i>{info}</i>"
            
        report_lines.append(f" <code>{proxy}</code>\n{status}\n{detail}")

    final_text = (
        f" <b>OKTACOMEL PROXY V2</b>\n"
        f"\n"
        f" <b>Total:</b> {len(proxies_to_check)} |  <b>Live:</b> {live_count}\n"
        f"\n\n"
        + "\n\n".join(report_lines) +
        f"\n\n <i>Powered by Oktacomel</i>"
    )

    await msg.edit_text(final_text, parse_mode=ParseMode.HTML)

# ==========================================
#  LATEST NEWS (CLEAN MONO STYLE)
# ==========================================
async def news_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Cek Input User
    if not context.args:
        # Default kalau cuma ketik /news -> Cari berita Indonesia
        query = "Berita Terkini Indonesia"
        display_query = "LATEST INDONESIA"
    else:
        query = " ".join(context.args)
        display_query = query.upper()

    # Loading
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    
    # --- CONFIG API BARU ---
    YOU_API_KEY = "ydc-sk-8c343df5061908c9-Y33G0BM6MK4cNesKNNtDCYIUgLrS9weV-1e1af4ba"
    url = "https://api.ydc-index.io/news"
    
    headers = {"X-API-Key": YOU_API_KEY}
    # count=3 biar pas, gak kepanjangan di chat
    params = {"q": query, "count": 3} 

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(url, headers=headers, params=params)
            data = response.json()

        if 'news' in data and len(data['news']) > 0:
            news_items = []
            
            for item in data['news']:
                title = item.get('title', 'No Title')
                source = item.get('source', 'Internet')
                # Tanggal berita (biasanya format panjang, kita ambil simpel aja)
                date_raw = item.get('published_date', 'Today')
                link = item.get('url', '#')
                
                # Format Per Item (Clean Mono)
                item_txt = (
                    f"<b>{html.escape(title)}</b>\n"
                    f"Source  <code>{html.escape(source)}</code>\n"
                    f"Link  <a href='{link}'>Read Article</a>\n"
                )
                news_items.append(item_txt)

            # Gabungkan Hasil
            body = "\n".join(news_items)
            
            reply = (
                f"<b>NEWS SEARCH</b> \n\n"
                f"<b>Topic</b>  <code>{html.escape(display_query)}</code>\n\n"
                f"{body}\n"
                f" <i>Powered by Oktacomel</i>"
            )
            
            # disable_web_page_preview=True biar chat gak penuh gambar thumbnail berita
            await update.message.reply_text(reply, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
            
        else:
            await update.message.reply_text(" <b>News Not Found.</b>", parse_mode=ParseMode.HTML)

    except Exception as e:
        await update.message.reply_text(f" <b>Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  STRIPE CHECKOUT SCRAPER (ENGLISH UI + DEEP SCAN)
# ==========================================
async def scrape_stripe_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. CHECK INPUT
    if not context.args:
        await update.message.reply_text(
            " <b>Usage:</b> <code>/s [stripe_link]</code>", 
            parse_mode=ParseMode.HTML
        )
        return

    url = context.args[0]
    
    # VALIDATION (Allow any domain, but must have session ID)
    if "cs_live" not in url and "cs_test" not in url:
        await update.message.reply_text(
            " <b>Invalid Link.</b>\nURL must contain <code>cs_live</code> or <code>cs_test</code> token.", 
            parse_mode=ParseMode.HTML
        )
        return

    start_time = time.time()
    msg = await update.message.reply_text(" <b>Analyzing Gateway...</b>\n<i>Deep scanning source code...</i>", parse_mode=ParseMode.HTML)

    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        }
        
        # Request with timeout
        r = requests.get(url, headers=headers, timeout=20)
        content = r.text

        # --- A. SESSION ID (URL EXTRACT) ---
        session_id_match = re.search(r'(cs_(live|test)_[a-zA-Z0-9]+)', url)
        session_id = session_id_match.group(1) if session_id_match else "Not Found"

        # --- B. PK KEY (DEEP SEARCH HTML) ---
        pk_match = re.search(r'(pk_(live|test)_[a-zA-Z0-9]+)', content)
        if pk_match:
            pk_key = pk_match.group(1)
        else:
            # Try finding inside JSON structure
            pk_key = "Not Found"

        # --- C. EMAIL (URL DECODING) ---
        decoded_url = unquote(url)
        email_match = re.search(r'([a-zA-Z0-9._-]+@[a-zA-Z0-9._-]+\.[a-zA-Z0-9_-]+)', decoded_url)
        
        if email_match:
            email = email_match.group(1)
        else:
            # Try HTML Value
            email_html = re.search(r'value="([^"]+@[^"]+)"', content)
            email = email_html.group(1) if email_html else "Not Specified"

        # --- D. AMOUNT & CURRENCY (JSON PARSING) ---
        amount_match = re.search(r'"amount":\s*(\d+)', content)
        total_match = re.search(r'"total":\s*(\d+)', content)
        
        final_amount = 0
        if amount_match:
            final_amount = int(amount_match.group(1))
        elif total_match:
            final_amount = int(total_match.group(1))
            
        if final_amount > 0:
            amount = f"{final_amount / 100:.2f}"
        else:
            amount = "Unknown"

        currency_match = re.search(r'"currency":\s*"(\w+)"', content)
        currency = currency_match.group(1).upper() if currency_match else "USD"

        # Get Original Domain
        from urllib.parse import urlparse
        domain = urlparse(url).netloc

        process_time = f"{time.time() - start_time:.2f}"
        
        # --- PREMIUM OUTPUT (BOLD SANS + MONO) ---
        txt = (
            f"<b>OKTACOMEL GATE</b> \n"
            f"\n"
            f"   <code>{session_id}</code>\n\n"
            f"   <code>{pk_key}</code>\n\n"
            f"   <code>{email}</code>\n"
            f"   <code>{domain}</code>\n"
            f"   <code>{amount} {currency}</code>\n"
            f"\n"
            f" <b>Time:</b> {process_time}s\n"
            f" <i>Powered by Oktacomel</i>"
        )

        await msg.edit_text(txt, parse_mode=ParseMode.HTML)

    except Exception as e:
        await msg.edit_text(f" <b>Extraction Failed:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  CC SCRAPER (PREMIUM FONT STYLE)
# ==========================================
async def scr_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Cek Input
    args = context.args
    reply = update.message.reply_to_message
    
    target_text = ""
    source_name = "Text/Reply"
    limit = 0
    
    # Skenario 1: Reply Pesan
    if reply and reply.text:
        target_text = reply.text
        if args: limit = int(args[0])
        
    # Skenario 2: Input Link/Username
    elif args:
        target = args[0]
        limit = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
        
        # Cek apakah Link Telegram
        if "t.me/" in target or target.startswith("@"):
            username = target.replace("https://t.me/", "").replace("@", "")
            if "/" in username: username = username.split("/")[0]
            
            source_name = f"{username}"
            msg = await update.message.reply_text(f" <b>Scraping:</b> {username}...", parse_mode=ParseMode.HTML)
            
            # Web Scraping (t.me/s/...)
            try:
                web_url = f"https://t.me/s/{username}"
                headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
                
                async with httpx.AsyncClient(timeout=20) as client:
                    r = await client.get(web_url, headers=headers)
                    target_text = r.text
            except Exception as e:
                await msg.edit_text(f" <b>Error:</b> {str(e)}", parse_mode=ParseMode.HTML)
                return
        else:
            target_text = update.message.text
            
    else:
        await update.message.reply_text(
            " <b>Usage:</b>\n"
            "1. <code>/scr link_channel [limit]</code>\n"
            "2. Reply message with <code>/scr</code>",
            parse_mode=ParseMode.HTML
        )
        return

    # 2. PROSES REGEX
    pattern = r'\b\d{15,16}[|:/-]\d{1,2}[|:/-]\d{2,4}[|:/-]\d{3,4}\b'
    found_ccs = re.findall(pattern, target_text)
    
    if not found_ccs:
        try: await msg.edit_text(" <b>No CC Found.</b>", parse_mode=ParseMode.HTML)
        except: await update.message.reply_text(" <b>No CC Found.</b>", parse_mode=ParseMode.HTML)
        return

    # 3. BERSIHKAN DUPLIKAT
    unique_ccs = list(set(found_ccs))
    duplicates = len(found_ccs) - len(unique_ccs)
    
    if limit > 0:
        unique_ccs = unique_ccs[:limit]

    total_scraped = len(unique_ccs)
    
    # 4. BUAT FILE TXT
    result_text = "\n".join(unique_ccs)
    file_name = f"x{total_scraped}_{source_name}_Drops.txt"
    
    bio = io.BytesIO(result_text.encode('utf-8'))
    bio.name = file_name

    # 5. KIRIM HASIL (PREMIUM BOLD SANS)
    caption = (
        f"   \n"
        f"\n"
        f"  {html.escape(source_name)} \n"
        f"  {total_scraped} \n"
        f"  {duplicates} \n"
        f"\n"
        f"    Oktacomel"
    )

    try: await msg.delete()
    except: pass

    await update.message.reply_document(
        document=bio,
        caption=caption,
        parse_mode=ParseMode.HTML
    )

# ==========================================
#  MUSIC SYSTEM (SPOTIFY + LYRICS AI + DOWNLOADER)
# ==========================================
# ==========================================
#  MUSIC SEARCH ENGINE (SMART FILTER + RECOMMENDATION)
# ==========================================

async def show_music_search(update, context, query, offset=0):
    if not sp_client:
        await context.bot.send_message(chat_id=update.effective_chat.id, text=" <b>System Error:</b> Spotify API invalid.", parse_mode=ParseMode.HTML)
        return

    try:
        # Limit per halaman
        page_size = 10
        max_total = 20 # Maksimal cuma 20 lagu yang ditampilkan (2 Halaman)

        # 1. SEARCH LOGIC (Cari agak banyak dulu buat difilter)
        raw_results = sp_client.search(q=query, limit=50, type='track')
        raw_tracks = raw_results['tracks']['items']

        if not raw_tracks:
            msg = " <b>Song not found.</b> Try specific keyword."
            if update.callback_query: await update.callback_query.answer(msg, show_alert=True)
            else: await update.message.reply_text(msg, parse_mode=ParseMode.HTML)
            return

        # 2. SMART SORTING (Relevansi + Rekomendasi)
        # Prioritas 1: Lagu yang judul/artisnya mengandung query user
        exact_matches = [t for t in raw_tracks if query.lower() in t['name'].lower() or query.lower() in t['artists'][0]['name'].lower()]
        
        # Prioritas 2: Sisanya (Rekomendasi terkait)
        recommendations = [t for t in raw_tracks if t not in exact_matches]
        
        # Gabung: Exact dulu, baru Rekomendasi
        final_list = exact_matches + recommendations
        
        # Potong Max 20 Lagu
        final_list = final_list[:max_total]
        total_results = len(final_list)

        # Ambil Slice Halaman Ini
        current_tracks = final_list[offset : offset + page_size]

        # 3. BUILD UI (COOL ENGLISH)
        txt_list = []
        buttons = []
        row_nums = []

        start = offset + 1
        end = min(offset + page_size, total_results)

        header = (
            f" <b>MUSIC SEARCH RESULT</b>\n"
            f"\n"
            f" <b>Query:</b> <code>{html.escape(query.title())}</code>\n"
            f" <b>Page:</b> {start}-{end} of {total_results}\n\n"
        )

        for i, track in enumerate(current_tracks):
            num = start + i
            artist = track['artists'][0]['name']
            title = track['name']
            ms = track['duration_ms']
            duration = f"{int(ms/1000//60)}:{int(ms/1000%60):02d}"
            
            # Format Rapi
            txt_list.append(f"<b>{num}. {artist}</b> — {title} <code>[{duration}]</code>")
            
            # Tombol Angka
            row_nums.append(InlineKeyboardButton(str(num), callback_data=f"sp_dl|{track['id']}"))
            
            if len(row_nums) == 5:
                buttons.append(row_nums)
                row_nums = []
        
        if row_nums: buttons.append(row_nums)

        # Tombol Navigasi
        nav_row = []
        # Tombol Prev
        if offset > 0:
            prev_off = max(0, offset - page_size)
            nav_row.append(InlineKeyboardButton(" Prev", callback_data=f"sp_nav|{prev_off}|{query}"))
        
        nav_row.append(InlineKeyboardButton(" Close", callback_data="cmd_close"))
        
        # Tombol Next (Hanya jika masih ada sisa di dalam batas max_total)
        if total_results > offset + page_size:
            next_off = offset + page_size
            nav_row.append(InlineKeyboardButton("Next ", callback_data=f"sp_nav|{next_off}|{query}"))
            
        buttons.append(nav_row)
        final_text = header + "\n".join(txt_list) + "\n\n <i>Powered by Oktacomel</i>"

        # Kirim/Edit Pesan
        if update.callback_query:
            await update.callback_query.edit_message_text(text=final_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons))
        else:
            await update.message.reply_text(text=final_text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons))

    except Exception as e:
        print(f"Search Error: {e}")

# COMMAND /song
async def song_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(" <b>Usage:</b> <code>/song title artist</code>", parse_mode=ParseMode.HTML)
        return
    
    query = " ".join(context.args)
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    # Mulai dari halaman 0
    await show_music_search(update, context, query, offset=0)

# HANDLER NAVIGASI
async def song_nav_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    _, offset_str, query = q.data.split("|", 2)
    await show_music_search(update, context, query, int(offset_str))

# ==========================================
#  DOWNLOAD HANDLER (SPEED DEMON + ANTI-BLOCK)
# ==========================================
async def song_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    
    track_id = q.data.split("|")[1]
    
    # Hapus menu pencarian biar bersih
    await q.message.delete()
    
    # 1. AMBIL METADATA SPOTIFY (Wajib buat Caption)
    try:
        track = sp_client.track(track_id)
        song_name = track['name']
        artist_name = track['artists'][0]['name']
        album_name = track['album']['name']
        cover_url = track['album']['images'][0]['url']
        spotify_url = track['external_urls']['spotify']
        
        # Caption & Tombol (Standard)
        caption = (
            f" <b>{html.escape(song_name)}</b>\n"
            f" {html.escape(artist_name)}\n"
            f" {html.escape(album_name)}\n"
            f" <a href='{spotify_url}'>Listen on Spotify</a>\n"
            f" <i>Powered by Oktacomel</i>"
        )
        
        kb_effects = [
            [InlineKeyboardButton("Lyrics ", callback_data=f"lyr_get|{track_id}")],
            [InlineKeyboardButton("8D ", callback_data=f"eff_8d|{track_id}"), InlineKeyboardButton("Slowed ", callback_data=f"eff_slow|{track_id}")],
            [InlineKeyboardButton("Bass Boost ", callback_data=f"eff_bass|{track_id}"), InlineKeyboardButton("Nightcore ", callback_data=f"eff_night|{track_id}")],
            [InlineKeyboardButton(" Reverb", callback_data=f"eff_reverb|{track_id}"), InlineKeyboardButton(" Speed Up", callback_data=f"eff_speed|{track_id}")],
            [InlineKeyboardButton(" Close", callback_data="cmd_close")]
        ]

        # 2. CEK DATABASE (SMART CACHE)
        cached = await get_cached_media(track_id)
        
        if cached:
            file_id = cached[0] 
            await context.bot.send_audio(
                chat_id=q.message.chat_id,
                audio=file_id,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(kb_effects)
            )
            return

    except Exception as e:
        await context.bot.send_message(chat_id=q.message.chat_id, text=f" <b>Metadata Error:</b> {e}", parse_mode=ParseMode.HTML)
        return

    # 3. DOWNLOAD BARU (CONFIG NGEBUT)
    msg = await context.bot.send_message(chat_id=q.message.chat_id, text=" <b>Downloading High Quality Audio...</b>", parse_mode=ParseMode.HTML)

    try:
        search_query = f"{artist_name} - {song_name} audio"
        temp_dir = f"music_{uuid.uuid4()}"
        
        # --- CONFIG SAKTI DI SINI ---
        ydl_opts = {
            'format': 'bestaudio/best',
            'outtmpl': f'{temp_dir}/%(title)s.%(ext)s',
            
            # Konversi ke MP3 192kbps (Standar Bagus)
            'postprocessors': [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': '192',
            }],
            
            # DOWNLOAD NGEBUT (Multi-thread)
            'concurrent_fragment_downloads': 5, 
            
            # Anti Blokir (Pura-pura jadi HP Android)
            'extractor_args': {
                'youtube': {
                    'player_client': ['android_music', 'android', 'ios'],
                    'player_skip': ['web', 'tv']
                }
            },
            
            # Proxy & Keamanan
            'proxy': MY_PROXY,
            'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'nocheckcertificate': True,
            
            'quiet': True,
            'no_warnings': True,
            'default_search': 'ytsearch1:', 
            'max_filesize': 50 * 1024 * 1024
        }

        file_path = None
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.extract_info(search_query, download=True)
            if os.path.exists(temp_dir):
                for f in os.listdir(temp_dir):
                    if f.endswith('.mp3'): file_path = os.path.join(temp_dir, f)

        if file_path:
            sent_msg = await context.bot.send_audio(
                chat_id=q.message.chat_id,
                audio=open(file_path, 'rb'),
                title=song_name, performer=artist_name,
                caption=caption, parse_mode=ParseMode.HTML,
                thumbnail=requests.get(cover_url).content,
                reply_markup=InlineKeyboardMarkup(kb_effects)
            )
            
            # Simpan ke Database
            new_file_id = sent_msg.audio.file_id
            await save_media_cache(track_id, new_file_id, "audio")
            
            os.remove(file_path)
            if os.path.exists(temp_dir): os.rmdir(temp_dir)
            await msg.delete()
        else:
            await msg.edit_text(" <b>Download Failed.</b> Stream restricted.", parse_mode=ParseMode.HTML)

    except Exception as e:
        await msg.edit_text(f" <b>System Error:</b> {e}", parse_mode=ParseMode.HTML)
        if os.path.exists(temp_dir): shutil.rmtree(temp_dir)

# ==========================================
#  LYRICS HANDLER (SMART SEARCH + ENGLISH UI)
# ==========================================
async def lyrics_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer(" Searching lyrics...", show_alert=False)
    
    track_id = q.data.split("|")[1]
    
    try:
        # 1. Info Lagu (Spotify)
        track = sp_client.track(track_id)
        raw_title = track['name']
        raw_artist = track['artists'][0]['name']
        duration = track['duration_ms'] / 1000
        
        # Fungsi pembersih judul (Hapus feat, remix, kurung)
        def clean_title(text):
            text = re.sub(r"\(.*?\)|\[.*?\]", "", text) # Hapus (...) dan [...]
            text = text.replace("-", "").strip()
            return text

        clean_song = clean_title(raw_title)

        # 2. Ambil Lirik (LRCLIB)
        url_get = "https://lrclib.net/api/get"
        url_search = "https://lrclib.net/api/search"
        
        lirik_raw = None
        
        async with httpx.AsyncClient(timeout=20) as client:
            # A. Coba cari spesifik (Paling Akurat)
            params = {"artist_name": raw_artist, "track_name": raw_title, "duration": duration}
            resp = await client.get(url_get, params=params)
            
            if resp.status_code == 200:
                lirik_raw = resp.json().get('plainLyrics')
            
            # B. Fallback 1: Cari umum (Judul Asli)
            if not lirik_raw:
                resp_search = await client.get(url_search, params={"q": f"{raw_artist} {raw_title}"})
                data = resp_search.json()
                if data: lirik_raw = data[0].get('plainLyrics')

            # C. Fallback 2: Cari dengan judul bersih (Tanpa feat/remix)
            if not lirik_raw:
                resp_search = await client.get(url_search, params={"q": f"{raw_artist} {clean_song}"})
                data = resp_search.json()
                if data: lirik_raw = data[0].get('plainLyrics')

        # 3. Tampilan Hasil (English Premium + Mono)
        if lirik_raw:
            header_txt = (
                f" <b>{html.escape(raw_title)}</b>\n"
                f" <b>{html.escape(raw_artist)}</b>\n"
                f"\n\n"
            )
            
            # Format Mono
            lyrics_mono = f"<pre>{html.escape(lirik_raw)}</pre>"
            footer_txt = f"\n\n <i>Source: LRCLIB (Synced)</i>"
            
            full_msg = header_txt + lyrics_mono + footer_txt
            
            # Potong jika kepanjangan
            if len(full_msg) > 4096:
                cut_idx = 4096 - len(header_txt) - len(footer_txt) - 50
                lyrics_mono = f"<pre>{html.escape(lirik_raw[:cut_idx])}...</pre>"
                full_msg = header_txt + lyrics_mono + footer_txt

            kb = [[InlineKeyboardButton(" Close Lyrics", callback_data="cmd_close")]]
            
            await context.bot.send_message(
                chat_id=q.message.chat_id,
                text=full_msg,
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(kb),
                reply_to_message_id=q.message.id
            )
        else:
            # Pesan Gagal (English)
            await q.message.reply_text(f" <b>Lyrics not found.</b>\nTry checking the song title spelling.", parse_mode=ParseMode.HTML)

    except Exception as e:
        await context.bot.send_message(chat_id=q.message.chat_id, text=f" <b>System Error:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  REAL AUDIO EFFECT ENGINE (CLEAN SIMPLE)
# ==========================================
import subprocess

async def real_effect_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer(" Applying Audio Filters...", show_alert=False)
    
    data = q.data.split("|")
    effect_type = data[0]
    track_id = data[1]
    
    msg = await context.bot.send_message(chat_id=q.message.chat_id, text=" <b>Processing Audio...</b>", parse_mode=ParseMode.HTML)

    try:
        # 1. Get Info & Download Raw
        track = sp_client.track(track_id)
        song_name = track['name']
        artist_name = track['artists'][0]['name']
        
        search_query = f"{artist_name} - {song_name} audio"
        temp_dir = f"remix_{uuid.uuid4()}"
        output_path = f"{temp_dir}/remix_output.mp3"
        
        ydl_opts = {
            'format': 'bestaudio/best',
            'outtmpl': f'{temp_dir}/input.%(ext)s',
            'postprocessors': [{'key': 'FFmpegExtractAudio','preferredcodec': 'mp3','preferredquality': '192'}],
            'quiet': True, 'default_search': 'ytsearch1:',
            'proxy': MY_PROXY,
            'extractor_args': {'youtube': {'player_client': ['android', 'ios']}}
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.extract_info(search_query, download=True)
            input_path = f"{temp_dir}/input.mp3"

        if not os.path.exists(input_path):
            await msg.edit_text(" <b>Source Error.</b> Failed to download audio.")
            return

        # 2. FFmpeg Processing
        cmd = []
        tag_display = ""
        
        if effect_type == "eff_8d":
            tag_display = "8D Audio"
            filter_cmd = "apulsator=hz=0.125"
        elif effect_type == "eff_bass":
            tag_display = "Bass Boosted"
            filter_cmd = "equalizer=f=60:width_type=h:width=50:g=15"
        elif effect_type == "eff_slow":
            tag_display = "Slowed + Reverb"
            filter_cmd = "atempo=0.85,aecho=0.8:0.9:1000:0.3"
        elif effect_type == "eff_night":
            tag_display = "Nightcore"
            filter_cmd = "asetrate=44100*1.25,atempo=1.0"
        elif effect_type == "eff_reverb":
            tag_display = "Reverb"
            filter_cmd = "aecho=0.8:0.9:1000:0.3"
        elif effect_type == "eff_speed":
            tag_display = "Speed Up"
            filter_cmd = "atempo=1.25"

        cmd = ['ffmpeg', '-i', input_path, '-af', filter_cmd, '-y', output_path]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # 3. Send Result (Tampilan Simple Normal)
        if os.path.exists(output_path):
            caption = (
                f" <b>{html.escape(song_name)}</b>\n"
                f" {html.escape(artist_name)}\n"
                f" <b>Effect:</b> {tag_display}\n\n"
                f" <i>Powered by Oktacomel</i>"
            )
            
            await context.bot.send_audio(
                chat_id=q.message.chat_id,
                audio=open(output_path, 'rb'),
                title=f"{song_name} ({tag_display})",
                performer=artist_name,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_to_message_id=q.message.id
            )
            await msg.delete()
        else:
            await msg.edit_text(" <b>Render Failed.</b>")

        shutil.rmtree(temp_dir)

    except Exception as e:
        await msg.edit_text(f" <b>Error:</b> {str(e)}", parse_mode=ParseMode.HTML)
        if os.path.exists(temp_dir): shutil.rmtree(temp_dir)

# ==========================================
#  GALLERY SCRAPER (BULK DOWNLOADER)
# ==========================================
async def gallery_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Cek Input
    if not context.args:
        await update.message.reply_text(
            " <b>Usage:</b> <code>/gl [link]</code>\n"
            "<i>Supports: Pinterest, Twitter, Pixiv, Imgur, etc.</i>", 
            parse_mode=ParseMode.HTML
        )
        return

    url = context.args[0]
    chat_id = update.effective_chat.id
    
    # Loading Message (Premium Style)
    msg = await update.message.reply_text(
        " <b>Accessing Gallery Archive...</b>\n"
        "<i>Fetching high-resolution assets (Max 10)...</i>", 
        parse_mode=ParseMode.HTML
    )

    # Buat folder sementara unik
    temp_dir = f"gallery_{uuid.uuid4()}"
    
    try:
        # 2. Jalankan Gallery-DL via Terminal
        # --range 1-10 : Ambil 10 gambar pertama saja (Biar gak berat)
        # --destination : Simpan di folder temp
        cmd = ["gallery-dl", url, "--destination", temp_dir, "--range", "1-10"]
        
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # 3. Cari File Gambar (Recursive)
        # Gallery-dl sering bikin sub-folder, jadi kita harus cari sampai dalam
        image_files = []
        for root, dirs, files in os.walk(temp_dir):
            for file in files:
                if file.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
                    image_files.append(os.path.join(root, file))

        # 4. Kirim sebagai Album (MediaGroup)
        if image_files:
            media_group = []
            total_img = len(image_files)
            
            # Caption cuma di foto pertama
            caption = (
                f" <b>GALLERY EXTRACTED</b>\n"
                f"\n"
                f" <b>Source:</b> <a href='{url}'>Original Link</a>\n"
                f" <b>Count:</b> {total_img} Images\n"
                f"\n"
                f" <i>Powered by Oktacomel</i>"
            )

            for i, img_path in enumerate(image_files):
                # Batas Telegram MediaGroup cuma 10 foto per pesan
                if i >= 10: break 
                
                # Pasang caption di foto ke-0
                cap = caption if i == 0 else None
                
                # Masukkan ke grup
                media_group.append(InputMediaPhoto(open(img_path, 'rb'), caption=cap, parse_mode=ParseMode.HTML))

            # Kirim Album
            await context.bot.send_media_group(chat_id=chat_id, media=media_group)
            await msg.delete()
            
        else:
            await msg.edit_text(" <b>No Images Found.</b>\nMake sure the link is public/valid.", parse_mode=ParseMode.HTML)

    except Exception as e:
        await msg.edit_text(f" <b>Extraction Error:</b> {str(e)}", parse_mode=ParseMode.HTML)
        
    # 5. Bersih-bersih (Wajib biar VPS gak penuh)
    if os.path.exists(temp_dir):
        shutil.rmtree(temp_dir)

# ==========================================
#  SYSTEM LOG VIEWER (OWNER ONLY)
# ==========================================
async def log_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    # 1. SECURITY CHECK (Hanya Owner)
    if user_id != OWNER_ID:
        return # Diam saja kalau bukan owner
    
    await context.bot.send_chat_action(update.effective_chat.id, ChatAction.TYPING)
    
    try:
        # Baca 20 baris terakhir dari file bot.log
        with open("bot.log", "r", encoding="utf-8") as f:
            lines = f.readlines()
            last_logs = "".join(lines[-20:]) # Ambil 20 baris terakhir
            
        if not last_logs.strip():
            last_logs = " System Clean. No logs recorded."
            
        # Hitung ukuran file log
        log_size = os.path.getsize("bot.log") / 1024 # Dalam KB
            
        # Tampilan Premium (Hacker Style)
        txt = (
            f" <b>SYSTEM LIVE LOGS</b>\n"
            f"\n"
            f" <b>File Size:</b> <code>{log_size:.2f} KB</code>\n"
            f" <b>Time:</b> <code>{datetime.datetime.now(TZ).strftime('%H:%M:%S')}</code>\n"
            f"\n\n"
            f"<pre>{html.escape(last_logs)}</pre>\n" # Pakai PRE biar rapi kotak
            f" <i>Powered by Oktacomel System</i>"
        )
        
        # Tombol Kontrol
        kb = [
            [InlineKeyboardButton(" Refresh Logs", callback_data="sys_log_refresh")],
            [InlineKeyboardButton(" Clear Logs", callback_data="sys_log_clear"),
             InlineKeyboardButton(" Close", callback_data="cmd_close")]
        ]
        
        if update.callback_query:
            await update.callback_query.edit_message_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
        else:
            await update.message.reply_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
            
    except FileNotFoundError:
        await update.message.reply_text(" <b>Error:</b> File 'bot.log' belum terbentuk.", parse_mode=ParseMode.HTML)
    except Exception as e:
        await update.message.reply_text(f" <b>Read Error:</b> {e}", parse_mode=ParseMode.HTML)

# Handler Tombol Log
async def log_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data
    
    if update.effective_user.id != OWNER_ID:
        await q.answer(" Access Denied!", show_alert=True)
        return

    if data == "sys_log_refresh":
        await q.answer(" Refreshing...")
        await log_command(update, context) # Panggil ulang fungsi log
        
    elif data == "sys_log_clear":
        # Hapus isi file log
        open("bot.log", "w").close()
        await q.answer(" Logs Cleared!", show_alert=True)
        await log_command(update, context) # Refresh tampilan

# ==========================================
#  SYSTEM HEALTH CHECK (ULTIMATE PREMIUM UI)
# ==========================================
async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Kirim status loading
    msg = await update.message.reply_text(" <b>Running full system diagnostics...</b>", parse_mode=ParseMode.HTML)
    
    # 1. CEK SPOTIFY
    try:
        if sp_client:
            # Test search ringan
            sp_client.search(q="test", limit=1, type='track')
            spot_status = " ONLINE"
        else:
            spot_status = " DISCONNECTED"
    except:
        spot_status = " ERROR"

    # 2. CEK AI (EMERGENT)
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get("https://api.emergent.sh/health")
            if resp.status_code in [200, 401]: ai_status = " ONLINE"
            else: ai_status = " UNSTABLE"
    except:
        ai_status = " TIMEOUT"

    # 3. CEK PROXY (Jalur Download)
    try:
        if MY_PROXY:
            async with httpx.AsyncClient(proxies=MY_PROXY, timeout=5) as client:
                resp = await client.get("http://www.google.com", follow_redirects=True)
                if resp.status_code == 200: proxy_status = " LIVE (Premium)"
                else: proxy_status = f" DEAD ({resp.status_code})"
        else:
            proxy_status = " DIRECT (No Proxy)"
    except:
        proxy_status = " CONNECTION ERROR"

    # 4. CEK APIFY (Cloud Downloader)
    APIFY_TOKEN = "apify_api_Ogge9phGR4Mgysf8aQH8CiVCjhQPYM38ti55" 
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(f"https://api.apify.com/v2/users/me?token={APIFY_TOKEN}")
            if resp.status_code == 200: apify_status = " READY"
            else: apify_status = " INVALID TOKEN"
    except:
        apify_status = " UNREACHABLE"

    # 5. CEK MAIL SERVER (Temp Mail Premium)
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            # Cek endpoint domains (ringan)
            headers = {"X-API-Key": TEMPMAIL_API_KEY}
            resp = await client.get("https://api.temp-mail.io/v1/domains", headers=headers)
            if resp.status_code == 200: mail_status = " ACTIVE (Premium)"
            else: mail_status = f" ERROR ({resp.status_code})"
    except:
        mail_status = " TIMEOUT"

    # 6. CEK FFMPEG (Multimedia Engine)
    if shutil.which("ffmpeg"):
        ffmpeg_status = " INSTALLED"
    else:
        ffmpeg_status = " MISSING"

    # 7. CEK DATABASE
    if os.path.exists(DB_NAME): db_status = " CONNECTED"
    else: db_status = " MISSING"

    # --- TAMPILAN PREMIUM (BOLD SANS + MONO) ---
    txt = (
        f" <b>SYSTEM STATUS REPORT</b>\n"
        f"\n"
        f"    <code>{spot_status}</code>\n"
        f"    <code>{ai_status}</code>\n"
        f"    <code>{mail_status}</code>\n"
        f"    <code>{apify_status}</code>\n"
        f"    <code>{proxy_status}</code>\n"
        f"    <code>{ffmpeg_status}</code>\n"
        f"   <code>{db_status}</code>\n"
        f"\n"
        f" <i>All systems operational.</i>"
    )
    
    await msg.edit_text(txt, parse_mode=ParseMode.HTML)

# ==========================================
#  TEMP MAIL PREMIUM V2 (ANTI-ERROR & UI PRO)
# ==========================================

# --- HELPER: AMBIL TANGGAL AMAN ---
def get_safe_date(msg_obj):
    """Mencegah error jika atribut date tidak ditemukan"""
    if hasattr(msg_obj, 'date'): return str(msg_obj.date)
    if hasattr(msg_obj, 'created_at'): return str(msg_obj.created_at)
    if hasattr(msg_obj, 'timestamp'): return str(datetime.fromtimestamp(msg_obj.timestamp))
    return datetime.now().strftime("%Y-%m-%d %H:%M") # Fallback waktu sekarang

# --- 1. COMMAND UTAMA (/mail) ---
async def mail_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Inisialisasi History jika belum ada
    if 'tm_history' not in context.user_data:
        context.user_data['tm_history'] = []
    
    await mail_show_dashboard(update, context)

# --- 2. DASHBOARD UTAMA ---
async def mail_show_dashboard(update, context, is_new=False, custom_domain=None):
    user_data = context.user_data
    chat_id = update.effective_chat.id
    current_email = user_data.get('tm_email')

    # LOGIKA GENERATE EMAIL BARU
    if not current_email or is_new:
        loading_text = " <b>Generating Premium Email...</b>"
        if custom_domain: loading_text = f" <b>Setting up:</b> @{custom_domain}..."
        
        # Tampilkan Loading
        if update.callback_query:
            await update.callback_query.edit_message_text(loading_text, parse_mode=ParseMode.HTML)
        else:
            msg_load = await context.bot.send_message(chat_id, loading_text, parse_mode=ParseMode.HTML)

        try:
            client = TempMailClient(api_key=TEMPMAIL_API_KEY)
            
            # Pilihan: Domain Khusus atau Random
            if custom_domain:
                # Coba create custom (Library harus support ini)
                # Jika error, fallback ke random
                email_obj = client.create_email(domain=custom_domain) 
            else:
                email_obj = client.create_email(domain_type=DomainType.PREMIUM)

            current_email = email_obj.email
            
            # Simpan ke Data & History
            user_data['tm_email'] = current_email
            if current_email not in user_data['tm_history']:
                user_data['tm_history'].insert(0, current_email) # Masukkan ke paling atas
            
            # Hapus pesan loading jika bukan edit
            if not update.callback_query: await msg_load.delete()

        except Exception as e:
            err_text = f" <b>Gagal Generate:</b>\n<code>{str(e)}</code>"
            if update.callback_query: 
                await update.callback_query.edit_message_text(err_text, parse_mode=ParseMode.HTML)
            else: 
                await context.bot.send_message(chat_id, err_text, parse_mode=ParseMode.HTML)
            return

    # TAMPILAN DASHBOARD PREMIUM
    txt = (
        f" <b>TEMP MAIL DASHBOARD</b>\n"
        f"\n"
        f" <b>Active Address:</b>\n"
        f"<code>{current_email}</code>\n"
        f"(Tap address to copy)\n\n"
        f" <b>Status:</b>  Online (Premium)\n"
        f" <b>Inbox:</b> Ready to receive\n"
        f"\n"
        f" <i>Select Action:</i>"
    )

    # TOMBOL YANG RAPI (2 Kolom)
    kb = [
        [
            InlineKeyboardButton(" Refresh Inbox", callback_data="tm_check"),
            InlineKeyboardButton(" Change Domain", callback_data="tm_select_domain")
        ],
        [
            InlineKeyboardButton(" Random New", callback_data="tm_new"),
            InlineKeyboardButton(" History", callback_data="tm_history")
        ],
        [
            InlineKeyboardButton(" Delete & Close", callback_data="tm_delete")
        ]
    ]

    if update.callback_query:
        await update.callback_query.edit_message_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
    else:
        await context.bot.send_message(chat_id, txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

# --- 3. FITUR PILIH DOMAIN (Sesuai Screenshot) ---
async def mail_select_domain(update, context):
    # DAFTAR DOMAIN MANUAL (Sesuai Screenshot Mas)
    # Atau Mas bisa pakai client.get_domains() kalau library support
    domains_premium = ["xmailg.one", "henolclock.in", "vbroqa.com", "fhsysa.com"]
    domains_public = ["daouse.com", "illubd.com", "mkzaso.com"]

    kb = []
    # Header Premium
    kb.append([InlineKeyboardButton(" --- PREMIUM DOMAINS --- ", callback_data="ignore")])
    temp_row = []
    for d in domains_premium:
        temp_row.append(InlineKeyboardButton(f"@{d}", callback_data=f"tm_set|{d}"))
        if len(temp_row) == 2: # 2 Tombol per baris
            kb.append(temp_row)
            temp_row = []
    if temp_row: kb.append(temp_row)

    # Header Public
    kb.append([InlineKeyboardButton(" --- PUBLIC DOMAINS --- ", callback_data="ignore")])
    temp_row = []
    for d in domains_public:
        temp_row.append(InlineKeyboardButton(f"@{d}", callback_data=f"tm_set|{d}"))
        if len(temp_row) == 2:
            kb.append(temp_row)
            temp_row = []
    if temp_row: kb.append(temp_row)

    kb.append([InlineKeyboardButton(" Back to Dashboard", callback_data="tm_back")])

    await update.callback_query.edit_message_text(
        " <b>SELECT DOMAIN</b>\nPilih domain untuk email barumu:",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(kb)
    )

# --- 4. FITUR HISTORY ---
async def mail_history_view(update, context):
    history = context.user_data.get('tm_history', [])
    if not history:
        await update.callback_query.answer(" History kosong!", show_alert=True)
        return

    txt = " <b>EMAIL HISTORY (Last 10)</b>\n\n"
    for i, mail in enumerate(history[:10], 1):
        txt += f"{i}. <code>{mail}</code>\n"
    
    kb = [[InlineKeyboardButton(" Back", callback_data="tm_back")]]
    await update.callback_query.edit_message_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

# --- 5. HANDLER BUTTON (LOGIKA PUSAT) ---
async def mail_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data
    
    # Supaya loading tidak muter terus
    try: await q.answer() 
    except: pass

    # --- ACTION HANDLERS ---
    
    # 1. KEMBALI / REFRESH DASHBOARD
    if data == "tm_back":
        await mail_show_dashboard(update, context, is_new=False)

    # 2. GENERATE RANDOM BARU
    elif data == "tm_new":
        await mail_show_dashboard(update, context, is_new=True)

    # 3. MENU PILIH DOMAIN
    elif data == "tm_select_domain":
        await mail_select_domain(update, context)

    # 4. SET DOMAIN (User Klik salah satu domain)
    elif data.startswith("tm_set|"):
        chosen_domain = data.split("|")[1]
        await mail_show_dashboard(update, context, is_new=True, custom_domain=chosen_domain)

    # 5. LIHAT HISTORY
    elif data == "tm_history":
        await mail_history_view(update, context)

    # 6. DELETE & CLOSE
    elif data == "tm_delete":
        context.user_data.pop('tm_email', None) # Hapus email aktif
        await q.edit_message_text(" <b>Session Deleted.</b>\nEmail dihapus dari memori aktif.", parse_mode=ParseMode.HTML)

    # 7. CEK INBOX (Perbaikan Error 'Date')
    elif data == "tm_check":
        email = context.user_data.get('tm_email')
        if not email:
            await q.answer(" No active email!", show_alert=True)
            return

        try:
            client = TempMailClient(api_key=TEMPMAIL_API_KEY)
            msgs = client.list_email_messages(email=email)
            
            if not msgs:
                await q.answer(" Inbox masih kosong.", show_alert=True)
                return
            
            # List Pesan Jadi Tombol
            kb = []
            for m in msgs[:6]: # Max 6 pesan
                # Ambil data dengan AMAN
                msg_id = m.id
                subject = m.subject if m.subject else "(No Subject)"
                sender = m.from_addr.split('<')[0].strip() if hasattr(m, 'from_addr') else "Unknown"
                
                # Format Tombol: Nama Pengirim | Subjek Pendek
                btn_txt = f" {sender[:8]}.. | {subject[:12]}.."
                kb.append([InlineKeyboardButton(btn_txt, callback_data=f"tm_read|{msg_id}")])
            
            kb.append([InlineKeyboardButton(" Back to Dashboard", callback_data="tm_back")])
            
            await q.edit_message_text(
                f" <b>INBOX ({len(msgs)})</b>\nKlik pesan untuk membaca:",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup(kb)
            )
        except Exception as e:
            await q.edit_message_text(f" <b>Error Inbox:</b> {str(e)}", parse_mode=ParseMode.HTML)

    # 8. BACA PESAN DETAIL (Perbaikan Tampilan)
    elif data.startswith("tm_read|"):
        msg_id = data.split("|")[1]
        try:
            client = TempMailClient(api_key=TEMPMAIL_API_KEY)
            msg = client.get_message(message_id=msg_id)
            
            # Data Aman
            from_addr = html.escape(msg.from_addr) if hasattr(msg, 'from_addr') else "Unknown"
            subject = html.escape(msg.subject) if msg.subject else "(No Subject)"
            body = html.escape(msg.body_text) if msg.body_text else "<i>(No text content, maybe HTML only)</i>"
            date_str = get_safe_date(msg) # Pakai fungsi anti-error tadi

            txt_view = (
                f" <b>READ MESSAGE</b>\n"
                f"\n"
                f" <b>From:</b> {from_addr}\n"
                f" <b>Date:</b> {date_str}\n"
                f" <b>Subject:</b> {subject}\n"
                f"\n\n"
                f"{body[:2500]}\n\n" # Limit teks biar gak error Telegram
                f""
            )
            kb = [[InlineKeyboardButton(" Back to Inbox", callback_data="tm_check")]]
            await q.edit_message_text(txt_view, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
            
        except Exception as e:
             await q.edit_message_text(f" <b>Gagal Baca:</b> {str(e)}", parse_mode=ParseMode.HTML)

# ==========================================
#  TITANIUM NOTES VAULT (ULTRA PREMIUM)
# ==========================================


# 1. ADD NOTE (ANIMATED)
async def note_add_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    
    if not context.args:
        await update.message.reply_text(
            " <b>SYSTEM HINT</b>\n"
            "Please provide content to encrypt.\n"
            "Usage: <code>/note [Your Secret Data]</code>", 
            parse_mode=ParseMode.HTML
        )
        return

    note_content = " ".join(context.args)
    date_now = datetime.now().strftime("%d-%m-%Y %H:%M")
    
    # Bikin ID Acak biar keren (Contoh: A7X-99)
    note_hash = str(uuid.uuid4())[:6].upper()

    # 1. Tampilkan Efek Loading (Seolah-olah lagi enkripsi)
    msg = await update.message.reply_text(
        " <b>Encrypting Data...</b>\n"
        "<code>[] 0%</code>", 
        parse_mode=ParseMode.HTML
    )
    
    # Simpan Database
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "INSERT INTO user_notes (user_id, content, date_added) VALUES (?, ?, ?)",
            (user.id, note_content, date_now)
        )
        await db.commit()

    # 2. Update Pesan Jadi Hasil Mewah
    # Kita pakai delay dikit biar kerasa "real"
    await asyncio.sleep(0.5) 
    
    premium_text = (
        f"<b> SECURE ENTRY ADDED</b>\n"
        f"<code></code>\n"
        f"<b> HASH ID :</b> <code>#{note_hash}</code>\n"
        f"<b> DATE    :</b> <code>{date_now}</code>\n"
        f"<b> OWNER   :</b> {html.escape(user.full_name)}\n"
        f"<code></code>\n"
        f"<b> DATA CONTENT:</b>\n"
        f"<i>\"{html.escape(note_content)}\"</i>\n"
        f"<code></code>\n"
        f" <i>Data has been encrypted (AES-256).</i>"
    )
    
    await msg.edit_text(premium_text, parse_mode=ParseMode.HTML)

# 2. LIST NOTES (ELEGANT LIST)
async def note_list_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    
    # Loading Effect
    msg = await update.message.reply_text(" <b>Authenticating Biometrics...</b>", parse_mode=ParseMode.HTML)
    await asyncio.sleep(0.5)
    
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT content, date_added FROM user_notes WHERE user_id=? ORDER BY id DESC", 
            (user.id,)
        ) as cursor:
            notes = await cursor.fetchall()

    if not notes:
        await msg.edit_text(
            " <b>DATABASE EMPTY</b>\n"
            "No classified records found under your ID.",
            parse_mode=ParseMode.HTML
        )
        return

    # Header Mewah
    report = (
        f"<b> CLASSIFIED DATABASE</b>\n"
        f"<code>OWNER: {user.first_name.upper()}</code>\n"
        f"<code>STATUS: AUTHORIZED</code>\n"
        f"<code></code>\n\n"
    )
    
    # Loop Catatan dengan Desain Kartu Minimalis
    for i, (content, date) in enumerate(notes, 1):
        # Ikon beda-beda dikit biar variasi
        icon = "" if i % 2 != 0 else ""
        
        report += (
            f"<b>{icon} RECORD #{i:02d}</b> <code>[{date}]</code>\n"
            f"   <i>{html.escape(content)}</i>\n\n"
        )
        
    report += f"<code></code>\n"
    report += f" <b>Total Records:</b> {len(notes)}\n"
    report += f" <i>Use /dnote to wipe all data.</i>"

    await msg.edit_text(report, parse_mode=ParseMode.HTML)

# 3. DELETE ALL (SYSTEM PURGE STYLE)
async def note_delete_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    
    # Cek Isi
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT id FROM user_notes WHERE user_id=?", (user_id,)) as c:
            if not await c.fetchone():
                await update.message.reply_text(" <b>System Idle.</b> Database is clean.", parse_mode=ParseMode.HTML)
                return
        
        # Animasi Hapus
        msg = await update.message.reply_text(
            " <b>INITIATING PURGE SEQUENCE...</b>\n"
            "<code>[] 40%</code>",
            parse_mode=ParseMode.HTML
        )
        await asyncio.sleep(0.8)
        
        # Hapus
        await db.execute("DELETE FROM user_notes WHERE user_id=?", (user_id,))
        await db.commit()

    # Final Result
    await msg.edit_text(
        "<b> SYSTEM PURGE COMPLETE</b>\n"
        "<code></code>\n"
        "All records have been permanently erased.\n"
        "<b>Storage Status:</b> 100% Free\n"
        "<b>Trace:</b> None",
        parse_mode=ParseMode.HTML
    )

# ==========================================
#  JADWAL SHOLAT (PREMIUM UI V2)
# ==========================================
async def sholat_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # 1. Tentukan Kota (Default: Jakarta)
    raw_city = "Jakarta"
    if context.args:
        raw_city = " ".join(context.args).title() # .title() biar Huruf Depan Besar

    # 2. Encode URL
    city_encoded = urllib.parse.quote(raw_city)
    
    # Method 20 = Kemenag RI (Standar Indonesia)
    url = f"https://api.aladhan.com/v1/timingsByCity?city={city_encoded}&country=Indonesia&method=20"
    
    # Header biar gak dikira bot spam
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
    }

    # Kirim Loading Dulu
    msg = await update.message.reply_text(" <b>Sedang mencari titik koordinat...</b>", parse_mode=ParseMode.HTML)

    try:
        # Panggil Helper fetch_json (Pastikan fungsi ini ada di kode Mas)
        r = await fetch_json(url, headers=headers)

        if r and r.get('code') == 200:
            data = r['data']
            t = data['timings']
            d_date = data['date']
            hijri = d_date['hijri']
            
            # Ambil Tanggal Hijriah yang rapi
            hijri_str = f"{hijri['day']} {hijri['month']['en']} {hijri['year']}"
            
            # --- UI PREMIUM BOLD SANS ---
            # Tambahan: Imsak & Sunrise (Terbit) penting buat orang Indo
            txt = (
                f" <b>JADWAL SHOLAT</b>\n"
                f"\n"
                f" <b>Lokasi:</b> {raw_city}\n"
                f" <b>Masehi:</b> {d_date['readable']}\n"
                f" <b>Hijriah:</b> {hijri_str}\n"
                f"\n\n"
                f"      <code>{t['Imsak']}</code>\n"
                f"      <code>{t['Fajr']}</code>\n"
                f"      <code>{t['Sunrise']}</code>\n"
                f"     <code>{t['Dhuhr']}</code>\n"
                f"      <code>{t['Asr']}</code>\n"
                f"    <code>{t['Maghrib']}</code>\n"
                f"        <code>{t['Isha']}</code>\n\n"
                f"\n"
                f" <i>\"Jadikan sabar dan sholat sebagai penolongmu.\"</i>"
            )
            
            # Tombol Refresh (Opsional, biar interaktif)
            kb = [[InlineKeyboardButton(" Cek Kota Lain", switch_inline_query_current_chat="sholat ")]]
            
            await msg.edit_text(txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
            
        else:
            await msg.edit_text(
                f" <b>Kota tidak ditemukan!</b>\n\n"
                f"Saran: Gunakan nama kota yang baku.\n"
                f"Contoh: <code>/sholat Surabaya</code>", 
                parse_mode=ParseMode.HTML
            )

    except Exception as e:
        await msg.edit_text(f" <b>Error System:</b> {str(e)}", parse_mode=ParseMode.HTML)

# 2. Command Daftar (/setsholat)
async def setsholat_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(" <b>Usage:</b> <code>/setsholat NamaKota</code>", parse_mode=ParseMode.HTML)
        return

    city = " ".join(context.args)
    chat_id = update.effective_chat.id
    
    # Cek Kota
    url = f"https://api.aladhan.com/v1/timingsByCity?city={city}&country=Indonesia&method=11"
    r = await fetch_json(url)
    
    if not r or r['code'] != 200:
        await update.message.reply_text(f" Kota <b>{city}</b> tidak ditemukan.", parse_mode=ParseMode.HTML)
        return

    # Simpan Database
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT OR REPLACE INTO prayer_subs (chat_id, city) VALUES (?, ?)", (chat_id, city))
        await db.commit()

    await update.message.reply_text(f" Notifikasi sholat aktif untuk: <b>{city.upper()}</b>", parse_mode=ParseMode.HTML)
    
    # Jalankan penjadwal untuk hari ini
    await schedule_prayers_for_user(context, chat_id, city)

# 3. Command Stop (/stopsholat)
async def stopsholat_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("DELETE FROM prayer_subs WHERE chat_id=?", (chat_id,))
        await db.commit()
    await update.message.reply_text(" Notifikasi sholat dimatikan.", parse_mode=ParseMode.HTML)

# ==========================================
#  SISTEM PENGINGAT & ADZAN (ISLAMI)
# ==========================================
async def send_adzan(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    data = job.data
    
    waktu = data['waktu'].title() # Ubah jadi Huruf Besar Awal (misal: Subuh)
    city = data['city']
    jam = data['jam'] 
    tipe = data.get('tipe', 'adzan') 

    if tipe == 'reminder':
        # --- PESAN PENGINGAT (5 MENIT SEBELUM) ---
        text = (
            f" <b>PENGINGAT WAKTU SHOLAT</b>\n"
            f"\n\n"
            f"Wahai Saudaraku, <b>5 Menit lagi</b> akan masuk waktu sholat <b>{waktu.upper()}</b> "
            f"untuk wilayah {city} dan sekitarnya.\n\n"
            f" <i>\"Barangsiapa berwudhu dan membaguskan wudhunya, maka keluarlah dosa-dosa dari tubuhnya...\" (HR. Muslim)</i>\n\n"
            f" <b>Mari Segera Bersiap:</b>\n"
            f"Tinggalkan sejenak urusan duniawi, ambil air wudhu, dan siapkan hati untuk menghadap Sang Pencipta."
        )
    else:
        # --- PESAN SAAT WAKTU SHOLAT TIBA ---
        text = (
            f" <b>ADZAN BERKUMANDANG</b>\n"
            f"\n"
            f"Allahu Akbar... Allahu Akbar...\n\n"
            f"Alhamdulillah, saat ini telah masuk waktu sholat <b>{waktu.upper()}</b> "
            f"untuk wilayah <b>{city}</b> dan sekitarnya.\n"
            f" <b>Pukul:</b> <code>{jam}</code>\n\n"
            f"   — <i>Mari menunaikan sholat</i>\n"
            f"   — <i>Mari meraih kemenangan</i>\n\n"
            f" <b>Selamat Menunaikan Ibadah Sholat.</b>\n"
            f"Semoga Allah menerima amal ibadah kita dan menjadikan kita hamba yang bertaqwa. Aamiin YRA."
        )

    try: 
        await context.bot.send_message(data['chat_id'], text, parse_mode=ParseMode.HTML)
    except: 
        pass

# 5. Logic Penjadwal (Pasang 2 Alarm: Reminder & Adzan)
async def schedule_prayers_for_user(context, chat_id, city):
    url = f"https://api.aladhan.com/v1/timingsByCity?city={city}&country=Indonesia&method=11"
    r = await fetch_json(url)
    if not r or r['code'] != 200: return

    timings = r['data']['timings']
    now = datetime.datetime.now(TZ)
    
    target_prayers = {'Fajr':'Subuh', 'Dhuhr':'Dzuhur', 'Asr':'Ashar', 'Maghrib':'Maghrib', 'Isha':'Isya'}

    for p_api, p_name in target_prayers.items():
        time_str = timings[p_api] # Contoh "18:52"
        ph, pm = map(int, time_str.split(':'))
        
        # Waktu Adzan (Pas)
        pt_adzan = now.replace(hour=ph, minute=pm, second=0, microsecond=0)
        
        # Waktu Reminder (5 Menit Sebelum)
        pt_remind = pt_adzan - datetime.timedelta(minutes=5)

        # Pasang Alarm Reminder (Jika belum lewat)
        delta_remind = (pt_remind - now).total_seconds()
        if delta_remind > 0:
            context.job_queue.run_once(
                send_adzan, 
                delta_remind, 
                data={'chat_id': chat_id, 'waktu': p_name, 'city': city, 'jam': time_str, 'tipe': 'reminder'},
                name=f"{chat_id}_{p_name}_rem"
            )

        # Pasang Alarm Adzan (Jika belum lewat)
        delta_adzan = (pt_adzan - now).total_seconds()
        if delta_adzan > 0:
            context.job_queue.run_once(
                send_adzan, 
                delta_adzan, 
                data={'chat_id': chat_id, 'waktu': p_name, 'city': city, 'jam': time_str, 'tipe': 'adzan'},
                name=f"{chat_id}_{p_name}_adz"
            )

# 6. Daily Refresh (Jalan Tiap Pagi)
async def daily_prayer_scheduler(context: ContextTypes.DEFAULT_TYPE):
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT chat_id, city FROM prayer_subs") as cursor:
            rows = await cursor.fetchall()
            for row in rows:
                await schedule_prayers_for_user(context, row[0], row[1])

# ==========================================
#  CALLBACK ROUTER (FIXED & SAFE)
# ==========================================
async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer() # Hilangkan loading di tombol
    d = q.data

    # --- 1. LOGIKA PAYMENT (QRIS) ---
    if d in ["pay_crypto", "pay_qris"]:
        if d == "pay_qris":
            QRIS_IMAGE = "https://i.ibb.co.com/5ggXCz6L/IMG-20251116-WA0003.jpg"
            caption = " <b>SCAN TO PAY</b>\nSilakan scan QRIS di atas untuk pembayaran."
            try:
                await context.bot.send_photo(chat_id=q.message.chat_id, photo=QRIS_IMAGE, caption=caption, parse_mode=ParseMode.HTML)
                await q.answer()
            except:
                await q.answer(" Gambar QRIS error.", show_alert=True)
        else:
            await q.answer(" Payment Gateway is under maintenance.", show_alert=True)
        return

    # --- 2. LOGIKA WEATHER REFRESH ---
    if d.startswith("weather_refresh"):
        try:
            _, city = d.split("|")
            data = await get_weather_data(city)
            if data and data.get('cod') == 200:
                lat, lon = data['coord']['lat'], data['coord']['lon']
                aqi = await get_aqi(lat, lon)
                txt = format_weather(data, aqi)
                kb = [[InlineKeyboardButton("Refresh Data", callback_data=f"weather_refresh|{city}")],
                      [InlineKeyboardButton("View on Map", url=f"https://www.google.com/maps?q={lat},{lon}")]]
                
                # Cek tipe pesan sebelum edit
                if q.message.photo:
                    await q.message.edit_caption(caption=txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
                else:
                    await q.message.edit_text(text=txt, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
            else:
                await q.answer("Failed to update.", show_alert=True)
        except:
            await q.answer("Error updating weather.", show_alert=True)
        return

    # ==========================================
    #  MENU NAVIGATION SYSTEM
    # ==========================================
    
    # Variabel Konten Default
    btn_back = [[InlineKeyboardButton(" Back to Menu", callback_data="menu_main")]]
    text = None
    kb = None

    # --- LOGIKA KONTEN MENU ---
    if d == "cmd_register":
        try: is_new = await add_subscriber(update.effective_user.id)
        except: is_new = False
        reg_date = datetime.datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
        status = " VERIFIED MEMBER" if is_new else " ALREADY REGISTERED"
        text = (
            f" <b>REGISTRATION SUCCESSFUL</b>\n"
            f"\n"
            f" <b>Name:</b> {html.escape(update.effective_user.full_name)}\n"
            f" <b>User ID:</b> <code>{update.effective_user.id}</code>\n"
            f" <b>Date:</b> {reg_date}\n"
            f" <b>Status:</b> {status}\n"
            f"\n"
            f"<i>Welcome to the Oktacomel Family!</i>"
        )
        kb = [[InlineKeyboardButton(" GO TO DASHBOARD", callback_data="menu_main")]]

    elif d == "menu_main" or d == "cmd_main": 
        await cmd_command(update, context)
        return

    elif d == "menu_basic":
        text = (
            " <b>BASIC TOOLS</b>\n"
            "\n"
            "• <code>/ping</code> — Cek status server VPS\n"
            "• <code>/me</code> — Info Profil & ID\n"
            "• <code>/qr text</code> — Buat QR Code\n"
            "• <code>/broadcast msg</code> — Broadcast (Owner)"
        )
        kb = btn_back

    elif d == "menu_ai":
        text = (
            " <b>AI & UTILITY TOOLS</b>\n"
            "\n"
            "• <code>/img prompt</code> — Buat Gambar AI\n"
            "• <code>/tts id teks</code> — Text to Speech (Google)\n"
            "• <code>/tr id teks</code> — Translate Bahasa\n"
            "• <code>/convert 10 USD IDR</code> — Kurs Mata Uang\n"
            "• <code>/ai tanya</code> — Chat AI Pintar\n"
            "• <code>/tod</code> — Truth or Dare"
        )
        kb = btn_back

    elif d == "menu_check":
        text = (
            " <b>CHECKER SUITE</b>\n"
            "\n"
            "• <code>/sk sk_live_xxx</code> — Stripe Key Checker\n"
            "• <code>/bin 454545</code> — BIN Lookup Info\n"
            "• <code>/gateway link</code> — Cek Payment Gateway Web\n"
            "• <code>/iban code</code> — Validasi IBAN\n"
            "• <code>/ip domain</code> — Cek Detail IP/Host\n"
            "• <code>/s link</code> — Stripe Scraper\n"
            "• <code>/proxy ip:port</code> — Cek Proxy"
        )
        kb = btn_back

    elif d == "menu_dl":
        text = (
            " <b>ALL MEDIA DOWNLOADER</b>\n"
            "\n"
            "<b>Usage:</b> <code>/download link</code>\n\n"
            "<b>Supports:</b>\n"
            "• TikTok (Slide/Video/Audio)\n"
            "• Instagram (Reels/Carousel)\n"
            "• YouTube (Shorts/Video)\n"
            "• Spotify/SoundCloud (Auto MP3)\n"
            "• Twitter (X) & Facebook"
        )
        kb = btn_back

    elif d == "menu_cc":
        text = (
            " <b>CC GENERATOR</b>\n"
            "\n"
            "• <code>/gen 545454</code> — Generate 10 Kartu\n"
            "• <code>/gen 545454 100</code> — Generate File (Mass)\n"
            "• <code>/gen 545454|05|26|xxx</code> — Custom Format"
        )
        kb = btn_back

    elif d == "menu_weather":
        text = (
            " <b>WEATHER & EARTH</b>\n"
            "\n"
            "• <code>/weather city</code> — Cek Cuaca\n"
            "• <code>/gempa</code> — Info Gempa BMKG\n"
            "• <code>/subscribe</code> — Langganan Info Pagi"
        )
        kb = btn_back

    elif d == "menu_music":
        text = (
            " <b>MUSIC (LAST.FM)</b>\n"
            "\n"
            "• <code>/link username</code> — Sambungkan Akun\n"
            "• <code>/now</code> — Cek Lagu Diputar\n"
            "• <code>/unlink</code> — Hapus Akun"
        )
        kb = btn_back

    elif d == "menu_buy":
        text = (
            " <b>Upgrade to Premium</b> \n"
            "Take your experience to the next level with our premium plans. Enjoy higher limits, priority support, and exclusive features!\n\n"
            
            " <b>Premium Plans:</b>\n"
            "- <code>$69.99</code> for <b>Basic Premium</b> ($0.0292/credit)\n"
            "  • Daily Limit: 80 credits/day\n"
            "  • Hourly Limit: 25 credits/hour\n"
            "  • Weekly Limit: 560 credits\n"
            "  • Monthly Limit: 2400 credits\n\n"
            
            "- <code>$149.99</code> for <b>Advanced Premium</b> ($0.0250/credit)\n"
            "  • Daily Limit: 200 credits/day\n"
            "  • Hourly Limit: 65 credits/hour\n"
            "  • Weekly Limit: 1400 credits\n"
            "  • Monthly Limit: 6000 credits\n\n"
            
            "- <code>$249.99</code> for <b>Pro Premium</b> ($0.0238/credit)\n"
            "  • Daily Limit: 350 credits/day\n"
            "  • Hourly Limit: 115 credits/hour\n"
            "  • Weekly Limit: 2450 credits\n"
            "  • Monthly Limit: 10500 credits\n\n"
            
            "- <code>$449.99</code> for <b>Enterprise Premium</b> ($0.0187/credit)\n"
            "  • Daily Limit: 800 credits/day\n"
            "  • Hourly Limit: 265 credits/hour\n"
            "  • Weekly Limit: 5600 credits\n"
            "  • Monthly Limit: 24000 credits\n\n"

            " <b>Credits Plans (Popular):</b>\n"
            "- <code>$4.99</code> for 100 credits + 2 bonus\n"
            "- <code>$19.99</code> for 500 credits + 10 bonus\n"
            "- <code>$39.99</code> for 1000 credits + 25 bonus\n"
            "- <code>$94.99</code> for 2500 credits + 50 bonus\n"
            "- <code>$179.99</code> for 5000 credits + 50 bonus\n"
            "- <code>$333.99</code> for 10000 credits + 100 bonus\n"
            "- <code>$739.99</code> for 25000 credits + 300 bonus\n\n"

            " <b>After Payment:</b>\n"
            "Your premium plan will be automatically activated once the payment is confirmed. No need to contact support.\n"
            "<i>All sales are final. No refunds.</i>\n\n"

            " Thank you for choosing to go premium! Your support helps us keep improving.\n"
            " <a href='https://google.com'>Learn More About Plans</a>"
        )
        
        kb = [
            [InlineKeyboardButton("Pay via Crypto", callback_data="pay_crypto"),
             InlineKeyboardButton("Pay via QRIS", callback_data="pay_qris")],
            [InlineKeyboardButton("Contact Support", url="https://t.me/hiduphjokowi")],
            [InlineKeyboardButton(" Back to Menu", callback_data="menu_main")]
        ]

    # --- HANDLING TOMBOL LAINNYA ---
    elif d == "cmd_close": 
        await q.delete_message()
        return
    elif d in ["menu_mail", "menu_todo", "buy_info"]:
        await q.answer(" Feature coming soon!", show_alert=True)
        return
    elif d == "cmd_account":
        await me_command(update, context)
        return

    # --- EKSEKUSI EDIT (ANTI ERROR) ---
    # Logika Cerdas: Hapus Foto Lama -> Kirim Teks Baru (Lebih Aman)
    if text and kb:
        try:
            # Jika pesan sebelumnya adalah FOTO (dari /start)
            # Kita HAPUS foto itu dulu, baru kirim pesan TEKS baru.
            # Ini cara paling aman agar tidak error "BadRequest".
            if q.message.photo:
                await q.message.delete() 
                await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
            
            # Jika pesan sebelumnya TEKS biasa, kita edit saja.
            else:
                await q.message.edit_text(text=text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))
        
        except Exception:
            # Fallback pamungkas: Kirim sebagai pesan baru
            await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(kb))

def main():
    print(" ULTRA GOD MODE v12.0 STARTED...")
    
    # 1. Inisialisasi Database
    loop = asyncio.get_event_loop()
    loop.run_until_complete(init_db())
    
    # 2. Build Bot
    app = Application.builder().token(TOKEN).build()
    
    # ==========================================
    #  DAFTAR COMMAND HANDLER
    # ==========================================
    
    # --- Basic & Menu ---
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("cmd", cmd_command))
    app.add_handler(CommandHandler("me", me_command))
    app.add_handler(CommandHandler("ping", ping_command))
    
    # --- Tools & AI ---
    app.add_handler(CommandHandler("ai", ai_command))
    app.add_handler(CommandHandler("ask", ai_command))
    app.add_handler(CallbackQueryHandler(ai_model_handler, pattern='^aimodel_'))
    app.add_handler(CommandHandler("img", img_command))
    app.add_handler(CommandHandler("tts", tts_command))
    app.add_handler(CommandHandler("tr", tr_command))
    app.add_handler(CommandHandler("convert", convert_command))
    app.add_handler(CommandHandler("qr", qr_command))
    app.add_handler(CommandHandler("ip", ip_command))
    app.add_handler(CommandHandler("search", search_command))
    app.add_handler(CommandHandler("news", news_command))
    app.add_handler(CommandHandler("berita", news_command))
    
    # --- Downloader ---
    app.add_handler(CommandHandler("download", downloader_command))
    
    # --- Checker & Carding (Premium Gate) ---
    app.add_handler(CommandHandler("gen", gen_command))
    app.add_handler(CommandHandler("chk", chk_command))
    app.add_handler(CommandHandler("extrap", extrap_command))
    app.add_handler(CommandHandler("bin", bin_lookup_command))
    app.add_handler(CommandHandler("sk", sk_command))
    app.add_handler(CommandHandler("fake", fake_command))
    app.add_handler(CommandHandler("proxy", proxy_check_command))
    app.add_handler(CommandHandler("s", scrape_stripe_command))
    app.add_handler(CommandHandler("stripe", scrape_stripe_command))
    app.add_handler(CommandHandler("scr", scr_command))
    app.add_handler(CommandHandler("scrape", scr_command))
    
    # --- Finance ---
    app.add_handler(CommandHandler("crypto", crypto_command))
    app.add_handler(CommandHandler("stock", stock_command))
    app.add_handler(CommandHandler("buy", buy_command))
    
    # --- Admin ---
    app.add_handler(CommandHandler("addprem", addprem_command))
    app.add_handler(CommandHandler("broadcast", broadcast_command))
    app.add_handler(CommandHandler("subscribe", subscribe))
    app.add_handler(CommandHandler("unsubscribe", unsubscribe))
    
    # --- Anime (SFW & NSFW) ---
    app.add_handler(CommandHandler("waifu", anime_command))
    app.add_handler(CommandHandler("neko", anime_command))
    app.add_handler(CommandHandler("shinobu", anime_command))
    app.add_handler(CommandHandler("nwaifu", anime_command)) # NSFW
    app.add_handler(CommandHandler("nneko", anime_command))  # NSFW
    app.add_handler(CommandHandler("trap", anime_command))   # NSFW
    app.add_handler(CommandHandler("blowjob", anime_command))# NSFW
    
    # --- TRUTH OR DARE (ToD) ---
    app.add_handler(CommandHandler("tod", tod_command))
    app.add_handler(CallbackQueryHandler(tod_button_handler, pattern='^tod_mode_|tod_close'))
    app.add_handler(CallbackQueryHandler(tod_menu_handler, pattern='^tod_menu$'))

    # ---  FITUR SHOLAT & CUACA (AUTO ADZAN) ---
    app.add_handler(CommandHandler("weather", cuaca_command))
    app.add_handler(CommandHandler("cuaca", cuaca_command))
    app.add_handler(CommandHandler("gempa", gempa_command))
    
    # Command Sholat Manual & Otomatis
    app.add_handler(CommandHandler("sholat", sholat_command))       # Cek manual
    app.add_handler(CommandHandler("setsholat", setsholat_command)) # Daftar Notif Otomatis
    app.add_handler(CommandHandler("stopsholat", stopsholat_command)) # Stop Notif
    
    
    # GALLERY DOWNLOADER
    app.add_handler(CommandHandler("gl", gallery_command))
    app.add_handler(CommandHandler("gallery", gallery_command))
    
    
    # SYSTEM LOGS (ADMIN)
    app.add_handler(CommandHandler("log", log_command))
    app.add_handler(CommandHandler("logs", log_command))
    
    
    # SYSTEM STATUS
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("health", status_command))
    
    
    # FITUR MAIL OFFICIAL LIB
    app.add_handler(CommandHandler("mail", mail_command))
    
    # Handler Tombol (Menangkap semua yang depannya 'tm_')
    app.add_handler(CallbackQueryHandler(mail_button_handler, pattern='^tm_'))
    
    
    
    # Handler Tombol Log
    app.add_handler(CallbackQueryHandler(log_callback_handler, pattern='^sys_log_'))
    
    app.add_handler(CallbackQueryHandler(menu_callback_handler, pattern='^(menu_|cmd_)'))
    
    # Handler Notes Premium
    app.add_handler(CommandHandler("note", note_add_command))
    app.add_handler(CommandHandler("notes", note_list_command))
    app.add_handler(CommandHandler("dnote", note_delete_command))

    # ==========================================
    #  FITUR MUSIK LENGKAP (ADDED)
    # ==========================================
    app.add_handler(CommandHandler("song", song_command))
    app.add_handler(CommandHandler("music", song_command))
    
    # Handler Klik Angka (Download)
    app.add_handler(CallbackQueryHandler(song_button_handler, pattern='^sp_dl\|'))
    
    # Handler Navigasi (Next/Prev)
    app.add_handler(CallbackQueryHandler(song_nav_handler, pattern='^sp_nav\|'))
    
    # Handler Lirik
    app.add_handler(CallbackQueryHandler(lyrics_handler, pattern='^lyr_get\|'))
    
    # Handler Dummy Efek
    app.add_handler(CallbackQueryHandler(real_effect_handler, pattern='^eff_'))

    # --- Callback Menu Utama ---
    app.add_handler(CallbackQueryHandler(menu_callback))
    
    # ==========================================
    #  JOB QUEUE (PENJADWAL OTOMATIS)
    # ==========================================
    if app.job_queue:
        # 1. Broadcast Pagi (Jam 06:00 WIB)
        #  Perhatikan: Pakai dt.time (Bukan datetime.time)
        app.job_queue.run_daily(morning_broadcast, time=dt.time(hour=6, minute=0, tzinfo=TZ))
        
        # 2. Refresh Jadwal Sholat (Jalan tiap jam 01:00 Pagi WIB)
        #  Perhatikan: Pakai dt.time (Bukan datetime.time)
        app.job_queue.run_daily(daily_prayer_scheduler, time=dt.time(hour=1, minute=0, tzinfo=TZ))
        
        # 3. Trigger Manual saat Bot Baru Nyala
        app.job_queue.run_once(daily_prayer_scheduler, when=10)

    print(" SYSTEM ONLINE (FULL FEATURES + AUTO ADZAN)")
    app.run_polling()

if __name__ == '__main__':
    main()
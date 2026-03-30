import os
import re
import json
import subprocess
import threading
import time
import glob
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # .env file is optional; env vars can be set directly

import telebot
from telebot.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton,
)

# ============ CONFIGURATION ============
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
ALLOWED_USERS = [
    int(uid.strip())
    for uid in os.environ.get("ALLOWED_USERS", "").split(",")
    if uid.strip().isdigit()
]
WORKING_DIR = os.path.expanduser("~")
MAX_TIMEOUT = int(os.environ.get("MAX_TIMEOUT", "300"))
CLAUDE_CMD = os.environ.get(
    "CLAUDE_CMD",
    os.path.join(os.environ.get("APPDATA", ""), "npm", "claude.cmd"),
)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_FILE = os.path.join(SCRIPT_DIR, "bot_memory.json")
LOG_FILE = os.path.join(SCRIPT_DIR, "operation_log.json")

# Folder paths
DESKTOP_DIR = os.path.expanduser(os.environ.get("DESKTOP_DIR", os.path.join("~", "Desktop")))
DARI_DESKTOP_DIR = os.path.expanduser(os.environ.get("DARI_DESKTOP_DIR", os.path.join("~", "Desktop", "Dari Desktop")))
D_DRIVE = os.environ.get("D_DRIVE", "D:\\")

# Session storage
SESSIONS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "sessions")
PROJECTS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "projects")

# ============ SAFETY CONFIGURATION ============
# Destructive patterns (Indonesian + English + common commands)
DESTRUCTIVE_PATTERNS = [
    # File/folder deletion
    r'\b(hapus|delete|remove|del|rm)\b',
    r'\b(rmdir|rd\s|shutil\.rmtree)',
    r'\b(bersihkan|clean\s*(up|all)?|wipe)\b',
    r'\b(format\s+[a-zA-Z]:)',
    # Git destructive
    r'\b(git\s+reset\s+--hard)',
    r'\b(git\s+push\s+(-f|--force))',
    r'\b(git\s+checkout\s+\.)',
    r'\b(git\s+clean\s+-',
    r'\b(git\s+branch\s+-[dD])',
    # Process/System
    r'\b(taskkill|kill\s+-9|kill\s+all)\b',
    r'\b(shutdown|restart|reboot)\b',
    r'\b(reg\s+delete|regedit)\b',
    r'\b(format\s+|chkdsk\s+)',
    # Database
    r'\b(DROP\s+(TABLE|DATABASE|SCHEMA))',
    r'\b(TRUNCATE\s)',
    # Overwrite
    r'\b(overwrite|timpa)\b',
]

# System prompt for safe mode
SAFE_SYSTEM_PROMPT = (
    "Kamu adalah asisten yang bekerja melalui Telegram bridge. "
    "SAFETY RULES: "
    "1. JANGAN pernah menghapus file/folder tanpa konfirmasi eksplisit dari user. "
    "2. JANGAN menjalankan perintah destruktif (rm, del, format, git push --force, dll) tanpa peringatan. "
    "3. Selalu tanyakan konfirmasi sebelum operasi yang tidak bisa di-undo. "
    "4. Jika user meminta sesuatu yang destruktif, jelaskan risikonya terlebih dahulu. "
    "Balas dalam bahasa yang sama dengan bahasa pengguna."
)

# Tools allowed in safe mode (restrict dangerous ones)
SAFE_DISALLOWED_TOOLS = [
    "Bash(rm:*)", "Bash(del:*)", "Bash(rmdir:*)",
    "Bash(format:*)", "Bash(taskkill:*)",
    "Bash(git push --force:*)", "Bash(git reset --hard:*)",
    "Bash(shutdown:*)", "Bash(reg delete:*)",
]
# =======================================

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)

# ---- STATE ----
new_conversation = {}
working_dirs = {}
active_sessions = {}
user_locks = {}
safety_modes = {}  # user_id -> "safe" (default) or "full"
pending_confirm = {}  # user_id -> {"text": str, "chat_id": int, "time": float}


def load_state():
    if os.path.exists(MEMORY_FILE):
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_state():
    state = {
        "new_conversation": {str(k): v for k, v in new_conversation.items()},
        "working_dirs": {str(k): v for k, v in working_dirs.items()},
        "active_sessions": {str(k): v for k, v in active_sessions.items()},
        "safety_modes": {str(k): v for k, v in safety_modes.items()},
    }
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def log_operation(user_id, action, details):
    """Log operations for audit trail."""
    entry = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "user_id": user_id,
        "action": action,
        "details": details[:500],
    }
    logs = []
    if os.path.exists(LOG_FILE):
        try:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                logs = json.load(f)
        except Exception:
            pass
    logs.append(entry)
    # Keep last 100 entries
    logs = logs[-100:]
    try:
        with open(LOG_FILE, "w", encoding="utf-8") as f:
            json.dump(logs, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


_state = load_state()
new_conversation = {int(k): v for k, v in _state.get("new_conversation", {}).items()}
working_dirs = {int(k): v for k, v in _state.get("working_dirs", {}).items()}
active_sessions = {int(k): v for k, v in _state.get("active_sessions", {}).items()}
safety_modes = {int(k): v for k, v in _state.get("safety_modes", {}).items()}


def get_work_dir(user_id):
    return working_dirs.get(user_id, WORKING_DIR)


def get_safety_mode(user_id):
    return safety_modes.get(user_id, "safe")


def is_allowed(user_id):
    if not ALLOWED_USERS:
        return True
    return user_id in ALLOWED_USERS


# ---- SAFETY: Destructive Detection ----

def is_destructive(text):
    """Check if the message contains destructive intent."""
    text_lower = text.lower()
    for pattern in DESTRUCTIVE_PATTERNS:
        if re.search(pattern, text_lower):
            return True, pattern
    return False, None


def needs_confirmation(user_id, text):
    """Determine if this message needs confirmation before executing."""
    mode = get_safety_mode(user_id)
    if mode == "full":
        return False  # Full mode: no confirmation needed
    # Safe mode: check for destructive patterns
    destructive, pattern = is_destructive(text)
    return destructive


# ---- MESSAGE UTILS ----

def split_message(text, limit=4096):
    chunks = []
    while len(text) > limit:
        split_at = text.rfind("\n", 0, limit)
        if split_at == -1:
            split_at = limit
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks


def send_long_message(chat_id, text):
    for chunk in split_message(text):
        try:
            bot.send_message(chat_id, chunk, parse_mode="Markdown", disable_web_page_preview=True)
        except Exception:
            bot.send_message(chat_id, chunk, disable_web_page_preview=True)


# ---- KEYBOARDS ----

def main_menu_keyboard():
    mode_icon = "🟢"  # Will be set per-user in the handler
    kb = ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add(
        KeyboardButton("📂 Projects"),
        KeyboardButton("📁 Desktop"),
    )
    kb.add(
        KeyboardButton("💾 Drive D"),
        KeyboardButton("📋 Sessions"),
    )
    kb.add(
        KeyboardButton("📍 Dir Sekarang"),
        KeyboardButton("🔄 Clear Chat"),
    )
    kb.add(
        KeyboardButton("🛡️ Mode: Safe"),
        KeyboardButton("❓ Help"),
    )
    return kb


def main_menu_keyboard_full():
    kb = ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    kb.add(
        KeyboardButton("📂 Projects"),
        KeyboardButton("📁 Desktop"),
    )
    kb.add(
        KeyboardButton("💾 Drive D"),
        KeyboardButton("📋 Sessions"),
    )
    kb.add(
        KeyboardButton("📍 Dir Sekarang"),
        KeyboardButton("🔄 Clear Chat"),
    )
    kb.add(
        KeyboardButton("🔓 Mode: Full"),
        KeyboardButton("❓ Help"),
    )
    return kb


def get_main_menu(user_id):
    if get_safety_mode(user_id) == "full":
        return main_menu_keyboard_full()
    return main_menu_keyboard()


def confirm_keyboard():
    return InlineKeyboardMarkup(row_width=2).add(
        InlineKeyboardButton("✅ Ya, Lanjutkan", callback_data="confirm_yes"),
        InlineKeyboardButton("❌ Batal", callback_data="confirm_no"),
    )


def safety_toggle_keyboard():
    return InlineKeyboardMarkup(row_width=1).add(
        InlineKeyboardButton("🟢 Safe Mode (disarankan)", callback_data="safety:safe"),
        InlineKeyboardButton("🔓 Full Access (tanpa batasan)", callback_data="safety:full"),
    )


def folder_inline_keyboard(folders, prefix, page=0, per_page=8):
    kb = InlineKeyboardMarkup(row_width=1)
    start = page * per_page
    end = start + per_page
    page_folders = folders[start:end]
    for f in page_folders:
        name = os.path.basename(f)
        if len(name) > 45:
            name = name[:42] + "..."
        kb.add(InlineKeyboardButton(f"📁 {name}", callback_data=f"{prefix}:{f}"))
    nav_buttons = []
    if page > 0:
        nav_buttons.append(InlineKeyboardButton("⬅ Prev", callback_data=f"{prefix}_page:{page - 1}"))
    if end < len(folders):
        nav_buttons.append(InlineKeyboardButton("➡ Next", callback_data=f"{prefix}_page:{page + 1}"))
    if nav_buttons:
        kb.row(*nav_buttons)
    kb.add(InlineKeyboardButton("🔙 Menu", callback_data="back_menu"))
    return kb


def session_inline_keyboard(sessions, page=0, per_page=5):
    kb = InlineKeyboardMarkup(row_width=1)
    start = page * per_page
    end = start + per_page
    page_sessions = sessions[start:end]
    for s in page_sessions:
        sid = s["sessionId"]
        short_id = sid[:8]
        cwd_name = os.path.basename(s.get("cwd", ""))
        time_str = time.strftime("%d/%m %H:%M", time.localtime(s.get("startedAt", 0) / 1000))
        label = f"({time_str}) {cwd_name} [{short_id}]"
        kb.add(InlineKeyboardButton(label, callback_data=f"session:{sid}"))
    nav_buttons = []
    if page > 0:
        nav_buttons.append(InlineKeyboardButton("⬅ Prev", callback_data=f"session_page:{page - 1}"))
    if end < len(sessions):
        nav_buttons.append(InlineKeyboardButton("➡ Next", callback_data=f"session_page:{page + 1}"))
    if nav_buttons:
        kb.row(*nav_buttons)
    kb.add(InlineKeyboardButton("🆕 Sesi Baru", callback_data="session:new"))
    kb.add(InlineKeyboardButton("🔙 Menu", callback_data="back_menu"))
    return kb


# ---- FOLDER SCANNING ----

def scan_folders(path):
    folders = []
    try:
        for entry in os.scandir(path):
            if entry.is_dir() and not entry.name.startswith(".") and not entry.name.startswith("$"):
                folders.append(entry.path)
    except (PermissionError, FileNotFoundError):
        pass
    return sorted(folders, key=lambda x: os.path.basename(x).lower())


def scan_project_folders():
    projects = []
    search_dirs = []
    if os.path.exists(DARI_DESKTOP_DIR):
        search_dirs.append(DARI_DESKTOP_DIR)
    if os.path.exists(D_DRIVE):
        search_dirs.append(D_DRIVE)
    for base in search_dirs:
        try:
            for entry in os.scandir(base):
                if not entry.is_dir():
                    continue
                indicators = [".git", "package.json", "requirements.txt", "Cargo.toml",
                             "build.gradle", "pom.xml", "go.mod", "*.sln", "Unity",
                             "Assets", ".code-workspace", "pubspec.yaml"]
                is_project = any(
                    os.path.exists(os.path.join(entry.path, ind)) or
                    glob.glob(os.path.join(entry.path, ind))
                    for ind in indicators
                )
                if is_project:
                    projects.append(entry.path)
        except (PermissionError, FileNotFoundError):
            pass
    return sorted(projects, key=lambda x: os.path.basename(x).lower())


# ---- SESSION MANAGEMENT ----

def list_sessions():
    sessions = []
    if not os.path.exists(SESSIONS_DIR):
        return sessions
    for entry in os.scandir(SESSIONS_DIR):
        if not entry.is_file() or not entry.name.endswith(".json"):
            continue
        try:
            with open(entry.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            sessions.append(data)
        except Exception:
            pass
    sessions.sort(key=lambda x: x.get("startedAt", 0), reverse=True)
    return sessions


# ---- CLAUDE CODE EXECUTION ----

def run_claude_code(chat_id, user_id, user_input, confirmed=False):
    lock = user_locks.get(user_id)
    if lock and lock.locked():
        bot.send_message(chat_id, "⏳ Masih memproses pesan sebelumnya...")
        return

    if user_id not in user_locks:
        user_locks[user_id] = threading.Lock()

    with user_locks[user_id]:
        start_time = time.time()
        bot.send_chat_action(chat_id, "typing")
        status_msg = bot.send_message(chat_id, "⏳ Memproses...")

        try:
            cmd = [
                CLAUDE_CMD, "-p", user_input,
                "--output-format", "text",
            ]

            # Safety mode determines permissions
            mode = get_safety_mode(user_id)
            if mode == "full" or confirmed:
                cmd.append("--dangerously-skip-permissions")
                log_operation(user_id, "execute_full", user_input)
            else:
                # Safe mode: skip permissions but add safety system prompt
                cmd.append("--dangerously-skip-permissions")
                cmd.extend(["--append-system-prompt", SAFE_SYSTEM_PROMPT])
                log_operation(user_id, "execute_safe", user_input)

            # Session handling
            session_id = active_sessions.get(user_id)
            is_new = new_conversation.get(user_id, True)
            if session_id:
                cmd.extend(["--resume", session_id])
            elif not is_new:
                cmd.append("--continue")

            cwd = get_work_dir(user_id)

            result = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=MAX_TIMEOUT, cwd=cwd, env={**os.environ},
            )

            output = result.stdout.strip()
            error = result.stderr.strip()

            try:
                bot.delete_message(chat_id, status_msg.message_id)
            except Exception:
                pass

            if output:
                send_long_message(chat_id, output)
            elif error:
                clean_error = error.strip()
                if "no conversation" in clean_error.lower() or "nothing to continue" in clean_error.lower():
                    new_conversation[user_id] = True
                    active_sessions[user_id] = None
                    save_state()
                    cmd_retry = [CLAUDE_CMD, "-p", user_input, "--output-format", "text"]
                    if mode == "full" or confirmed:
                        cmd_retry.append("--dangerously-skip-permissions")
                    else:
                        cmd_retry.append("--dangerously-skip-permissions")
                        cmd_retry.extend(["--append-system-prompt", SAFE_SYSTEM_PROMPT])
                    result2 = subprocess.run(
                        cmd_retry, capture_output=True, text=True,
                        timeout=MAX_TIMEOUT, cwd=cwd, env={**os.environ},
                    )
                    output2 = result2.stdout.strip()
                    if output2:
                        send_long_message(chat_id, output2)
                    else:
                        bot.send_message(chat_id, "(Tidak ada output)")
                    new_conversation[user_id] = False
                    save_state()
                    return
                elif clean_error:
                    send_long_message(chat_id, f"[stderr]\n{clean_error[:3000]}")
            else:
                bot.send_message(chat_id, "(Tidak ada output)")

            new_conversation[user_id] = False
            save_state()

            # Completion notification
            elapsed = time.time() - start_time
            if elapsed > 5:
                bot.send_message(chat_id, f"✅ Selesai dalam {elapsed:.1f}s")

        except subprocess.TimeoutExpired:
            try:
                bot.delete_message(chat_id, status_msg.message_id)
            except Exception:
                pass
            bot.send_message(chat_id, "⏰ Timeout: Perintah terlalu lama (max 5 menit).")
        except FileNotFoundError:
            try:
                bot.delete_message(chat_id, status_msg.message_id)
            except Exception:
                pass
            bot.send_message(chat_id, "❌ Error: `claude` command tidak ditemukan.")
        except Exception as e:
            try:
                bot.delete_message(chat_id, status_msg.message_id)
            except Exception:
                pass
            bot.send_message(chat_id, f"❌ Error: {str(e)[:2000]}")


# ---- COMMAND HANDLERS ----

@bot.message_handler(commands=["start"])
def cmd_start(message):
    if not is_allowed(message.from_user.id):
        return
    user_id = message.from_user.id
    mode = get_safety_mode(user_id).upper()
    bot.send_message(
        message.chat.id,
        f"*Telegram <-> Claude Code Bridge v3.0*\n\n"
        f"Terhubung langsung ke Claude Code di PC Anda.\n\n"
        f"🛡️ Mode: *{mode}*\n"
        f"- Safe: Konfirmasi otomatis untuk perintah destruktif\n"
        f"- Full: Akses penuh tanpa konfirmasi\n\n"
        f"Gunakan tombol menu atau kirim pesan langsung.",
        parse_mode="Markdown",
        reply_markup=get_main_menu(user_id),
    )


@bot.message_handler(commands=["help"])
def cmd_help(message):
    if not is_allowed(message.from_user.id):
        return
    bot.send_message(
        message.chat.id,
        "*Cara Pakai:*\n"
        "Kirim pesan -> Claude Code memproses di PC.\n\n"
        "*Safety System:*\n"
        "🟢 Safe Mode (default):\n"
        "- Perintah destruktif butuh konfirmasi\n"
        "- Claude diberi system prompt keamanan\n"
        "- Operasi dicatat di log\n\n"
        "🔓 Full Mode:\n"
        "- Semua perintah langsung dieksekusi\n"
        "- Tanpa konfirmasi tambahan\n\n"
        "*Perintah:*\n"
        "/safe - Aktifkan Safe Mode\n"
        "/full - Aktifkan Full Access\n"
        "/mode - Lihat mode saat ini\n"
        "/log - Lihat log operasi terakhir\n"
        "/cd <path> - Ganti direktori\n"
        "/clear - Reset percakapan",
        parse_mode="Markdown",
        reply_markup=get_main_menu(message.from_user.id),
    )


@bot.message_handler(commands=["safe"])
def cmd_safe(message):
    user_id = message.from_user.id
    if not is_allowed(user_id):
        return
    safety_modes[user_id] = "safe"
    save_state()
    log_operation(user_id, "mode_change", "safe")
    bot.send_message(
        message.chat.id,
        "🟢 *Safe Mode aktif*\n\n"
        "- Perintah destruktif butuh konfirmasi\n"
        "- Claude dibatasi oleh safety prompt\n"
        "- Semua operasi dicatat di log",
        parse_mode="Markdown",
        reply_markup=get_main_menu(user_id),
    )


@bot.message_handler(commands=["full"])
def cmd_full(message):
    user_id = message.from_user.id
    if not is_allowed(user_id):
        return
    # Extra confirmation for full mode
    bot.send_message(
        message.chat.id,
        "⚠️ *Full Access Mode*\n\n"
        "Semua perintah akan langsung dieksekusi tanpa konfirmasi.\n"
        "Ini termasuk menghapus file, git force push, dll.\n\n"
        "Yakin ingin mengaktifkan?",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(row_width=2).add(
            InlineKeyboardButton("🔓 Ya, Full Access", callback_data="safety:full"),
            InlineKeyboardButton("🟢 Tetap Safe", callback_data="safety:safe"),
        ),
    )


@bot.message_handler(commands=["mode"])
def cmd_mode(message):
    user_id = message.from_user.id
    if not is_allowed(user_id):
        return
    mode = get_safety_mode(user_id)
    if mode == "safe":
        bot.send_message(message.chat.id, "🟢 Mode saat ini: *Safe*\nPerintah destruktif butuh konfirmasi.", parse_mode="Markdown")
    else:
        bot.send_message(message.chat.id, "🔓 Mode saat ini: *Full*\nSemua perintah langsung dieksekusi.", parse_mode="Markdown")


@bot.message_handler(commands=["log"])
def cmd_log(message):
    user_id = message.from_user.id
    if not is_allowed(user_id):
        return
    logs = []
    if os.path.exists(LOG_FILE):
        try:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                logs = json.load(f)
        except Exception:
            pass
    if not logs:
        bot.send_message(message.chat.id, "📋 Belum ada log operasi.")
        return
    recent = logs[-10:]
    text = "📋 *Log Operasi Terakhir:*\n\n"
    for entry in reversed(recent):
        ts = entry.get("timestamp", "?")
        action = entry.get("action", "?")
        details = entry.get("details", "")[:60]
        text += f"`{ts}` [{action}]\n  {details}\n\n"
    send_long_message(message.chat.id, text)


@bot.message_handler(commands=["clear"])
def cmd_clear(message):
    user_id = message.from_user.id
    if not is_allowed(user_id):
        return
    new_conversation[user_id] = True
    active_sessions[user_id] = None
    save_state()
    bot.send_message(message.chat.id, "🔄 Percakapan baru dimulai.")


@bot.message_handler(commands=["pwd"])
def cmd_pwd(message):
    if not is_allowed(message.from_user.id):
        return
    user_id = message.from_user.id
    cwd = get_work_dir(user_id)
    mode = get_safety_mode(user_id).upper()
    session = active_sessions.get(user_id)
    is_new = new_conversation.get(user_id, True)
    status = "🆕 Baru" if is_new else "🔗 Lanjutan"
    if session:
        status = f"🔗 `{session[:8]}...`"
    bot.send_message(
        message.chat.id,
        f"📍 Dir: `{cwd}`\n📊 Sesi: {status}\n🛡️ Mode: {mode}",
        parse_mode="Markdown",
    )


@bot.message_handler(commands=["cd"])
def cmd_cd(message):
    user_id = message.from_user.id
    if not is_allowed(user_id):
        return
    path = message.text[4:].strip()
    if not path:
        bot.reply_to(message, f"Dir: `{get_work_dir(user_id)}`", parse_mode="Markdown")
        return
    path = os.path.expanduser(path)
    if not os.path.isabs(path):
        path = os.path.join(get_work_dir(user_id), path)
    if os.path.isdir(path):
        path = os.path.normpath(path)
        working_dirs[user_id] = path
        save_state()
        bot.reply_to(message, f"📁 `{path}`", parse_mode="Markdown")
    else:
        bot.reply_to(message, f"❌ Tidak ditemukan: `{path}`", parse_mode="Markdown")


@bot.message_handler(commands=["stop"])
def cmd_stop(message):
    bot.reply_to(message, "Gunakan Ctrl+C di terminal PC untuk stop.")


@bot.message_handler(commands=["id"])
def cmd_id(message):
    bot.reply_to(message, f"User ID: `{message.from_user.id}`", parse_mode="Markdown")


# ---- MENU BUTTON HANDLERS ----

@bot.message_handler(func=lambda m: m.text and m.text.startswith("📂 Projects"))
def menu_projects(message):
    if not is_allowed(message.from_user.id):
        return
    bot.send_message(message.chat.id, "📂 Memindai project...")
    projects = scan_project_folders()
    if not projects:
        bot.send_message(message.chat.id, "Tidak ada project ditemukan.")
        return
    kb = folder_inline_keyboard(projects, "dir", page=0)
    bot.send_message(
        message.chat.id,
        f"📂 *{len(projects)} Project:*",
        parse_mode="Markdown", reply_markup=kb,
    )


@bot.message_handler(func=lambda m: m.text and m.text.startswith("📁 Desktop"))
def menu_desktop(message):
    if not is_allowed(message.from_user.id):
        return
    folders = scan_folders(DESKTOP_DIR)
    if not folders:
        bot.send_message(message.chat.id, "Desktop kosong.")
        return
    kb = folder_inline_keyboard(folders, "dir", page=0)
    bot.send_message(
        message.chat.id,
        f"📁 *Desktop ({len(folders)} folder):*",
        parse_mode="Markdown", reply_markup=kb,
    )


@bot.message_handler(func=lambda m: m.text and m.text.startswith("💾 Drive D"))
def menu_drive_d(message):
    if not is_allowed(message.from_user.id):
        return
    folders = scan_folders(D_DRIVE)
    if not folders:
        bot.send_message(message.chat.id, "Drive D: tidak ditemukan.")
        return
    kb = folder_inline_keyboard(folders, "dir", page=0, per_page=8)
    bot.send_message(
        message.chat.id,
        f"💾 *Drive D: ({len(folders)} folder):*",
        parse_mode="Markdown", reply_markup=kb,
    )


@bot.message_handler(func=lambda m: m.text and m.text.startswith("📋 Sessions"))
def menu_sessions(message):
    if not is_allowed(message.from_user.id):
        return
    sessions = list_sessions()
    if not sessions:
        bot.send_message(message.chat.id, "📋 Tidak ada sesi tersimpan.")
        return
    kb = session_inline_keyboard(sessions, page=0)
    bot.send_message(
        message.chat.id,
        f"📋 *{len(sessions)} Sesi:*",
        parse_mode="Markdown", reply_markup=kb,
    )


@bot.message_handler(func=lambda m: m.text and m.text.startswith("📍 Dir"))
def menu_pwd(message):
    cmd_pwd(message)


@bot.message_handler(func=lambda m: m.text and m.text.startswith("🔄 Clear"))
def menu_clear(message):
    cmd_clear(message)


@bot.message_handler(func=lambda m: m.text and "Mode" in m.text)
def menu_mode_toggle(message):
    user_id = message.from_user.id
    if not is_allowed(user_id):
        return
    current = get_safety_mode(user_id)
    bot.send_message(
        message.chat.id,
        f"Mode saat ini: *{current.upper()}*\n\nPilih mode:",
        parse_mode="Markdown",
        reply_markup=safety_toggle_keyboard(),
    )


@bot.message_handler(func=lambda m: m.text and m.text.startswith("❓ Help"))
def menu_help(message):
    cmd_help(message)


# ---- CALLBACK QUERY HANDLERS ----

@bot.callback_query_handler(func=lambda call: call.data == "confirm_yes")
def callback_confirm_yes(call):
    user_id = call.from_user.id
    if not is_allowed(user_id):
        return
    pending = pending_confirm.pop(user_id, None)
    if not pending:
        bot.answer_callback_query(call.id, "❌ Tidak ada perintah tertunda")
        return
    # Check if expired (5 min)
    if time.time() - pending["time"] > 300:
        bot.edit_message_text("⏰ Konfirmasi kedaluwarsa. Kirim ulang perintah.", call.message.chat.id, call.message.message_id)
        bot.answer_callback_query(call.id, "Kedaluwarsa")
        return

    bot.edit_message_text("✅ Dikonfirmasi. Menjalankan...", call.message.chat.id, call.message.message_id)
    log_operation(user_id, "confirmed_destructive", pending["text"])
    bot.answer_callback_query(call.id, "✅ Dikonfirmasi")

    thread = threading.Thread(
        target=run_claude_code,
        args=(pending["chat_id"], user_id, pending["text"], True),
        daemon=True,
    )
    thread.start()


@bot.callback_query_handler(func=lambda call: call.data == "confirm_no")
def callback_confirm_no(call):
    user_id = call.from_user.id
    pending_confirm.pop(user_id, None)
    bot.edit_message_text("❌ Dibatalkan.", call.message.chat.id, call.message.message_id)
    log_operation(user_id, "cancelled_destructive", "User cancelled")
    bot.answer_callback_query(call.id, "Dibatalkan")


@bot.callback_query_handler(func=lambda call: call.data.startswith("safety:"))
def callback_safety(call):
    user_id = call.from_user.id
    if not is_allowed(user_id):
        return
    mode = call.data.split(":")[1]
    safety_modes[user_id] = mode
    save_state()
    log_operation(user_id, "mode_change", mode)

    if mode == "safe":
        bot.edit_message_text(
            "🟢 *Safe Mode aktif*\nPerintah destruktif butuh konfirmasi.",
            call.message.chat.id, call.message.message_id, parse_mode="Markdown",
        )
    else:
        bot.edit_message_text(
            "🔓 *Full Access aktif*\nSemua perintah langsung dieksekusi.",
            call.message.chat.id, call.message.message_id, parse_mode="Markdown",
        )
    bot.answer_callback_query(call.id, f"Mode: {mode}")


@bot.callback_query_handler(func=lambda call: call.data.startswith("dir:"))
def callback_dir(call):
    user_id = call.from_user.id
    if not is_allowed(user_id):
        return
    path = call.data[4:]
    if os.path.isdir(path):
        working_dirs[user_id] = os.path.normpath(path)
        new_conversation[user_id] = True
        active_sessions[user_id] = None
        save_state()
        subfolders = scan_folders(path)
        name = os.path.basename(path)
        if subfolders:
            kb = folder_inline_keyboard(subfolders, "dir", page=0)
            bot.edit_message_text(
                f"✅ *Aktif:* `{path}`\n\n📁 *Subfolder ({len(subfolders)}):*",
                call.message.chat.id, call.message.message_id,
                parse_mode="Markdown", reply_markup=kb,
            )
        else:
            bot.edit_message_text(
                f"✅ *Aktif:* `{path}`\n\nKirim pesan untuk mulai.",
                call.message.chat.id, call.message.message_id,
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup().add(
                    InlineKeyboardButton("🔙 Menu", callback_data="back_menu")
                ),
            )
        bot.answer_callback_query(call.id, f"📁 {name}")
    else:
        bot.answer_callback_query(call.id, "❌ Tidak ditemukan")


@bot.callback_query_handler(func=lambda call: "_page:" in call.data)
def callback_page(call):
    user_id = call.from_user.id
    if not is_allowed(user_id):
        return
    data = call.data
    page = int(data.split(":")[-1])
    if data.startswith("dir_page:"):
        msg_text = call.message.text or ""
        if "Desktop" in msg_text:
            folders = scan_folders(DESKTOP_DIR)
        elif "Drive D" in msg_text:
            folders = scan_folders(D_DRIVE)
        else:
            folders = scan_project_folders()
        kb = folder_inline_keyboard(folders, "dir", page=page)
        bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=kb)
    elif data.startswith("session_page:"):
        sessions = list_sessions()
        kb = session_inline_keyboard(sessions, page=page)
        bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("session:"))
def callback_session(call):
    user_id = call.from_user.id
    if not is_allowed(user_id):
        return
    data = call.data.split(":", 1)[1]
    if data == "new":
        new_conversation[user_id] = True
        active_sessions[user_id] = None
        save_state()
        bot.edit_message_text(
            "🆕 Sesi baru dimulai.",
            call.message.chat.id, call.message.message_id,
            reply_markup=InlineKeyboardMarkup().add(
                InlineKeyboardButton("🔙 Menu", callback_data="back_menu")
            ),
        )
        bot.answer_callback_query(call.id, "Sesi baru")
        return
    session_id = data
    active_sessions[user_id] = session_id
    new_conversation[user_id] = False
    save_state()
    session_info = None
    for s in list_sessions():
        if s.get("sessionId") == session_id:
            session_info = s
            break
    if session_info and session_info.get("cwd"):
        cwd = session_info["cwd"]
        if os.path.isdir(cwd):
            working_dirs[user_id] = cwd
            save_state()
    short_id = session_id[:8]
    cwd = get_work_dir(user_id)
    bot.edit_message_text(
        f"🔗 *Sesi:* `{short_id}...`\n📍 *Dir:* `{cwd}`",
        call.message.chat.id, call.message.message_id,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup().add(
            InlineKeyboardButton("🔙 Menu", callback_data="back_menu")
        ),
    )
    bot.answer_callback_query(call.id, f"Sesi {short_id}")


@bot.callback_query_handler(func=lambda call: call.data == "back_menu")
def callback_back_menu(call):
    bot.edit_message_text("✅ Siap.", call.message.chat.id, call.message.message_id, reply_markup=InlineKeyboardMarkup())
    bot.answer_callback_query(call.id)


# ---- MAIN MESSAGE HANDLER (with safety check) ----

@bot.message_handler(func=lambda message: True, content_types=["text"])
def handle_message(message):
    user_id = message.from_user.id
    if not is_allowed(user_id):
        bot.reply_to(message, "❌ Akses ditolak.")
        return

    # Safety check: does this message need confirmation?
    if needs_confirmation(user_id, message.text):
        # Store pending confirmation
        pending_confirm[user_id] = {
            "text": message.text,
            "chat_id": message.chat.id,
            "time": time.time(),
        }
        log_operation(user_id, "destructive_detected", message.text)
        bot.send_message(
            message.chat.id,
            f"⚠️ *Perintah berpotensi destruktif terdeteksi:*\n\n"
            f"> _{message.text[:200]}_\n\n"
            f"Operasi ini bisa menghapus/mengubah file secara permanen.\n"
            f"Lanjutkan?",
            parse_mode="Markdown",
            reply_markup=confirm_keyboard(),
        )
        return

    # Normal execution
    bot.send_chat_action(message.chat.id, "typing")
    thread = threading.Thread(
        target=run_claude_code,
        args=(message.chat.id, user_id, message.text),
        daemon=True,
    )
    thread.start()


# ---- STARTUP ----

if __name__ == "__main__":
    if not TELEGRAM_BOT_TOKEN:
        print("ERROR: TELEGRAM_BOT_TOKEN tidak ditemukan.")
        print("Buat file .env dari .env.example dan isi token bot Anda.")
        exit(1)
    print("=" * 50)
    print("  Telegram <-> Claude Code Bridge v3.0")
    print(f"  Working dir : {WORKING_DIR}")
    print(f"  Allowed user: {ALLOWED_USERS or 'Semua user'}")
    print(f"  Claude cmd  : {CLAUDE_CMD}")
    print(f"  Safety      : Safe mode (default)")
    print("=" * 50)
    print("  Bot sedang berjalan...")
    print("  Tekan Ctrl+C untuk berhenti")
    print("=" * 50)
    bot.infinity_polling()

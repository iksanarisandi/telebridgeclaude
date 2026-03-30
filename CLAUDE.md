# CLAUDE.md - Panduan untuk AI Agent

> File ini memberikan panduan bagi AI agent (Claude Code, Copilot, dsb) yang bekerja pada proyek ini.

## Gambaran Proyek

**TeleBridge Claude** adalah bot Telegram yang menjembatani komunikasi antara user di Telegram dan Claude Code CLI yang berjalan di PC/Server. Arsitekturnya:

```
User (Telegram) --> Bot (Python/pyTelegramBotAPI) --> Claude Code CLI (subprocess) --> Output dikembali ke Telegram
```

## Arsitektur

### File Utama
- `bot.py` - Seluruh logika bot dalam satu file. Handler Telegram, eksekusi Claude, safety system.
- `.env` - Konfigurasi sensitif (token, user ID). **Tidak di-commit ke git.**
- `.env.example` - Template konfigurasi tanpa secret.

### Alur Data
1. User kirim pesan ke Telegram bot
2. Bot cek `is_allowed()` untuk autentikasi
3. Safety check: `needs_confirmation()` deteksi perintah destruktif
4. Jika aman: jalankan `run_claude_code()` via subprocess
5. Output dikirim balik ke Telegram via `send_long_message()`

### State Management
- `bot_memory.json` - Persist state (working dir, session, safety mode). **Tidak di-commit.**
- `operation_log.json` - Audit log operasi. **Tidak di-commit.**

## Panduan Deploy

### Setup dari Nol

```bash
# 1. Clone dan masuk direktori
git clone https://github.com/iksanarisandi/telebridgeclaude.git
cd telebridgeclaude

# 2. Buat virtual environment (rekomendasi)
python -m venv venv
source venv/bin/activate  # Linux/macOS
# atau: venv\Scripts\activate  # Windows

# 3. Install dependensi
pip install -r requirements.txt

# 4. Konfigurasi
cp .env.example .env
# EDIT .env - wajib isi TELEGRAM_BOT_TOKEN

# 5. Pastikan Claude Code CLI tersedia
claude --version  # Harus menampilkan versi
# Jika tidak ditemukan, set CLAUDE_CMD di .env

# 6. Jalankan
python bot.py
```

### Konfigurasi Wajib

File `.env` harus berisi minimal:
```
TELEGRAM_BOT_TOKEN=123456:ABC-DEF...
```

Untuk membatasi akses:
```
ALLOWED_USERS=123456789
```

### Platform-Specific Notes

**Windows:**
- `CLAUDE_CMD` default: `%APPDATA%\npm\claude.cmd`
- Gunakan `start_bot.bat` atau `start_bot_silent.vbs` untuk startup
- Untuk auto-startup: shortcut `start_bot_silent.vbs` ke folder Startup Windows

**Linux/macOS:**
- `CLAUDE_CMD` default: `/usr/local/bin/claude` atau path dari `which claude`
- Gunakan systemd (contoh di README.md) untuk auto-startup
- Pastikan user service punya akses ke `~/.claude/`

**Docker:**
- Build: `docker build -t telebridge-claude .`
- Run: `docker run -d --env-file .env -v ~/.claude:/root/.claude telebridge-claude`
- Volume `.claude` diperlukan agar session data persist

## Best Practices untuk Modifikasi

### Jangan Ubah Tanpa Alasan
- **Safety system**: Jangan mengurangi fitur keamanan. Safe mode harus tetap default.
- **Auth check**: `is_allowed()` harus dipanggil di setiap handler.
- **Audit log**: `log_operation()` harus tetap dipanggil untuk setiap eksekusi.

### Jika Menambah Fitur
- Tambahkan handler baru dengan auth check (`is_allowed()`)
- Gunakan `run_claude_code()` untuk eksekusi Claude, jangan buat subprocess sendiri
- Tambahkan logging via `log_operation()`
- State baru simpan di `bot_memory.json` via `save_state()`

### Jika Refaktor
- Satu file `bot.py` adalah desain intentional. Jika memecah ke modul:
  - Pisahkan per concern: `handlers.py`, `safety.py`, `config.py`
  - Jangan buat abstraksi premature untuk fitur yang belum ada
  - Tetap jaga agar `python bot.py` bisa langsung jalan

### Keamanan
- **Jangan pernah** commit `.env` atau file berisi token
- **Jangan pernah** hardcode token/secret di `bot.py`
- Jika menambah API key, simpan di `.env` dan baca via `os.environ.get()`
- `ALLOWED_USERS` kosong berarti semua user bisa akses - dokumentasikan risikonya

### Testing
- Jalankan bot, kirim `/start` dan verifikasi respons
- Test safe mode: kirim "hapus file test.txt" dan konfirmasi
- Test full mode: aktifkan dengan `/full`, kirim perintah, verifikasi langsung jalan
- Test session: kirim pesan, lalu `/clear`, lalu kirim lagi - harus sesi baru

## Troubleshooting Checklist

1. `TELEGRAM_BOT_TOKEN` kosong atau salah -> Bot crash saat start
2. `claude` command tidak ditemukan -> Set `CLAUDE_CMD` di `.env`
3. Bot tidak merespon -> Cek `ALLOWED_USERS`, cek koneksi internet
4. Timeout -> Tingkatkan `MAX_TIMEOUT` di `.env`
5. Permission error -> Cek working dir dan akses file

## Dependensi

| Package | Versi | Fungsi |
|---|---|---|
| pyTelegramBotAPI | 4.21.0 | Telegram Bot API wrapper |
| anthropic | 0.49.0 | Anthropic SDK (jika diperlukan direct API) |
| python-dotenv | 1.1.0 | Baca .env file |

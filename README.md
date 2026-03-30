# Telegram <-> Claude Code Bridge

Bot Telegram yang menjembatani komunikasi antara Telegram dan Claude Code CLI di PC/Server Anda. Kirim pesan via Telegram, Claude Code memproses di mesin Anda.

## Fitur

- **Remote Control**: Kontrol Claude Code dari mana saja via Telegram
- **Safety System**: Mode Safe (konfirmasi untuk perintah destruktif) dan Full Access
- **Session Management**: Lanjutkan sesi Claude Code yang sudah ada
- **Project Navigation**: Browse folder, pilih project, dan mulai coding
- **Audit Log**: Semua operasi tercatat untuk review
- **Multi-platform**: Windows, Linux, macOS

## Prasyarat

- Python 3.8+
- Claude Code CLI terinstal (`npm install -g @anthropic-ai/claude-code`)
- Telegram Bot Token (dari [@BotFather](https://t.me/BotFather))

## Instalasi Cepat

```bash
# 1. Clone repo
git clone https://github.com/iksanarisandi/telebridgeclaude.git
cd telebridgeclaude

# 2. Install dependensi
pip install -r requirements.txt

# 3. Konfigurasi
cp .env.example .env
# Edit .env dan isi TELEGRAM_BOT_TOKEN

# 4. Jalankan
python bot.py
```

## Konfigurasi Environment

Salin `.env.example` ke `.env` dan sesuaikan:

| Variable | Wajib | Default | Keterangan |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Ya | - | Token dari @BotFather |
| `ALLOWED_USERS` | Tidak | (semua) | User ID Telegram, pisah koma |
| `CLAUDE_CMD` | Tidak | auto-detect | Path ke claude CLI |
| `MAX_TIMEOUT` | Tidak | 300 | Timeout dalam detik |
| `DESKTOP_DIR` | Tidak | ~/Desktop | Path folder desktop |
| `DARI_DESKTOP_DIR` | Tidak | ~/Desktop/Dari Desktop | Path folder project desktop |
| `D_DRIVE` | Tidak | D:\ | Path drive tambahan |

### Mendapatkan User ID Telegram

Jalankan bot tanpa `ALLOWED_USERS` (kosongkan), kirim `/id` ke bot, lalu isi ID tersebut di `.env`.

## Menjalankan sebagai Service

### Windows (Startup otomatis)

Klik dua kali `start_bot_silent.vbs` atau jalankan `start_bot.bat`.

Untuk startup otomatis, buat shortcut ke `start_bot_silent.vbs` di folder Startup:
```
%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
```

### Linux/macOS (systemd)

Buat file `/etc/systemd/system/telebridge-claude.service`:

```ini
[Unit]
Description=Telegram Claude Code Bridge
After=network.target

[Service]
Type=simple
User=youruser
WorkingDirectory=/path/to/telebridgeclaude
ExecStart=/usr/bin/python3 bot.py
Restart=always
RestartSec=10
Environment=PATH=/usr/local/bin:/usr/bin:/home/youruser/.local/bin

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable telebridge-claude
sudo systemctl start telebridge-claude
```

### Docker

```bash
docker build -t telebridge-claude .
docker run -d --name telebridge-claude \
  --env-file .env \
  -v ~/.claude:/root/.claude \
  telebridge-claude
```

## Perintah Bot

| Perintah | Keterangan |
|---|---|
| `/start` | Mulai bot, tampilkan menu |
| `/help` | Bantuan lengkap |
| `/safe` | Aktifkan Safe Mode |
| `/full` | Aktifkan Full Access |
| `/mode` | Lihat mode saat ini |
| `/cd <path>` | Ganti direktori kerja |
| `/pwd` | Lihat direktori & sesi aktif |
| `/clear` | Reset percakapan |
| `/log` | Lihat log operasi terakhir |
| `/id` | Lihat User ID Telegram Anda |

## Safety System

### Safe Mode (Default)
- Perintah destruktif (hapus, format, git force push, dll) memerlukan konfirmasi
- Claude diberi system prompt keamanan tambahan
- Semua operasi dicatat di audit log

### Full Access Mode
- Semua perintah langsung dieksekusi tanpa konfirmasi
- Gunakan hanya di environment yang terpercaya

## Keamanan

- **Jangan** commit file `.env` ke repository
- **Jangan** bagikan bot token secara publik
- Batasi `ALLOWED_USERS` hanya untuk ID Anda
- Gunakan Safe Mode kecuali Anda membutuhkan Full Access
- Review audit log secara berkala (`/log`)

## Troubleshooting

| Masalah | Solusi |
|---|---|
| `claude command tidak ditemukan` | Set `CLAUDE_CMD` di `.env` ke path lengkap |
| Bot tidak merespon | Cek token bot, cek `ALLOWED_USERS` |
| Timeout | Tingkatkan `MAX_TIMEOUT` di `.env` |
| Permission denied | Pastikan user menjalankan bot punya akses ke working dir |

## License

MIT

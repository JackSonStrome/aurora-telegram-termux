# Aurora Telegram bot

Run the bot in Termux on Android with Python.

## Install

Install Termux from its official F-Droid or GitHub distribution. In Termux run

```sh
pkg update
pkg install python git clang rust make pkg-config openssl libffi tmux
git clone YOUR_PRIVATE_REPOSITORY_URL aurora
cd aurora
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
nano .env
```

Set BOT_TOKEN, ADMIN_ID, SUPPORT_USERNAME and your desired payment and media settings. Keep .env private. Install nano with `pkg install nano` if needed. Some Python dependencies may need compilation on Android.

## Run

```sh
termux-wake-lock
tmux new -s aurora
source .venv/bin/activate
python shop.py
```

Detach with Ctrl+B then D. Resume with `tmux attach -t aurora`.
Disable battery optimization for Termux if Android stops it. Device restarts require starting the bot again. Android may still terminate background processes.

## Existing data

Transfer a consistent SQLite backup of shop.db securely to the phone's Termux home directory and place it in the project directory before starting. Never commit .env or database files. Stop the old bot before starting the phone instance to avoid competing Telegram polling sessions. Keep a backup of the database.

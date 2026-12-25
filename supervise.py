"""Run the Termux bot from a dedicated Git checkout and check for updates."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from dotenv import dotenv_values

DATA = Path.home() / "aurora-mobile"
CODE = Path.home() / "aurora-code"
PYTHON = DATA / ".venv/bin/python"
ENV = dict(os.environ)
ENV.update({k: v for k, v in dotenv_values(DATA / ".env").items() if v is not None})
ENV["DB_PATH"] = str(DATA / "shop.db")
ENV["GIT_TERMINAL_PROMPT"] = "0"
child = None
stopping = False


def git(*args):
    return subprocess.check_output(
        ["git", *args], cwd=CODE, env=ENV, text=True, timeout=120
    ).strip()


def stop_bot():
    global child
    if child and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    child = None


def stop_signal(*_):
    global stopping
    stopping = True


def start_bot():
    global child
    child = subprocess.Popen([str(PYTHON), "shop.py"], cwd=CODE, env=ENV)


def update():
    if git("status", "--porcelain"):
        print("Update skipped because the code checkout has local changes.", flush=True)
        return
    old = git("rev-parse", "HEAD")
    git("fetch", "origin", "main")
    new = git("rev-parse", "origin/main")
    if old == new:
        return
    git("merge-base", "--is-ancestor", old, new)
    git("diff", "--quiet")
    # Install changed dependencies before stopping the running bot.
    changed = git("diff", "--name-only", old, new).splitlines()
    if "requirements.txt" in changed:
        content = subprocess.check_output(["git", "show", new + ":requirements.txt"], cwd=CODE)
        req = DATA / ".update-requirements.txt"
        req.write_bytes(content)
        subprocess.run([str(PYTHON), "-m", "pip", "install", "-r", str(req)],
                       env=ENV, check=True, timeout=1800)
    stop_bot()
    try:
        git("merge", "--ff-only", new)
        subprocess.run([str(PYTHON), "-m", "py_compile", "shop.py", "bot.py"],
                       cwd=CODE, env=ENV, check=True, timeout=60)
    except Exception:
        # This checkout is dedicated to deployment and was clean before updating.
        git("reset", "--hard", old)
        start_bot()
        raise
    start_bot()
    print("Updated bot to " + new[:10], flush=True)


def main():
    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    if not (DATA / ".env").is_file() or not (DATA / "shop.db").is_file():
        raise SystemExit("Missing private .env or shop.db in aurora-mobile.")
    start_bot()
    next_check = 0
    while not stopping:
        if child.poll() is not None:
            print("Bot exited; restarting in 15 seconds.", flush=True)
            time.sleep(15)
            if not stopping:
                start_bot()
        if time.monotonic() >= next_check:
            try:
                update()
            except (OSError, subprocess.SubprocessError) as exc:
                print("Update check failed: " + type(exc).__name__, flush=True)
                if child is None:
                    start_bot()
            next_check = time.monotonic() + 120
        time.sleep(2)
    stop_bot()


if __name__ == "__main__":
    main()

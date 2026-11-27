# запуск без вікна консолі (pythonw) для автозапуску в Windows; лог пишеться в data/bot.log
import importlib.util
import os
import runpy
import subprocess
import sys
import traceback
from datetime import datetime
from pathlib import Path

root = Path(__file__).resolve().parent.parent
log_path = root / "data" / "bot.log"
log_path.parent.mkdir(parents=True, exist_ok=True)
os.chdir(root)


def note(text: str) -> None:
    # консолі немає, тож усе, що сталося до старту логування, дописуємо в лог самі
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")


def has_deps() -> bool:
    return all(importlib.util.find_spec(m) for m in ("aiogram", "aiosqlite", "cryptography", "dotenv"))


def venv_pythonw() -> Path | None:
    for name in (".venv", "venv"):
        exe = root / name / "Scripts" / "pythonw.exe"
        if exe.is_file():
            return exe
    return None


if not has_deps() and not os.environ.get("NOSI_TEMPO_RELAUNCHED"):
    # Планувальник завдань часто запускає системний pythonw, а пакети встановлено у .venv проєкту
    exe = venv_pythonw()
    if exe is not None:
        note(f"У {sys.executable} немає залежностей, перезапускаю через {exe}")
        subprocess.Popen([str(exe), str(Path(__file__).resolve())], cwd=root, env=dict(os.environ, NOSI_TEMPO_RELAUNCHED="1"))
        sys.exit(0)

os.environ.setdefault("LOG_FILE", str(log_path))
sys.path.insert(0, str(root))
try:
    runpy.run_module("nosi_tempo", run_name="__main__", alter_sys=True)
except SystemExit as exc:
    if isinstance(exc.code, str):
        note(exc.code)
    raise
except BaseException:
    note("Бот зупинився з помилкою:\n" + traceback.format_exc())
    raise

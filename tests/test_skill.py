import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skill" / "nosi-tempo"


def test_skill_parser_matches_bot():
    # скіл несе копію парсера, щоб працювати без пакета бота; копія не має розходитись
    bot = (ROOT / "nosi_tempo" / "parse.py").read_bytes()
    assert (SKILL / "scripts" / "tempo_parse.py").read_bytes() == bot


def run(db: Path, *args: str) -> dict:
    out = subprocess.run(
        [sys.executable, str(SKILL / "scripts" / "tempo.py"), "--json", *args],
        capture_output=True, text=True, encoding="utf-8", env={**os.environ, "NOSI_TEMPO_DB": str(db)},
        check=True,
    )
    return json.loads(out.stdout)


def test_skill_cli_round_trip(tmp_path):
    db = tmp_path / "t.db"
    task = run(db, "add", "Зарядка щодня о 7:00 #дім")
    assert (task["title"], task["recur"], task["project"]) == ("Зарядка", "daily", "дім")
    moved = run(db, "done", str(task["id"]))[0]
    assert moved["done_at"] is None and moved["due_date"] > task["due_date"]
    run(db, "log", "1:30", "дизайн", "#робота")
    report = run(db, "report")
    assert report["total"] == 5400 and report["by_project"] == {"робота": 5400}

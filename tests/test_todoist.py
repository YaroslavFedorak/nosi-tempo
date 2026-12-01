import asyncio
import sqlite3
from datetime import date
from zoneinfo import ZoneInfo

from nosi_tempo import todoist
from nosi_tempo.db import Store
from nosi_tempo.parse import parse_task

UID = 7
KYIV = ZoneInfo("Europe/Kyiv")


def remote_task(tid, content, project="inbox1", due=None, priority=1, **extra):
    return {"id": tid, "content": content, "description": "", "priority": priority,
            "project_id": project, "due": due, "checked": False, **extra}


PROJECTS = [
    {"id": "inbox1", "name": "Inbox", "inbox_project": True},
    {"id": "work1", "name": "Робота"},
]


class FakeApi:
    """Підміняє HTTP-запити до Todoist і памʼятає, що бот туди надсилав."""

    def __init__(self, tasks):
        self.tasks = {t["id"]: t for t in tasks}
        self.calls = []
        self.next_id = 100

    async def __call__(self, token, method, path, *, params=None, json=None):
        self.calls.append((method, path, json))
        if method == "GET" and path == "/projects":
            return {"results": PROJECTS, "next_cursor": None}
        if method == "GET" and path == "/tasks":
            return {"results": list(self.tasks.values()), "next_cursor": None}
        if method == "POST" and path == "/tasks":
            self.next_id += 1
            t = remote_task(str(self.next_id), json["content"], json.get("project_id", "inbox1"),
                            {"date": json["due_date"]} if "due_date" in json else None)
            self.tasks[t["id"]] = t
            return t
        if method == "POST" and path.endswith("/close"):
            self.tasks.pop(path.split("/")[2], None)
            return {}
        return {}


def store(tmp_path):
    return Store(tmp_path / "t.db", KYIV)


def test_parse_due_and_priority():
    assert todoist.parse_due({"date": "2026-12-01"}, KYIV) == ("2026-12-01", None)
    assert todoist.parse_due({"date": "2026-12-01T18:30:00.000000"}, KYIV) == ("2026-12-01", "18:30")
    # фіксований пояс приходить в UTC: 22:30 UTC — це вже наступна доба в Києві
    assert todoist.parse_due({"date": "2026-12-01T22:30:00Z", "timezone": "Europe/Kyiv"}, KYIV) == ("2026-12-02", "00:30")
    assert todoist.to_local(remote_task("1", "a", priority=4), KYIV)["priority"] == 1
    assert todoist.to_local(remote_task("1", "a", priority=1), KYIV)["priority"] == 4


def test_recur_string():
    friday = date(2026, 12, 4)
    assert todoist.recur_string("weekly", friday, None) == "every friday"
    assert todoist.recur_string("monthly", date(2026, 12, 2), "09:00") == "every 2nd at 09:00"
    assert todoist.recur_string("every:3", None, None) == "every 3 days"


def test_sync_fills_views_and_tracks_completion(tmp_path, monkeypatch):
    async def go():
        s = store(tmp_path)
        await s.open()
        await s.ensure_user(UID, "me")
        today = s.today().isoformat()
        api = FakeApi([
            remote_task("a", "Сьогоднішня", due={"date": today}),
            remote_task("b", "Без дати"),
            remote_task("c", "Робоча", project="work1"),
        ])
        monkeypatch.setattr(todoist, "_req", api)
        await s.set_todoist_token(UID, "x" * 40)
        todoist.forget(UID)

        assert await todoist.sync(s, UID, max_age=0)
        assert [t["title"] for t in await s.tasks(UID, "today")] == ["Сьогоднішня"]
        assert [t["title"] for t in await s.tasks(UID, "inbox")] == ["Сьогоднішня", "Без дати"]
        assert [p["name"] for p in await s.projects(UID)] == ["Робота"]

        # задачу виконали в самому Todoist — у боті вона теж закривається
        api.tasks.pop("b")
        await todoist.sync(s, UID, max_age=0)
        assert [t["title"] for t in await s.tasks(UID, "inbox")] == ["Сьогоднішня"]

        # повторна синхронізація не плодить дублів
        await todoist.sync(s, UID, max_age=0)
        assert len(await s.tasks(UID, "all")) == 2
        await s.close()

    asyncio.run(go())


def test_actions_go_to_todoist(tmp_path, monkeypatch):
    async def go():
        s = store(tmp_path)
        await s.open()
        await s.ensure_user(UID, "me")
        api = FakeApi([remote_task("a", "Звіт")])
        monkeypatch.setattr(todoist, "_req", api)
        await s.set_todoist_token(UID, "x" * 40)
        todoist.forget(UID)
        await todoist.sync(s, UID, max_age=0)

        added = await todoist.add(s, UID, parse_task("хліб завтра #Робота !1", s.today()))
        assert added["todoist_id"] == "101"
        body = next(j for m, p, j in api.calls if m == "POST" and p == "/tasks")
        assert body["project_id"] == "work1" and body["priority"] == 4 and "due_date" in body

        task = next(t for t in await s.tasks(UID, "all") if t["title"] == "Звіт")
        done = await todoist.complete(s, UID, task)
        assert done["done_at"] and ("POST", "/tasks/a/close", None) in api.calls
        await s.close()

    asyncio.run(go())


def test_without_todoist_nothing_is_sent(tmp_path, monkeypatch):
    async def go():
        s = store(tmp_path)
        await s.open()
        await s.ensure_user(UID, "me")
        api = FakeApi([])
        monkeypatch.setattr(todoist, "_req", api)
        assert not await todoist.sync(s, UID)
        await todoist.add(s, UID, parse_task("хліб", s.today()))
        assert api.calls == []
        await s.close()

    asyncio.run(go())


def test_old_database_gets_new_columns(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', ai_provider TEXT,"
        " created_at INTEGER NOT NULL);"
        "CREATE TABLE projects (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT NOT NULL,"
        " archived INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL);"
        "CREATE TABLE tasks (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, project_id INTEGER,"
        " title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', priority INTEGER NOT NULL DEFAULT 4,"
        " due_date TEXT, due_time TEXT, recur TEXT, reminded INTEGER NOT NULL DEFAULT 0, done_at INTEGER,"
        " created_at INTEGER NOT NULL);"
    )
    con.close()

    async def go():
        s = Store(path, KYIV)
        await s.open()
        await s.ensure_user(UID, "me")
        task = await s.add_task(UID, parse_task("хліб", s.today()))
        assert task["todoist_id"] is None
        await s.close()

    asyncio.run(go())

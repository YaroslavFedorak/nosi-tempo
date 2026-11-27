import asyncio
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet

from nosi_tempo import ai
from nosi_tempo.config import Settings
from nosi_tempo.db import Store

UID = 7


def settings(**models):
    fields = {"anthropic_model": "", "openai_model": "", "openai_base_url": "", "gemini_model": "", **models}
    return Settings(bot_token="x", tz=ZoneInfo("Europe/Kyiv"), db_path=None, secret_key=b"", **fields)


def test_provider_errors_are_sorted_into_retry_or_stop():
    async def handler(request):
        code = int(request.match_info["code"])
        if code == 200:
            return web.json_response({"ok": 1})
        if code == 502:
            return web.Response(status=502, text="<html>Bad gateway</html>", content_type="text/html")
        return web.json_response({"error": {"message": f"помилка {code}"}}, status=code)

    async def go():
        app = web.Application()
        app.router.add_post("/{code}", handler)
        server = TestServer(app)
        await server.start_server()
        try:
            async with aiohttp.ClientSession() as s:
                async def post(code):
                    return await ai._post(s, "Gemini", str(server.make_url(f"/{code}")), {}, {})

                for code, reason in ((429, "limit"), (404, "missing"), (503, "busy"), (502, "busy"), (529, "busy")):
                    with pytest.raises(ai.Busy) as caught:
                        await post(code)
                    assert caught.value.reason == reason
                with pytest.raises(ai.AIError, match="помилка 400"):
                    await post(400)
                with pytest.raises(ai.AIError, match="/ai"):
                    await post(401)
                assert await post(200) == {"ok": 1}
        finally:
            await server.close()

    asyncio.run(go())


def test_assistant_explains_why_all_models_failed(tmp_path, monkeypatch):
    async def go():
        s = Store(tmp_path / "a.db", ZoneInfo("Europe/Kyiv"))
        await s.open()
        await s.ensure_user(UID, "me")
        await s.set_ai_key(UID, "gemini", "AIza-secret-value-1234567890")
        outcome = {}

        async def fake(s_, model, key, session, system, msgs):
            if model in outcome:
                raise ai.Busy(outcome[model])
            return "Відповідь"

        monkeypatch.setitem(ai.CALLS, "gemini", fake)
        outcome.update(old="missing")
        assert (await ai.ask(settings(gemini_model="old,new"), s, UID, "?"))["reply"] == "Відповідь"

        outcome.update(a="limit", b="limit")
        with pytest.raises(ai.AIError, match="ліміт"):
            await ai.ask(settings(gemini_model="a,b"), s, UID, "?")
        outcome.update(x="missing", y="missing")
        with pytest.raises(ai.AIError, match="GEMINI_MODEL"):
            await ai.ask(settings(gemini_model="x,y"), s, UID, "?")
        with pytest.raises(ai.AIError, match="перевантажений"):
            await ai.ask(settings(gemini_model="a,x"), s, UID, "?")
        await s.close()

    asyncio.run(go())


def test_unreadable_key_is_removed_with_explanation(tmp_path):
    async def go():
        path = tmp_path / "k.db"
        s = Store(path, ZoneInfo("Europe/Kyiv"), Fernet.generate_key())
        await s.open()
        await s.ensure_user(UID, "me")
        await s.set_ai_key(UID, "claude", "sk-ant-secret-value-123456")
        await s.close()

        s = Store(path, ZoneInfo("Europe/Kyiv"), Fernet.generate_key())  # ключ шифрування змінився
        await s.open()
        with pytest.raises(ai.AIError, match="ще раз"):
            await ai.ask(settings(anthropic_model="m"), s, UID, "привіт")
        assert await s.ai_key_providers(UID) == []  # більше не вдаємо, що асистент підключений
        await s.close()

    asyncio.run(go())


@pytest.mark.parametrize(
    "line, title",
    [
        ("ADD: Купити молоко", "Купити молоко"),
        ("- ADD: Купити молоко", "Купити молоко"),
        ("**ADD:** Купити молоко", "Купити молоко"),
        ("  • ADD: Купити молоко", "Купити молоко"),
    ],
)
def test_add_lines_are_found_in_any_formatting(line, title):
    assert [m.strip("* ") for m in ai.RX_ADD.findall(f"Ось план.\n{line}\n")] == [title]
    assert ai.RX_ADD.sub("", f"Ось план.\n{line}").strip() == "Ось план."


@pytest.mark.parametrize(
    "text, provider",
    [
        ("AIzaSyD-1234567890abcdefghijklmnopqrs", "gemini"),
        ("sk-ant-api03-1234567890abcdefghij", "claude"),
        ("sk-proj-1234567890abcdefghijkl", "openai"),
        ("https://example.com/long/path/to/page", None),
        ("Купити хліб завтра", None),
        ("sk-learn tutorial", None),
    ],
)
def test_api_keys_are_recognised(text, provider):
    assert ai.guess_provider(text) == provider

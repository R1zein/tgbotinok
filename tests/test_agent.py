from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.config import load_config
from bot.db import Database
from bot.handlers.agent import handle
from bot.services.agent import Agent, local_time, shared_facts, current_slot


@pytest.fixture
async def agent(tmp_path, monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:fake")
    monkeypatch.setenv("ADMIN_IDS", "101")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    db = Database(str(tmp_path / "test.db"))
    await db.connect()
    try:
        service = Agent(AsyncMock(), db, SimpleNamespace(ready=False), load_config())
        await db.execute("INSERT INTO agents(owner) VALUES(101)")
        await db.save_business_connection("bc", 101, 101, True, True, False)
        for setting in ["Имя Егор", "Контакт 202 | Паша | друг", "on"]:
            await handle(service, 101, setting)
        yield service
    finally:
        await db.close()


async def test_openai_key_isolation(agent, monkeypatch):
    from dataclasses import replace

    config = replace(agent.ai.config, ai_base_url="https://example.org/v1", ai_api_key="other")
    client = Agent(None, None, None, config).ai.config
    assert client.ai_base_url == "https://api.openai.com/v1"
    assert client.ai_api_key == "fixture"
    monkeypatch.delenv("OPENAI_API_KEY")
    group = Agent(None, None, None, config).ai.config
    assert (group.ai_api_key, group.ai_base_url, group.ai_model) == ("other", "https://example.org/v1", config.ai_model)
    assert not Agent(None, None, None, replace(config, ai_api_key=None)).ai.config.ai_configured


async def test_offline_gate_and_dedup(agent):
    conn = await agent.db.get_business_connection("bc")
    msg = SimpleNamespace(chat=SimpleNamespace(id=202), from_user=SimpleNamespace(id=202), text="го в кс",
                          message_id=1, date=datetime.now(timezone.utc), has_protected_content=False)
    agent.ask = AsyncMock(return_value='{"friendly":true,"request":true,"unknown":false,"reply":"Заходи в ДС"}')
    await agent.incoming(conn, msg)
    agent.ask.assert_not_called()
    agent.presence = AsyncMock(return_value="офлайн")
    msg.message_id = 2
    await agent.incoming(conn, msg)
    await agent.incoming(conn, msg)
    assert agent.bot.send_message.await_count == 2
    assert agent.bot.send_message.await_args.args[0] == 202
    assert "Привет, Паша" in agent.bot.send_message.await_args.args[1]
    assert agent.bot.send_message.await_args.kwargs["business_connection_id"] == "bc"


async def test_privacy_and_removal(agent):
    assert (await handle(agent, 999, "on"))[1] is None
    await handle(agent, 101, "План 8-11 тренировка, в 12 дома")
    p = await agent.profile(101)
    now = local_time(p).replace(hour=9)
    assert current_slot(p["plan"], now)
    assert shared_facts(p, await agent.contact(101, 202), now)["расписание"] == p["plan"]
    await handle(agent, 101, "Доступ Паша | занятость")
    assert shared_facts(p, await agent.contact(101, 202), now) == {"занятость":"занят"}
    await handle(agent, 101, "Доступ Паша | подробно")
    assert "тренировка" in str(shared_facts(p, await agent.contact(101, 202), now))
    await handle(agent, 101, "Паша не говори про тренировки")
    assert not shared_facts(p, await agent.contact(101, 202), now)
    with pytest.raises(ValueError):
        await handle(agent, 101, "Завтра в 12 напиши Паша что я дома")
    await handle(agent, 101, "Доступ Паша | нет")
    await handle(agent, 101, "Завтра в 12 напиши Паша что я дома")
    await agent.db.execute("DELETE FROM agents WHERE owner=101")
    assert not await agent.contact(101, 202)
    assert not await agent.db.scalar("SELECT COUNT(*) FROM agent_jobs")


async def test_schedule_and_reminder(agent):
    await handle(agent, 101, "Пояс +05:30")
    await handle(agent, 101, "Напоминание 00:00")
    await handle(agent, 101, "Завтра в 12 напиши Паша что я дома")
    row = await agent.db.fetchone("SELECT * FROM agent_jobs")
    assert row["body"] == "я дома"
    assert datetime.fromtimestamp(row["due"], local_time(await agent.profile(101)).tzinfo).hour == 12
    await agent.db.execute("UPDATE agent_jobs SET due=strftime('%s','now')")
    await agent.tick()
    await agent.tick()
    assert agent.bot.send_message.await_count == 2
    assert await agent.db.scalar("SELECT status FROM agent_jobs") == "sent"


async def test_cross_chat_facts_and_priority(agent):
    await handle(agent, 101, "Контакт 303 | Мама | мама")
    await handle(agent, 101, "Приоритет Мама | да")
    await handle(agent, 101, "Доступ Мама | подробно")
    statement = SimpleNamespace(chat=SimpleNamespace(id=202), text="Я уже играю в КС", message_id=18,
                                date=datetime.now(timezone.utc), has_protected_content=False)
    await agent.activity(101, statement)
    p = await agent.profile(101)
    assert shared_facts(p, await agent.contact(101, 303), local_time(p))["подтверждено владельцем"] == "играю в кс"
    await handle(agent, 101, "Маме не говори что я играю")
    await agent.db.execute("UPDATE agents SET active_at=0")
    agent.presence = AsyncMock(return_value="офлайн")
    agent.ask = AsyncMock(return_value='{"request":true,"unknown":false,"reply":"готово"}')
    request = SimpleNamespace(chat=SimpleNamespace(id=303), from_user=SimpleNamespace(id=303), text="выйди на улицу",
                              message_id=19, date=datetime.now(timezone.utc), has_protected_content=False)
    await agent.incoming(await agent.db.get_business_connection("bc"), request)
    assert "играю" not in str(agent.ask.await_args)
    assert "Запрос !" in agent.bot.send_message.await_args_list[0].args[1]
    assert "уже передал" in agent.bot.send_message.await_args.args[1]


async def test_online_before_send(agent):
    agent.presence = AsyncMock(side_effect=["офлайн", "онлайн"])
    agent.ask = AsyncMock(return_value='{"request":false,"unknown":false,"reply":"привет"}')
    request = SimpleNamespace(chat=SimpleNamespace(id=202), from_user=SimpleNamespace(id=202), text="привет",
                              message_id=20, date=datetime.now(timezone.utc), has_protected_content=False)
    await agent.incoming(await agent.db.get_business_connection("bc"), request)
    agent.bot.send_message.assert_not_called()


async def test_live_username_and_restart(agent):
    from telethon.tl.types import User
    client = AsyncMock()
    client.get_entity.return_value = User(id=303, username="esg_support")
    agent.userbot = SimpleNamespace(ready=True, client=client)
    await handle(agent, 101, "Контакт @esg_support | Я | тестовый")
    client.get_entity.assert_awaited_once_with("@esg_support")
    await handle(agent, 101, "Приоритет Я | да")
    await handle(agent, 101, "Контакт https://t.me/esg_support | Друг | близкий")
    plan = "19-20 репетитор 20-22 свободен 22-24 сплю"
    await handle(agent, 101, plan)
    assert plan in (await handle(agent, 101, "План дня"))[0]
    await agent.db.close()
    await agent.db.connect()
    profile = await agent.profile(101)
    assert profile["enabled"] and profile["plan"] == plan
    contact = await agent.contact(101, 303)
    assert contact["priority"] and contact["name"] == "Друг"
    await handle(agent, 101, "Доступ Друг | занятость")
    contact = await agent.contact(101, 303)
    for hour, expected in [(19, "занят"), (20, "свободен"), (22, "занят")]:
        assert shared_facts(profile, contact, local_time(profile).replace(hour=hour))["занятость"] == expected
    client.get_entity.return_value = User(id=404, bot=True)
    with pytest.raises(ValueError):
        await handle(agent, 101, "Контакт @bad_bot | Не человек | бот")
    assert not await agent.contact(101, 404)


async def test_freeform_setup(agent):
    agent.ask = AsyncMock(side_effect=[
        '{"question":"Как его называть?"}',
        '{"command":"Контакт 303 | Ваня | друг"}',
        '{"command":"Контакт 303 | Иван | друг"}',
        '{"command":"Приоритет 303 | да"}',
        '{"command":"all"}',
    ])
    await handle(agent, 101, "setup")
    assert "называть" in (await handle(agent, 101, "запомни 303 это друг"))[0]
    _, markup = await handle(agent, 101, "пусть будет Ваня")
    old = markup.inline_keyboard[0][0].callback_data[3:]
    assert not await agent.contact(101, 303)
    _, markup = await handle(agent, 101, "Лучше Иван")
    token = markup.inline_keyboard[0][0].callback_data[3:]
    with pytest.raises(ValueError):
        await handle(agent, 101, old)
    await handle(agent, 101, token)
    assert (await agent.contact(101, 303))["name"] == "Иван"
    with pytest.raises(ValueError):
        await handle(agent, 101, token)
    _, markup = await handle(agent, 101, "Дай ему высокий приоритет")
    await handle(agent, 101, markup.inline_keyboard[0][0].callback_data[3:])
    assert (await agent.contact(101, 303))["priority"]
    with pytest.raises(ValueError):
        await handle(agent, 101, "открой всё")
    assert not (await agent.profile(101))["all_chats"]
    await handle(agent, 101, "finish")
    assert 101 not in agent.setup


async def test_business_username_revalidated(agent):
    from bot.handlers.agent import resolve
    await agent.db.cache_business_message("bc", 404, 11, 404, "Дима", "esg_support", "test",
                                          None, None, 123)
    agent.bot.get_chat.return_value = SimpleNamespace(id=404, username="new_owner", type="private")
    with pytest.raises(ValueError):
        await resolve(agent, 101, "@esg_support")
    agent.bot.get_chat.return_value = SimpleNamespace(id=404, username="ESG_support", type="private")
    assert await resolve(agent, 101, "@esg_support") == 404
    with pytest.raises(ValueError):
        await resolve(agent, 102, "@esg_support")


async def test_esgram_id_after_failed_lookup(agent):
    await handle(agent, 101, "setup")
    await handle(agent, 101, "Запомни @esg_support как Я, это мой тестовый аккаунт")
    preview, buttons = await handle(agent, 101, "404")
    assert "404" in preview and "Я · тестовый аккаунт" in preview
    await handle(agent, 101, buttons.inline_keyboard[0][0].callback_data[3:])
    assert (await agent.contact(101, 404))["name"] == "Я"


async def test_away_does_not_override_online_or_return(agent):
    await handle(agent, 101, "away")
    profile = await agent.profile(101)
    assert agent.may_reply(profile, "скрыт")
    assert not agent.may_reply(profile, "онлайн")
    assert not agent.may_reply(profile, "недавно в сети")
    await handle(agent, 101, "back")
    assert not agent.may_reply(await agent.profile(101), "неизвестно")
    await handle(agent, 101, "away")
    await handle(agent, 101, "off")
    await handle(agent, 101, "on")
    assert not agent.may_reply(await agent.profile(101), "скрыт")


async def test_scenario_and_priority_without_model(agent):
    agent.ask = AsyncMock(side_effect=TimeoutError)
    await handle(agent, 101, "setup")
    scenario = "если я занят или сплю, пиши до скольки,\nиначе если свободен, пиши заходи в ДС"
    for text in ("Сценарий Паша-" + scenario, "Выдай Паше высокий приоритет"):
        preview, buttons = await handle(agent, 101, text)
        assert "Сохранить?" in preview
        await handle(agent, 101, buttons.inline_keyboard[0][0].callback_data[3:])
    agent.ask.assert_not_called()
    contact = await agent.contact(101, 202)
    assert contact["priority"] and contact["scenario"] == scenario


async def test_plan_delivery_and_revocation(agent):
    await handle(agent, 101, "План 00-24 тренировка")
    await handle(agent, 101, "Приоритет Паша | да")
    await handle(agent, 101, "away")
    agent.ask = AsyncMock(side_effect=TimeoutError)
    conn = await agent.db.get_business_connection("bc")
    msg = SimpleNamespace(chat=SimpleNamespace(id=202), from_user=SimpleNamespace(id=202),
                          text="Скинь план на сегодня", message_id=1,
                          date=datetime.now(timezone.utc), has_protected_content=False)
    await agent.incoming(conn, msg)
    assert "тренировка" in agent.bot.send_message.await_args.args[1]
    await handle(agent, 101, "Доступ Паша | нет")
    await handle(agent, 101, "Контакт 202 | Паша | друг")
    await agent.db.execute("UPDATE agent_contacts SET last_reply=0")
    msg.message_id += 1
    await agent.incoming(conn, msg)
    assert "закрыт" in agent.bot.send_message.await_args.args[1]
    agent.ask.assert_not_called()


async def test_priority_preserves_scenario_answer(agent):
    await handle(agent, 101, "Приоритет Паша | да")
    await handle(agent, 101, "Сценарий Паша | если занят, скажи до скольки")
    await handle(agent, 101, "План 00-24 сплю")
    agent.presence = AsyncMock(return_value="офлайн")
    agent.ask = AsyncMock(return_value='{"reply":"Занят до 00:00","request":true,"unknown":false}')
    msg = SimpleNamespace(chat=SimpleNamespace(id=202), from_user=SimpleNamespace(id=202),
                          text="Пойдём играть?", message_id=3,
                          date=datetime.now(timezone.utc), has_protected_content=False)
    await agent.incoming(await agent.db.get_business_connection("bc"), msg)
    assert agent.ask.await_args.args[1]["доступные факты"]["текущий статус до"] == "00:00"
    assert "Занят до 00:00" in agent.bot.send_message.await_args.args[1]


async def test_offline_fallback_and_plan_scope(agent):
    await handle(agent, 101, "Занят до 15:30 личная встреча")
    profile = await agent.profile(101)
    facts = shared_facts(profile, await agent.contact(101, 202), local_time(profile))
    assert "личная встреча" not in str(facts)
    agent.presence = AsyncMock(return_value="офлайн")
    agent.ask = AsyncMock(side_effect=TimeoutError)
    msg = SimpleNamespace(chat=SimpleNamespace(id=202), from_user=SimpleNamespace(id=202),
                          text="Го играть?", message_id=4, date=datetime.now(timezone.utc),
                          has_protected_content=False)
    await agent.incoming(await agent.db.get_business_connection("bc"), msg)
    assert "до 15:30" in agent.bot.send_message.await_args.args[1]

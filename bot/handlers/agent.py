import asyncio
from aiogram.exceptions import TelegramAPIError
from aiogram.types import KeyboardButton, KeyboardButtonRequestUsers, ReplyKeyboardMarkup, ReplyKeyboardRemove
import re
from telethon.tl.types import User
from telethon.errors import RPCError
from aiogram.fsm.context import FSMContext
import time
from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from ..services.agent import Agent, GAME_WORDS, INTERVAL, local_time, slot_status
from ..services.ai import AIError
from ..services.agent_dialog import active, configure, EXIT, NeedsSelection, preview_draft

router = Router(name="agent")
HELP = """Нажми «Настройка агента» и пиши своими словами. Например, «Запомни @pasha как Пашу, это друг». Можно переслать сообщение, затем написать, как запомнить человека.

Для ручного ввода вне режима настройки:

Имя Егор
Пояс +03:00
Напоминание 08:00
План 8–11 тренировка, в 12 дома
Занят до 15:30 играю в КС
Свободен
Сегодня в 12:00 напиши @pasha что я дома
Отмена 12

Контакт @pasha | Паша | мой близкий друг
Сценарий Паша | Если позовёт в КС и я свободен, предложи зайти в ДС
Приоритет Паша | да
Доступ Паша | занятость
Маме не говори про игры — скроет игровые занятия и отключит сценарий для мамы
Убрать Паша

Новые контакты видят план дня. Чтобы закрыть его, напиши «Доступ Паша | нет». Вместо @ника можно указать ID. Доступ — нет, занятость, план или подробно. Подробно открывает весь сегодняшний план и подтверждённое занятие. Приоритетные обращения всегда пересылаются тебе."""
SCHEDULE = re.compile(r"(сегодня|завтра)\s+в\s+(\d{1,2})(?::(\d\d))?\s+напиши\s+(?:контакту\s+)?(@?\S+?)[,:]?\s+(?:что\s+)?(.+)", re.I | re.S)
ACTION = re.compile(r"^(?:имя|пояс|напоминание|план|занят до|контакт|сценарий|приоритет|доступ|убрать|отмена)\s+|^свободен$|^(?:сегодня|завтра) в .+ напиши |^\S+ не говори ", re.I)


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data="ag:" + action) for label, action in row] for row in rows
    ])


HOME = keyboard([[("Настройка агента", "setup")], [("Настройки", "menu"), ("Контакты", "contacts")],
                 [("Мой день", "day"), ("План недели", "week")],
                 [("Поручения", "jobs"), ("Как настроить", "help")]])


async def resolve(agent, owner, raw):
    db = agent.db
    raw = re.sub(r"^(?:https?://)?t\.me/", "@", raw.strip().rstrip("/"), flags=re.I)
    if re.fullmatch(r"[1-9]\d{0,15}", raw):
        return int(raw)
    if raw.startswith("@"):
        if not re.fullmatch(r"@[a-zA-Z0-9_]{1,32}", raw):
            raise ValueError("Проверь написание @ника или укажи Telegram ID.")
        if agent.userbot.ready:
            try:
                user = await asyncio.wait_for(agent.userbot.client.get_entity(raw), timeout=8)
            except (ValueError, RPCError, OSError, TimeoutError, RuntimeError):
                pass
            else:
                if not isinstance(user, User) or user.bot or user.deleted:
                    raise ValueError("Нужен личный аккаунт пользователя Telegram.")
                return user.id
        # Stale usernames can change hands. Only use cached IDs after Telegram verifies them.
        candidates = await db.fetchall(
            "SELECT DISTINCT m.chat_id FROM business_messages m JOIN business_connections b ON b.id=m.bc_id "
            "WHERE b.user_id=? AND b.enabled=1 AND m.from_id=m.chat_id AND m.from_username=? COLLATE NOCASE "
            "AND m.chat_id>0 LIMIT 3", (owner, raw[1:]))
        for row in candidates:
            try:
                chat = await asyncio.wait_for(agent.bot.get_chat(row[0]), timeout=4)
            except (TelegramAPIError, OSError, TimeoutError):
                continue
            if chat.type == "private" and chat.id == row[0] and (chat.username or "").casefold() == raw[1:].casefold():
                return chat.id
        raise NeedsSelection("Не смог подтвердить ник. В «Настройке агента» можно выбрать человека через Telegram.")
    else:
        contacts = await db.fetchall("SELECT * FROM agent_contacts WHERE owner=?", (owner,))
        matches = [c["peer"] for c in contacts if raw.casefold() == c["name"].casefold() or
                   (c["name"].casefold().endswith("а") and raw.casefold() in {c["name"][:-1].casefold() + suffix for suffix in ("е", "у", "и")})]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError("Есть несколько контактов с таким именем. Пришли @ник или ID.")
    raise ValueError("Укажи числовой Telegram ID или @ник пользователя.")


def clock(hour, minute):
    if int(hour) > 23 or int(minute or 0) > 59:
        raise ValueError("Время должно быть от 00:00 до 23:59.")
    return int(hour), int(minute or 0)


async def handle(agent: Agent, uid, text, direct=False):
    db = agent.db
    p = await agent.profile(uid)
    if not p:
        agent.setup.pop(uid, None)
    if await db.is_banned(uid):
        return "Использование бота ограничено администратором.", None
    if not p:
        return "Доступ выдаёт администратор. Твой ID " + str(uid), None
    local = local_time(p)
    today = local.date().isoformat()
    raw = text.strip()
    if not direct and (raw in ("setup", "finish") or raw.startswith(("save:", "discard:")) or active(agent, uid)):
        return await configure(agent, uid, raw, p, handle, resolve, keyboard, SCHEDULE)
    raw = re.sub(r"^(план(?: на сегодня)?|контакт)(?:\s*:\s*|\s+)",
                 lambda m: "План " if m[1].casefold().startswith("план") else "Контакт ", raw, flags=re.I)
    if INTERVAL.match(raw):
        raw = "План " + raw
    cmd = raw.casefold()
    if cmd in ("menu", "", "настройки"):
        conn = await db.get_user_business_connection(uid)
        connected = conn and conn["enabled"] and conn["can_reply"]
        status = await agent.presence(uid)
        enabled = bool(p["enabled"])
        title = "Включён" if enabled else "На паузе"
        lines = [title + " · " + (p["name"] or "задай имя"), "Доступ к агенту выдан", f"Местное время {local:%H:%M} · напоминание {p['reminder'] or 'выкл'}",
                 "Статус Telegram — " + status, "Ассистент чатов — " + ("подключён" if connected else "нужны права ответа"),
                 f"{agent.provider} · {agent.ai.config.ai_model} — " + ("ключ задан" if agent.ai.config.ai_configured else "нет ключа на сервере"),
                 "Отвечаю выбранным контактам при подтверждённом офлайне. Если статус скрыт или неизвестен, нажми «Я отошёл на час». Первое твоё сообщение в подключённом чате отменит этот режим. Для ответов передаю провайдеру ИИ последние реплики этого чата и разрешённые сведения. История агента хранится 7 дней.",
                 "Сообщения вроде «Я играю в КС» учитываю как занятость на час. Для плана недели — " + ("все доступные бизнес-чаты" if p["all_chats"] else "только выбранные контакты") + ".",
                 "Нажми «Настройка агента» и напиши «Меня зовут Егор» или «Запомни @pasha как Пашу, он мой друг»."]
        rows = [[("Настройка агента", "setup")], [("Приостановить", "off") if enabled else ("Включить агента", "on")],
                [("Контакты", "contacts"), ("Как настроить", "help")],
                [("Мой день", "day"), ("Поручения", "jobs")],
                [("План недели", "week")],
                [("План только по выбранным", "limited") if p["all_chats"] else ("Разрешить все чаты для плана", "all")]]
        if enabled:
            away = p["away_until"] > time.time()
            rows.insert(1, [("Я вернулся", "back") if away else ("Я отошёл на час", "away")])
            if away:
                until = datetime.fromtimestamp(p["away_until"], local.tzinfo)
                lines.insert(3, f"Режим отсутствия до {until:%H:%M}")
        outcome = agent.outcomes.get(uid)
        if outcome:
            when = datetime.fromtimestamp(outcome[0], local.tzinfo)
            lines.insert(4, f"Последнее входящее · {when:%d.%m %H:%M} · {outcome[1]}")
        else:
            lines.insert(4, "После запуска агента входящих для обработки пока нет.")
        return "\n".join(lines), keyboard(rows)
    if cmd in ("away", "back"):
        if not p["enabled"]:
            raise ValueError("Сначала включи агента.")
        await db.execute("UPDATE agents SET away_until=? WHERE owner=? AND enabled=1",
                         (int(time.time()) + 3600 if cmd == "away" else 0, uid))
        return await handle(agent, uid, "menu", direct=True)
    if cmd == "help":
        return HELP, HOME
    if cmd in ("on", "off"):
        if cmd == "on" and not p["name"]:
            raise ValueError("Сначала напиши «Имя Егор», указав своё имя.")
        if cmd == "on" and not agent.ai.config.ai_configured:
            raise ValueError("На сервере нужен ключ группового ИИ или OPENAI_API_KEY. Не отправляй ключ в чат.")
        await db.execute("UPDATE agents SET enabled=?,away_until=0 WHERE owner=?", (int(cmd == "on"), uid))
        if cmd == "off":
            await db.execute("UPDATE agent_jobs SET status='cancelled' WHERE owner=? AND status='pending'", (uid,))
        return await handle(agent, uid, "menu", direct=True)
    if cmd in ("all", "limited"):
        await db.execute("UPDATE agents SET all_chats=? WHERE owner=?", (int(cmd == "all"), uid))
        return ("Для плана недели провайдер ИИ получит до 100 последних текстов из доступных бизнес-чатов." if cmd == "all"
                else "Для плана используются только выбранные контакты."), HOME
    if cmd == "contacts":
        rows = await db.fetchall("SELECT * FROM agent_contacts WHERE owner=? ORDER BY priority DESC,name", (uid,))
        body = [f"{c['name']} · {c['peer']} · {c['relation']} · расписание: {c['share'] if c['share'] != 'нет' else 'скрыто'}" +
                (" · высокий приоритет" if c["priority"] else "") + (" · ограничен" if c["restricted"] else "") + ("\n" + c["scenario"] if c["scenario"] else "") for c in rows]
        return "\n\n".join(body + ["Нажми «Настройка агента» и напиши «Запомни @pasha как Пашу, он мой друг».\nПодойдут также ссылка t.me или числовой ID. Запускать бота собеседнику не нужно."]), HOME
    if cmd in ("day", "план", "план дня", "план на сегодня", "мой день"):
        plan = p["plan"] if p["plan_date"] == today else "Плана пока нет."
        activity = p["activity"] if p["busy_until"] > time.time() else ""
        status = activity or slot_status(plan, local)
        return f"Мой день · {local:%d.%m · %H:%M}\n{plan}\nСейчас · {status}\n\nЧтобы заменить план, напиши «План 8–11 тренировка, в 12 дома» или ответь на это сообщение.", HOME
    if cmd in ("week", "план недели", "план на неделю"):
        if not p["enabled"]:
            raise ValueError("Сначала включи агента.")
        return await agent.weekly(p), HOME
    if cmd == "jobs":
        jobs = await db.fetchall("SELECT * FROM agent_jobs WHERE owner=? ORDER BY id DESC LIMIT 20", (uid,))
        labels = {"pending":"ожидает", "sent":"отправлено", "cancelled":"отменено", "failed":"ошибка",
                  "skipped":"пропущено", "sending":"отправляется", "uncertain":"проверь доставку"}
        return "\n".join(f"№{j['id']} · {datetime.fromtimestamp(j['due'], local.tzinfo):%d.%m %H:%M} · {j['peer']} · "
                         f"{labels[j['status']]} · {j['body'][:80]}" for j in jobs) or "Поручений пока нет.", HOME
    if match := SCHEDULE.fullmatch(raw):
        if not p["enabled"]:
            raise ValueError("Сначала включи агента.")
        day, h, m, who, body = match.groups()
        hour, minute = clock(h, m)
        due = local.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=int(day.lower()=="завтра"))
        peer = await resolve(agent, uid, who)
        c = await agent.contact(uid, peer)
        if c and (c["restricted"] == 1 or c["restricted"] == 2 and GAME_WORDS.search(body)):
            raise ValueError("Для этого контакта действует запрет. Сначала явно задай доступ.")
        if not c or due <= local or len(body) > 3000:
            raise ValueError("Нужны выбранный контакт, будущее время и текст до 3000 знаков.")
        job = await db.execute("INSERT INTO agent_jobs(owner,peer,due,body) VALUES(?,?,?,?)", (uid, peer, int(due.timestamp()), body))
        return f"№{job} · {due:%d.%m %H:%M} → {c['name']} ({peer})\n{body}\nДля отмены напиши «Отмена {job}».", HOME
    if match := re.fullmatch(r"отмена (\d{1,15})", cmd):
        row = await db.fetchone("UPDATE agent_jobs SET status='cancelled' WHERE id=? AND owner=? AND status='pending' RETURNING id",
                                (int(match[1]), uid))
        await db.conn.commit()
        return ("Поручение отменено." if row else "Такого ожидающего поручения нет."), HOME
    if match := re.fullmatch(r"пояс ([+-]?)(\d{1,2})(?::(\d\d))?", cmd):
        sign, h, m = match.groups()
        minutes = int(h)*60+int(m or 0)
        if minutes > 840 or int(m or 0) > 59:
            raise ValueError("Пример часового пояса +03:00.")
        await db.execute("UPDATE agents SET offset=? WHERE owner=?", (-minutes if sign == "-" else minutes, uid))
    elif cmd == "напоминание выкл":
        await db.execute("UPDATE agents SET reminder='' WHERE owner=?", (uid,))
    elif match := re.fullmatch(r"напоминание (\d{1,2}):(\d\d)", cmd):
        h, m = clock(*match.groups())
        await db.execute("UPDATE agents SET reminder=? WHERE owner=?", (f"{h:02}:{m:02}", uid))
    elif cmd.startswith("имя ") and 0 < len(raw[4:].strip()) <= 50:
        await db.execute("UPDATE agents SET name=? WHERE owner=?", (raw[4:].strip(), uid))
    elif cmd.startswith("план "):
        plan = raw[5:].strip()
        if not plan or len(plan) > 2000:
            raise ValueError("Нужен план до 2000 знаков. Предыдущий план сохранён.")
        await db.execute("UPDATE agents SET plan_date=?,plan=? WHERE owner=?", (today, plan, uid))
        return await handle(agent, uid, "day", direct=True)
    elif cmd == "свободен":
        await db.execute("UPDATE agents SET busy_until=?,activity='свободен' WHERE owner=?", (int(time.time()) + 3600, uid))
        return "В течение часа буду учитывать, что ты свободен.", HOME
    elif match := re.fullmatch(r"занят до (\d{1,2})(?::(\d\d))? (.{1,200})", raw, re.I):
        h, m = clock(match[1], match[2])
        end = local.replace(hour=h, minute=m, second=0, microsecond=0)
        if end <= local:
            end += timedelta(days=1)
        await db.execute("UPDATE agents SET busy_until=?,activity=? WHERE owner=?", (int(end.timestamp()), match[3], uid))
    elif cmd.startswith("контакт "):
        parts = [v.strip() for v in raw[8:].split("|")]
        if len(parts) != 3 or not all(parts) or len(parts[1]) > 50 or len(parts[2]) > 250:
            raise ValueError("Пример: Контакт @pasha | Паша | близкий друг")
        peer = await resolve(agent, uid, parts[0])
        if peer == uid:
            raise ValueError("Выбери собеседника.")
        await db.execute("INSERT INTO agent_contacts(owner,peer,name,relation,share) VALUES(?,?,?,?,'план') "
                         "ON CONFLICT(owner,peer) DO UPDATE SET name=excluded.name,relation=excluded.relation",
                         (uid, peer, parts[1], parts[2]))
        return f"Контакт сохранён · {parts[1]} ({peer}) · {parts[2]}\n" + (await handle(agent, uid, "contacts", direct=True))[0], HOME
    elif cmd.startswith("убрать "):
        peer = await resolve(agent, uid, raw[7:].strip())
        if not await agent.contact(uid, peer):
            raise ValueError("Этого контакта нет в твоём списке.")
        await db.execute("DELETE FROM agent_contacts WHERE owner=? AND peer=?", (uid, peer))
    elif match := re.fullmatch(r"(\S+) не говори (.+)", raw, re.I):
        peer = await resolve(agent, uid, match[1])
        if not await agent.contact(uid, peer):
            raise ValueError("Укажи сохранённое имя или ID.")
        games = bool(GAME_WORDS.search(match[2]))
        await db.execute("UPDATE agent_contacts SET restricted=? WHERE owner=? AND peer=?", (2 if games else 1, uid, peer))
        jobs = await db.fetchall("SELECT id,body FROM agent_jobs WHERE owner=? AND peer=? AND status='pending'", (uid, peer))
        for job in jobs:
            if not games or GAME_WORDS.search(job["body"]):
                await db.execute("UPDATE agent_jobs SET status='cancelled' WHERE id=? AND status='pending'", (job["id"],))
        subject = "игровые занятия" if games else "весь план и занятие"
        return f"Скрыты {subject}. История и сценарий исключены из ответов, связанные поручения отменены. Команда «Доступ» снимает ограничение.", HOME
    elif match := re.fullmatch(r"(сценарий|приоритет|доступ) (.+?)\s*\|\s*(.{1,900})", raw, re.I | re.S):
        kind, who, value = match.groups()
        peer = await resolve(agent, uid, who.strip())
        if not await agent.contact(uid, peer):
            raise ValueError("Сначала добавь контакт.")
        kind = kind.casefold()
        if kind == "приоритет" and value.lower() in ("да", "нет"):
            await db.execute("UPDATE agent_contacts SET priority=? WHERE owner=? AND peer=?", (int(value.lower()=="да"), uid, peer))
        elif kind == "доступ" and value.lower() in ("нет", "занятость", "план", "подробно"):
            await db.execute("UPDATE agent_contacts SET share=?, restricted=0 WHERE owner=? AND peer=?", (value.lower(), uid, peer))
            await db.execute("DELETE FROM agent_events WHERE owner=? AND peer=?", (uid,peer))
        elif kind == "сценарий":
            await db.execute("UPDATE agent_contacts SET scenario=? WHERE owner=? AND peer=?", (value, uid, peer))
        else:
            raise ValueError("Приоритет — да или нет. Доступ — нет, занятость, план или подробно.")
    else:
        raise ValueError("Не понял настройку. Нажми «Как настроить».")
    if cmd.startswith(("приоритет ", "доступ ", "сценарий ", "убрать ")):
        return await handle(agent, uid, "contacts", direct=True)
    return await handle(agent, uid, "menu", direct=True)


async def respond(message, uid, text, agent, *, navigation=False):
    lock = agent.setup_locks.setdefault(uid, asyncio.Lock())
    if lock.locked():
        await message.answer("Ещё обрабатываю предыдущую настройку. Повтори через несколько секунд.")
        return
    async with lock:
        if navigation:
            agent.setup.pop(uid, None)
        await answer(message, uid, text, agent)


async def answer(message, uid, text, agent):
    try:
        body, markup = await handle(agent, uid, text)
    except ValueError as exc:
        body, markup = str(exc), keyboard(EXIT) if active(agent, uid) else HOME
    except AIError as exc:
        body, markup = str(exc), keyboard(EXIT) if active(agent, uid) else HOME
    except TimeoutError:
        body = "Истекло время ожидания. Можно ввести напрямую «Сценарий Паша | текст» или «Приоритет Паша | да»."
        markup = keyboard(EXIT) if active(agent, uid) else HOME
    session = active(agent, uid)
    if not session and text in ("выход", "готово", "стоп", "finish"):
        markup = ReplyKeyboardRemove()
    if session and session.get("selection"):
        request_id, nick, _ = session["selection"]
        picker = KeyboardButtonRequestUsers(request_id=request_id, user_is_bot=False, max_quantity=1,
                                            request_username=True, request_name=True)
        markup = ReplyKeyboardMarkup(keyboard=[
            [KeyboardButton(text="Выбрать пользователя", request_users=picker)],
            [KeyboardButton(text="Завершить настройку")]], resize_keyboard=True, one_time_keyboard=True)
    await message.answer("ESG · Агент\n" + body[:3950], reply_markup=markup, parse_mode=None)


@router.message(Command("agent"), F.chat.type == "private")
async def command(message: Message, command: CommandObject, agent: Agent, state: FSMContext):
    await state.clear()
    await respond(message, message.from_user.id, command.args or "menu", agent, navigation=not command.args or command.args == "menu")


@router.callback_query(F.data.startswith("ag:"), F.message.chat.type == "private")
async def callback(call: CallbackQuery, agent: Agent, state: FSMContext):
    await state.clear()
    await call.answer()
    await respond(call.message, call.from_user.id, call.data[3:], agent, navigation=not call.data.startswith(("ag:save:", "ag:discard:", "ag:finish")))


@router.message(StateFilter(None), F.chat.type == "private")
async def setup_text(message: Message, agent: Agent = None):
    from aiogram.dispatcher.event.bases import SkipHandler
    uid = message.from_user.id
    if not agent or not active(agent, uid):
        if message.users_shared or message.text == "Завершить настройку":
            return await message.answer("Режим настройки закрыт. Для новой настройки открой /agent.", reply_markup=ReplyKeyboardRemove())
        raise SkipHandler
    if (message.text or "").startswith("/") or not await agent.profile(uid) or await agent.db.is_banned(uid):
        agent.setup.pop(uid, None)
        raise SkipHandler
    session = active(agent, uid)
    if message.text == "Завершить настройку":
        agent.setup.pop(uid, None)
        return await message.answer("Настройка завершена.", reply_markup=ReplyKeyboardRemove())
    if message.users_shared or (session.get("selection") and (
            message.forward_origin or message.contact or re.fullmatch(r"[1-9]\d{0,15}", message.text or ""))):
        async with agent.setup_locks.setdefault(uid, asyncio.Lock()):
            session = active(agent, uid)
            selection = session and session.get("selection")
            shared = message.users_shared
            if not selection or (shared and (shared.request_id != selection[0] or len(shared.users) != 1)):
                return await message.answer("Выбор устарел. Открой настройку заново.")
            _, nick, value = selection
            author = getattr(message.forward_origin, "sender_user", None)
            if shared:
                author = shared.users[0]
                peer = author.user_id
            elif message.forward_origin:
                peer = getattr(author, "id", None)
            elif message.contact:
                peer = message.contact.user_id
            else:
                peer = int(message.text)
            username = getattr(author, "username", None)
            if not peer or peer == uid or getattr(author, "is_bot", False):
                return await message.answer("Не вижу ID другого человека. Попробуй «Выбрать пользователя».")
            if username and ("@" + username).casefold() != nick.casefold():
                return await message.answer(f"Это другой ник. Выбери {nick}.", parse_mode=None)
            session.pop("selection")
            session.update(peer=peer, until=time.monotonic()+900)
            profile = await agent.profile(uid)
            if not profile:
                return
            label = "@" + username if username else f"Ник {nick} не подтверждён. Проверь выбранный ID."
            body, markup = await preview_draft(agent, uid, session, f"Контакт {peer} | {value}",
                "\n" + label + "\nАвтоответы при офлайне. Новому контакту откроется план дня.",
                local_time(profile).date().isoformat(), keyboard)
            await message.answer("Пользователь выбран.", reply_markup=ReplyKeyboardRemove())
            return await message.answer("ESG · Агент\n" + body, reply_markup=markup, parse_mode=None)
    if message.forward_origin or message.contact:
        author = getattr(message.forward_origin, "sender_user", None)
        peer = message.contact.user_id if message.contact else getattr(author, "id", None)
        if not peer or peer == uid or getattr(author, "is_bot", False):
            body = "Не вижу ID собеседника. Пришли его @ник или ID."
            agent.setup[uid] = {"until": time.monotonic()+900}
        else:
            agent.setup[uid] = {"until": time.monotonic()+900, "peer": peer}
            body = f"Выбран собеседник {peer}. Как его запомнить?"
        return await message.answer("ESG · Агент\n" + body, reply_markup=keyboard(EXIT))
    if not message.text:
        return await message.answer("Напиши настройку текстом или перешли сообщение человека.", reply_markup=keyboard(EXIT))
    await respond(message, uid, message.text, agent)


@router.message(StateFilter(None), F.chat.type == "private", F.text,
                F.text.strip().regexp(ACTION) | F.text.strip().regexp(r"(?i)^(?:(?:план|контакт)\s*:|план$|мой день$)") |
                F.text.strip().regexp("^" + INTERVAL.pattern) |
                F.reply_to_message.text.startswith(("ESG · План дня", "ESG · Агент\nМой день")))
async def instructions(message: Message, agent: Agent = None):
    if agent is None or not await agent.profile(message.from_user.id):
        from aiogram.dispatcher.event.bases import SkipHandler
        raise SkipHandler
    reply = message.reply_to_message
    text = message.text
    if reply and reply.from_user and reply.from_user.id == message.bot.id and (reply.text or "").startswith(
            ("ESG · План дня", "ESG · Агент\nМой день")) and not ACTION.match(text.strip()) and not re.match(r"(?:план|контакт):", text.strip(), re.I):
        text = "План " + text
    await respond(message, message.from_user.id, text, agent)

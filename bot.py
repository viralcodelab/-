"""Standalone Telegram bot that demonstrates paid access to a private channel.

Uses only Python's standard library. The demo button simulates payment; it does
not charge anyone. Afterward, the bot creates a join-request button and approves
the request only for the Telegram account that initiated the demo.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any


logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
LOG = logging.getLogger("telegram-demo-bot")


def load_local_env() -> None:
    """Load a small KEY=VALUE .env file without overriding real environment variables."""
    env_file = os.path.join(os.path.dirname(__file__), ".env")
    try:
        with open(env_file, encoding="utf-8") as file:
            for line in file:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
    except FileNotFoundError:
        pass


load_local_env()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHANNEL_ID = os.getenv("CHANNEL_ID", "").strip()
DEMO_MODE = os.getenv("DEMO_MODE", "true").strip().lower() in {"1", "true", "yes", "on"}
INVITE_TTL_MINUTES = max(5, min(1440, int(os.getenv("INVITE_TTL_MINUTES", "60"))))
API_ROOT = f"https://api.telegram.org/bot{BOT_TOKEN}"
PENDING_INVITES: dict[str, int] = {}


class TelegramError(RuntimeError):
    pass


def telegram(method: str, payload: dict[str, Any] | None = None) -> Any:
    """Call the Telegram Bot API and return its result."""
    body = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        f"{API_ROOT}/{method}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise TelegramError(f"Telegram API {method} returned HTTP {error.code}: {details}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise TelegramError(f"Telegram API {method} connection failed: {error}") from error
    if not data.get("ok"):
        raise TelegramError(f"Telegram API {method} failed: {data.get('description', 'unknown error')}")
    return data.get("result")


def button(text: str, callback_data: str) -> dict[str, str]:
    return {"text": text, "callback_data": callback_data}


def send_message(chat_id: int, text: str, keyboard: list[list[dict[str, str]]] | None = None) -> None:
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if keyboard:
        payload["reply_markup"] = {"inline_keyboard": keyboard}
    telegram("sendMessage", payload)


def answer_callback(callback_id: str, text: str = "", *, alert: bool = False) -> None:
    telegram("answerCallbackQuery", {
        "callback_query_id": callback_id,
        "text": text,
        "show_alert": alert,
    })


def start_message() -> str:
    return "Демо бот для проверки"


def send_start(chat_id: int) -> None:
    send_message(
        chat_id,
        start_message(),
        [[button("▶ Показать подключение", "demo_start")], [button("Как это работает", "how_it_works")]],
    )


def send_demo_confirmation(chat_id: int) -> None:
    send_message(
        chat_id,
        "Оплата",
        [[button("✅ Симулировать успешную оплату", "demo_paid")], [button("Отмена", "back_start")]],
    )


def request_channel_access(chat_id: int, user_id: int) -> None:
    if not CHANNEL_ID:
        send_message(
            chat_id,
            "Демо оплаты пройдено ✅\n\n"
            "Укажите CHANNEL_ID и добавьте бота администратором канала с правом "
            "приглашать пользователей. После этого бот сможет одобрять заявки на вступление.",
            [[button("Показать шаги подключения", "how_it_works")]],
        )
        return

    expires = datetime.now(timezone.utc) + timedelta(minutes=INVITE_TTL_MINUTES)
    invite = telegram("createChatInviteLink", {
        "chat_id": CHANNEL_ID,
        "name": f"demo-{user_id}-{int(time.time())}",
        "expire_date": int(expires.timestamp()),
        "creates_join_request": True,
    })
    PENDING_INVITES[invite["invite_link"]] = user_id
    send_message(
        chat_id,
        "Оплата подтверждена ✅\n\n"
        "Нажмите кнопку, чтобы запросить вступление. Я автоматически одобрю вашу заявку.",
        [[{"text": "Запросить доступ в канал", "url": invite["invite_link"]}]],
    )


def process_update(update: dict[str, Any]) -> None:
    join_request = update.get("chat_join_request")
    if join_request:
        request_chat_id = str(join_request.get("chat", {}).get("id"))
        user_id = join_request.get("from", {}).get("id")
        invite_link = join_request.get("invite_link", {}).get("invite_link")
        expected_user_id = PENDING_INVITES.get(invite_link or "")
        if request_chat_id == CHANNEL_ID and user_id is not None and expected_user_id == user_id:
            telegram("approveChatJoinRequest", {"chat_id": CHANNEL_ID, "user_id": user_id})
            PENDING_INVITES.pop(invite_link, None)
            try:
                send_message(user_id, "Готово, вы вступили в канал ✅")
            except TelegramError:
                LOG.info("Approved join request for user %s", user_id)
        else:
            LOG.warning("Declining unmatched channel join request for user %s", user_id)
            if request_chat_id == CHANNEL_ID and user_id is not None:
                telegram("declineChatJoinRequest", {"chat_id": CHANNEL_ID, "user_id": user_id})
        return

    message = update.get("message")
    if message:
        chat_id = message["chat"]["id"]
        text = (message.get("text") or "").strip()
        if text.startswith("/start"):
            send_start(chat_id)
        elif text.startswith("/demo"):
            if DEMO_MODE:
                send_demo_confirmation(chat_id)
            else:
                send_message(chat_id, "Демонстрационный режим выключен. Для вступления перейдите по ссылке на сайт.")
        elif text.startswith("/help"):
            send_message(chat_id, "Команды: /start — начать, /demo — показать тестовый сценарий, /help — помощь.")
        else:
            send_message(chat_id, "Нажмите /start, чтобы увидеть демонстрацию подключения.")
        return

    query = update.get("callback_query")
    if not query:
        return
    data = query.get("data", "")
    chat_id = query.get("message", {}).get("chat", {}).get("id")
    user_id = query.get("from", {}).get("id")
    answer_callback(query["id"])
    if chat_id is None or user_id is None:
        return
    try:
        if data == "demo_start":
            if DEMO_MODE:
                send_demo_confirmation(chat_id)
            else:
                send_message(chat_id, "Демо-оплата выключена. Перейдите на сайт клуба, чтобы оформить подписку.")
        elif data == "demo_paid":
            if DEMO_MODE:
                request_channel_access(chat_id, user_id)
            else:
                send_message(chat_id, "Демонстрационный режим выключен.")
        elif data == "how_it_works":
            send_message(
                chat_id,
                "1. Пользователь оплачивает подписку на сайте.\n"
                "2. Сервер подтверждает платёж через Stripe webhook.\n"
                "3. Сервер сообщает боту, что доступ оплачен.\n"
                "4. Бот отправляет кнопку для запроса доступа и автоматически одобряет заявку.\n\n"
                "Сейчас шаг оплаты только имитируется кнопкой демо.",
                [[button("▶ Показать подключение", "demo_start")]],
            )
        elif data == "back_start":
            send_start(chat_id)
    except TelegramError:
        LOG.exception("Could not process callback %s", data)
        send_message(chat_id, "Не получилось выполнить действие. Проверьте настройки бота и права в канале.")


def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("Укажите BOT_TOKEN в переменных окружения (см. .env.example и README.md).")
    if not DEMO_MODE:
        LOG.warning("Demo mode is disabled. This bot only displays the demo flow and cannot grant paid access yet.")
    me = telegram("getMe")
    LOG.info("Bot @%s is running. Demo mode: %s", me.get("username"), DEMO_MODE)
    # Long polling and webhook delivery cannot run at the same time.
    telegram("deleteWebhook", {"drop_pending_updates": False})
    offset: int | None = None
    while True:
        try:
            payload: dict[str, Any] = {
                "timeout": 30,
                "allowed_updates": ["message", "callback_query", "chat_join_request"],
            }
            if offset is not None:
                payload["offset"] = offset
            updates = telegram("getUpdates", payload)
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    process_update(update)
                except TelegramError:
                    LOG.exception("Could not process update %s", update.get("update_id"))
        except TelegramError:
            LOG.exception("Polling failed; retrying in 3 seconds")
            time.sleep(3)


if __name__ == "__main__":
    main()

"""Bildirim kanalları: konsol (varsayılan) ve Telegram."""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request


class ConsoleNotifier:
    def send(self, text: str) -> None:
        print(text)
        print("-" * 60)


class TelegramNotifier:
    """TELEGRAM_BOT_TOKEN ve TELEGRAM_CHAT_ID ortam değişkenleriyle çalışır."""

    def __init__(self, token: str, chat_id: str):
        self.token = token
        self.chat_id = chat_id

    def send(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        data = urllib.parse.urlencode({"chat_id": self.chat_id, "text": text}).encode()
        with urllib.request.urlopen(url, data=data, timeout=15) as resp:
            body = json.load(resp)
        if not body.get("ok"):
            raise RuntimeError(f"Telegram hatası: {body}")


def default_notifier() -> ConsoleNotifier | TelegramNotifier:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat_id:
        return TelegramNotifier(token, chat_id)
    return ConsoleNotifier()

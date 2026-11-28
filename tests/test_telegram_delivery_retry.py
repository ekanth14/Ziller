"""Telegram alerts survive a brief network drop: retried before spooling, refused messages are not retried, and the
log names the error type without echoing transport text."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from telegram.error import BadRequest, NetworkError

from cryptoscope.telegram import gateway as gw


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def instant(_s):
        return None
    monkeypatch.setattr(gw.asyncio, "sleep", instant)


def _gateway(side_effect):
    g = gw.TelegramGateway(token="123456:fixture-token-value", owner_chat_id=999888, owner_user_id=999888)
    g.app = Mock()
    g.app.bot.send_message = AsyncMock(side_effect=side_effect)
    return g


def _connect_error():
    try:
        raise ConnectionResetError("transport text with 123456:fixture-token-value")
    except ConnectionResetError as low:
        try:
            raise NetworkError("httpx.ConnectError") from low
        except NetworkError as exc:
            return exc


def test_a_dropped_connection_is_retried_and_delivered(caplog):
    caplog.set_level("INFO", logger="cryptoscope.telegram.gateway")
    g = _gateway([_connect_error(), None])
    assert asyncio.run(g.send_alert("fill")) is True
    assert g.app.bot.send_message.await_count == 2
    assert "Delivered on retry 1 after: NetworkError <- ConnectionResetError" in caplog.text
    assert "fixture-token" not in caplog.text and "transport text" not in caplog.text


def test_three_network_failures_spool_with_the_error_type(caplog):
    g = _gateway([_connect_error(), _connect_error(), _connect_error()])
    with pytest.raises(ConnectionError, match="NetworkError"):
        asyncio.run(g.send_alert("fill"))
    assert g.app.bot.send_message.await_count == 3
    assert "Network delivery failed: NetworkError <- ConnectionResetError" in caplog.text
    assert "fixture-token" not in caplog.text


def test_a_refused_message_is_not_retried():
    g = _gateway([BadRequest("can't parse entities")])
    with pytest.raises(ConnectionError, match="BadRequest"):
        asyncio.run(g.send_alert("<b>broken"))
    assert g.app.bot.send_message.await_count == 1

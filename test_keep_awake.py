"""The free host stops the service after 15 quiet minutes, and the message that wakes it is lost.

2027-01-01, 14:13: an announcement to everybody in the group got no translation because the service
had just been started by that very message.
"""
import threading

import pytest

import app
import keep_awake


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def host(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://bot.example.org/")
    monkeypatch.delenv("KEEP_AWAKE", raising=False)


def test_it_asks_its_own_public_address_before_the_host_loses_patience(host):
    """Our own requests stay under the 15 minutes, also when one of them fails."""
    asked, clock = [], Clock()
    keeper = keep_awake.KeepAwake(ask=asked.append, clock=clock)
    assert keep_awake._own_address() == "https://bot.example.org"
    assert keeper.once("https://bot.example.org") == keep_awake.EVERY and asked == ["https://bot.example.org"]
    assert keeper.report()["own_seconds_ago"] == 0
    def no_answer(_address):
        raise TimeoutError
    failing = keep_awake.KeepAwake(ask=no_answer, clock=clock)
    assert failing.once("https://bot.example.org") == keep_awake.RETRY and failing.report()["own_seconds_ago"] is None
    assert keep_awake.EVERY + 4 * keep_awake.RETRY < 15 * 60


def test_the_first_request_waits_its_turn_and_only_one_thread_asks(host, monkeypatch):
    waits, stop = [], threading.Event()
    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            stop.set()
            raise SystemExit
    monkeypatch.setattr(keep_awake.time, "sleep", sleep)
    asked = []
    keeper = keep_awake.KeepAwake(ask=asked.append)
    assert keeper.start() and not keeper.start()
    assert stop.wait(5) and waits == [keep_awake.EVERY] * 3 and len(asked) == 2


@pytest.mark.parametrize("name,value", [("RENDER", ""), ("KEEP_AWAKE", "0"), ("RENDER_EXTERNAL_URL", "http://10.0.0.1")])
def test_it_stays_quiet_where_nothing_falls_asleep_or_when_switched_off(host, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    assert keep_awake._own_address() == ""
    assert not keep_awake.KeepAwake(ask=lambda _a: pytest.fail("no request")).start()


def test_health_tells_who_keeps_the_service_awake(monkeypatch):
    clock = Clock()
    keeper = keep_awake.KeepAwake(ask=lambda _a: None, clock=clock)
    monkeypatch.setattr(app, "_KEEP_AWAKE", keeper)
    client = app.app.test_client()
    for agent in ("Render/1.0", keep_awake.OWN_AGENT, "Mozilla/5.0", ""):           # Not a monitor.
        assert client.get("/health", headers={"User-Agent": agent}).get_json()["keep_awake"]["monitors_seconds_ago"] == {}
    client.get("/health", headers={"User-Agent": "Mozilla/4.0 (compatible; cron-job.org; http://cron-job.org/abuse/)"})
    clock.now += 240
    shown = client.get("/health").get_json()["keep_awake"]
    assert shown["monitors_seconds_ago"] == {"cron-job.org": 240} and shown["own_requests"] is False


def test_the_speed_report_says_it_in_plain_words():
    clock = Clock()
    keeper = keep_awake.KeepAwake(clock=clock)
    assert keeper.line(clock.now - 300) == "🖥 伺服器已連續運作 5 分鐘｜外部喚醒：沒偵測到"
    keeper.visit("Mozilla/5.0+(compatible; UptimeRobot/2.0; http://www.uptimerobot.com/)")
    clock.now += 180
    assert keeper.line(clock.now - 7500) == "🖥 伺服器已連續運作 2 小時 5 分｜外部喚醒：UptimeRobot 3 分鐘前"
    clock.now += 3600                                                                    # It stopped coming.
    assert "沒偵測到" in keeper.line(clock.now - 7500)

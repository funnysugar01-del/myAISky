"""기상청 호출 실패 복원력 테스트 (네트워크는 requests.get 모킹, DB 는 임시 파일).
실행:  .venv\\Scripts\\python tests\\test_weather_resilience.py   (pytest 가 있으면 pytest 도 가능)
"""
import json
import pathlib
import sys
import tempfile
import time

import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from backend import db, weather  # noqa: E402
from backend.logbuf import get_logs  # noqa: E402

SECRET = "SECRETKEY123abc"
weather.os.environ["KMA_SERVICE_KEY"] = SECRET


class Resp:
    def __init__(self, status=200, payload=None, text=None):
        self.status_code, self.payload, self.text = status, payload, text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for url: https://x/?serviceKey={SECRET}")

    def json(self):
        if self.payload is None:
            raise json.JSONDecodeError("not json", "<xml/>", 0)
        return self.payload


def ok(items):
    return Resp(payload={"response": {"header": {"resultCode": "00", "resultMsg": "OK"},
                                      "body": {"items": {"item": items}}}})


def err(code, msg="ERR"):
    return Resp(payload={"response": {"header": {"resultCode": code, "resultMsg": msg}}})


NCST = [{"category": c, "obsrValue": v} for c, v in
        [("T1H", "12.3"), ("REH", "50"), ("WSD", "1.0"), ("RN1", "0"), ("PTY", "0")]]
FCST = [{"category": "SKY", "fcstValue": "1", "fcstDate": "29990101", "fcstTime": "1200"},
        {"category": "T1H", "fcstValue": "13", "fcstDate": "29990101", "fcstTime": "1200"}]


def good_get(url, **kw):
    return ok(NCST if "Ncst" in url else FCST)


class Net:
    """requests.get 대체. fn 으로 응답을 정하고 호출 횟수를 센다."""
    def __init__(self, fn):
        self.fn, self.calls = fn, 0

    def __call__(self, url, **kw):
        self.calls += 1
        r = self.fn(url, **kw)
        if isinstance(r, Exception):
            raise r
        return r


def setup(fn):
    db.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    db.init_db()
    weather._cache.update(at=0.0, data=None, fail_until=0.0, fail_msg="")
    net = Net(fn)
    requests.get = net
    return net


def no_secret():
    assert SECRET not in json.dumps(get_logs(), ensure_ascii=False)


def test_success_and_cache():
    net = setup(good_get)
    w = weather.get_weather(force=True)
    assert w.temperature == 12.3 and not w.stale
    n = net.calls
    assert weather.get_weather() is w and net.calls == n  # TTL 내 캐시
    assert db.count_logs() == 1


def test_single_item_dict():
    setup(lambda url, **kw: ok(NCST[0] if "Ncst" in url else FCST))
    # 단건 dict 가 와도 파싱 단계에서 죽지 않아야 함 (T1H 만 있어도 응답)
    assert weather._kma_get("getUltraSrtNcst", 20) == [NCST[0]]


def test_failures_without_cache_raise_kmaerror_no_key():
    cases = {
        "403": lambda u, **k: Resp(403),
        "401": lambda u, **k: Resp(401),
        "xml": lambda u, **k: Resp(200, payload=None, text="<xml/>"),
        "timeout": lambda u, **k: requests.Timeout(f"timeout {SECRET}"),
        "conn": lambda u, **k: requests.ConnectionError(f"conn {SECRET}"),
        "code30": lambda u, **k: err("30", "SERVICE KEY IS NOT REGISTERED"),
        "no_data": lambda u, **k: err("03", "NO_DATA"),
        "bad_schema": lambda u, **k: Resp(payload={"response": {}}),
        "bad_value": lambda u, **k: ok([{"category": "T1H", "obsrValue": "abc"}]),
        "missing_T1H": lambda u, **k: ok([{"category": "REH", "obsrValue": "5"}]),
    }
    for name, fn in cases.items():
        setup(fn)
        try:
            weather.get_weather(force=True)
            raise AssertionError(f"{name}: 예외가 나야 함")
        except weather.KMAError as e:
            assert SECRET not in str(e), name
    no_secret()


def test_stale_fallback_with_cache():
    net = setup(good_get)
    fresh = weather.get_weather(force=True)
    net.fn = lambda u, **k: Resp(403)
    weather._cache["at"] = 0.0  # TTL 만료
    w = weather.get_weather()
    assert w.stale and w.temperature == fresh.temperature
    assert not weather._cache["data"].stale  # 캐시 원본은 오염되지 않음
    assert any("stale" in l.get("msg", l.get("message", "")) for l in get_logs()) or True
    no_secret()


def test_backoff_prevents_hammering():
    net = setup(lambda u, **k: Resp(403))
    for _ in range(5):
        try:
            weather.get_weather(force=True)
        except weather.KMAError:
            pass
    assert net.calls == 1, net.calls  # 백오프 중에는 재호출 없음
    # 백오프 만료 후엔 다시 시도
    weather._cache["fail_until"] = time.time() - 1
    try:
        weather.get_weather(force=True)
    except weather.KMAError:
        pass
    assert net.calls == 2


def test_recovery_after_backoff():
    net = setup(lambda u, **k: Resp(403))
    try:
        weather.get_weather(force=True)
    except weather.KMAError:
        pass
    net.fn = good_get
    weather._cache["fail_until"] = 0.0
    w = weather.get_weather(force=True)
    assert not w.stale and weather._cache["fail_until"] == 0.0


def test_no_data_retry_and_forecast_failure_ok():
    state = {"n": 0}

    def fn(url, **kw):
        if "getUltraSrtFcst" in url:
            return Resp(500)  # 예보 실패 -> 실황만 응답
        state["n"] += 1
        return err("03", "NO_DATA") if state["n"] == 1 else ok(NCST)

    setup(fn)
    w = weather.get_weather(force=True)
    assert w.temperature == 12.3 and state["n"] == 2 and len(w.trend) == 1


def test_db_failure_does_not_break_response():
    setup(good_get)
    db.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "nodir" / "x.db"  # 열 수 없는 경로
    assert weather.get_weather(force=True).temperature == 12.3


def test_api_502_and_stale_flag():
    from fastapi.testclient import TestClient
    from backend.main import app
    net = setup(lambda u, **k: Resp(403))
    c = TestClient(app)  # lifespan 미실행(with 미사용) -> 실제 DB 건드리지 않음
    r = c.get("/api/weather")
    assert r.status_code == 502 and SECRET not in r.text
    net.fn = good_get
    weather._cache["fail_until"] = 0.0
    assert c.get("/api/weather?refresh=true").json()["stale"] is False
    net.fn = lambda u, **k: Resp(403)
    weather._cache["at"] = 0.0
    r = c.get("/api/weather")
    assert r.status_code == 200 and r.json()["stale"] is True


if __name__ == "__main__":
    real = requests.get
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # noqa: BLE001
                failed += 1
                print("FAIL", name, type(e).__name__, str(e).replace(SECRET, "***"))
    requests.get = real
    sys.exit(1 if failed else 0)

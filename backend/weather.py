"""날씨 조회: 기상청(KMA) 초단기실황(getUltraSrtNcst) 기반, 캐시, SQLite 적재."""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import unquote

import requests
from pydantic import BaseModel

from backend import config  # noqa: F401  (.env 로딩)
from backend import db
from backend.logbuf import KST, log

KMA_BASE_URL = os.getenv("KMA_BASE_URL", "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0")
# 기상청 격자 좌표 (서울 지역 nx=55, ny=127)
LOCATION = {"name": "Seoul", "nx": 55, "ny": 127}
SOURCE_NAME = "Korea Meteorological Administration (KMA)"
HTTP_TIMEOUT = 8
CACHE_TTL = 600  # 초


class Weather(BaseModel):
    location: str
    temperature: float
    feels_like: Optional[float] = None
    humidity: Optional[int] = None
    wind_speed: Optional[float] = None
    precipitation: Optional[float] = None
    condition: str
    source: str
    observed_at: Optional[str] = None  # 기상청 관측 기준 시각
    updated_at: str
    trend: list[dict] = []  # [{"time": "14:00", "temp": 12.3}, ...]
    stale: bool = False  # True 면 기상청 호출 실패로 이전 캐시를 대신 반환한 것


# ------------------------------------------------------------------ 기상청 (KMA)
SKY = {1: "맑음", 3: "구름많음", 4: "흐림"}
PTY = {1: "비", 2: "비/눈", 3: "눈", 5: "빗방울", 6: "빗방울/눈날림", 7: "눈날림"}


class KMAError(RuntimeError):
    """기상청 호출 오류. 메시지에는 인증키(URL)가 절대 포함되지 않는다."""

    def __init__(self, message: str, code: str = ""):
        super().__init__(message)
        self.code = code


def _service_key() -> str:
    """환경변수 KMA_SERVICE_KEY. 인코딩된 키(%2B, %3D)는 requests 가 다시 인코딩하므로 먼저 디코딩."""
    key = os.getenv("KMA_SERVICE_KEY", "").strip()
    if not key:
        raise KMAError("KMA_SERVICE_KEY 환경변수(.env)가 설정되지 않음")
    return unquote(key) if "%" in key else key


def _kma_get(operation: str, rows: int, **params) -> list[dict]:
    try:
        r = requests.get(
            f"{KMA_BASE_URL}/{operation}",
            params={"serviceKey": _service_key(), "pageNo": 1, "numOfRows": rows, "dataType": "JSON",
                    "nx": LOCATION["nx"], "ny": LOCATION["ny"], **params},
            timeout=HTTP_TIMEOUT)
        r.raise_for_status()
    except requests.RequestException as e:  # e 의 문자열에는 URL(인증키)이 들어있어 쓰지 않는다
        raise KMAError(f"{operation} 네트워크 오류 ({type(e).__name__})") from None
    try:
        body = r.json()["response"]
    except (ValueError, KeyError):
        # 인증키 오류 등은 JSON 이 아닌 XML 로 내려오는 경우가 있다
        raise KMAError(f"{operation} 응답이 JSON 이 아님 (인증키 미등록/만료 가능)") from None
    header = body["header"]
    if header.get("resultCode") != "00":
        raise KMAError(f"{operation}: {header.get('resultMsg')}", header.get("resultCode", ""))
    items = body.get("body", {}).get("items", {})
    item = items.get("item", []) if isinstance(items, dict) else []
    return [item] if isinstance(item, dict) else item  # 단건은 dict 로 내려올 수 있음


def _feels_like(t: float, wind_ms: float) -> float:
    """기상청 체감온도식 (기온 10℃ 이하, 풍속 1.3m/s 이상일 때 적용)."""
    v = wind_ms * 3.6
    if t <= 10 and v >= 4.8:
        return round(13.12 + 0.6215 * t - 11.37 * v ** 0.16 + 0.3965 * v ** 0.16 * t, 1)
    return t


def get_ultra_srt_ncst(now: datetime) -> tuple[dict, datetime]:
    """초단기실황: 정시 관측값(T1H 기온, REH 습도, WSD 풍속, RN1 강수, PTY 강수형태). 매시 40분 이후 제공."""
    base = (now - timedelta(minutes=40)).replace(minute=0, second=0, microsecond=0)
    for attempt in range(2):  # 자료가 아직 없으면(NO_DATA) 한 시간 전 자료 사용
        try:
            items = _kma_get("getUltraSrtNcst", 20, base_date=base.strftime("%Y%m%d"),
                             base_time=base.strftime("%H00"))
            if items:
                return {i["category"]: float(i["obsrValue"]) for i in items}, base
        except KMAError as e:
            if e.code != "03" or attempt:
                raise
        base -= timedelta(hours=1)
    raise KMAError("getUltraSrtNcst: 관측 데이터 없음")


def get_ultra_srt_fcst(now: datetime) -> list[dict]:
    """초단기예보: 향후 6시간 (SKY 하늘상태, T1H 기온). 매시 30분 발표, 45분 이후 제공."""
    t = now - timedelta(minutes=45)
    base = t.replace(minute=30, second=0, microsecond=0) if t.minute >= 30 \
        else (t - timedelta(hours=1)).replace(minute=30, second=0, microsecond=0)
    return _kma_get("getUltraSrtFcst", 100, base_date=base.strftime("%Y%m%d"), base_time=base.strftime("%H%M"))


def fetch_kma_weather() -> dict:
    """오늘 날짜 + 격자(nx=55, ny=127) 기준 실시간 기온/날씨 상태.
    기온·습도·풍속·강수는 초단기실황, 하늘상태·기온 추이는 초단기예보에서 가져온다."""
    now = datetime.now(KST)
    obs, obs_time = get_ultra_srt_ncst(now)

    condition = PTY.get(int(obs.get("PTY", 0)))  # 비/눈이 오면 그 상태가 우선
    trend = [{"time": obs_time.strftime("%H:%M"), "temp": obs["T1H"]}]
    try:
        fc = sorted(get_ultra_srt_fcst(now), key=lambda i: (i["fcstDate"], i["fcstTime"]))
        if condition is None:
            sky = next((i for i in fc if i["category"] == "SKY"), None)
            condition = SKY.get(int(float(sky["fcstValue"]))) if sky else None
        obs_key = obs_time.strftime("%Y%m%d%H00")
        trend += [{"time": f"{i['fcstTime'][:2]}:{i['fcstTime'][2:]}", "temp": float(i["fcstValue"])}
                  for i in fc if i["category"] == "T1H" and i["fcstDate"] + i["fcstTime"] > obs_key]
    except KMAError as e:  # 예보 실패는 치명적이지 않음 (실황만으로 응답)
        log("WeatherAgent", f"초단기예보 조회 실패: {e}", "warn")

    wind = obs.get("WSD", 0.0)
    return {
        "temperature": obs["T1H"],
        "feels_like": _feels_like(obs["T1H"], wind),
        "humidity": int(obs["REH"]) if "REH" in obs else None,
        "wind_speed": wind,
        "precipitation": obs.get("RN1", 0.0),
        "condition": condition or "정보 없음",
        "observed_at": obs_time.isoformat(timespec="minutes"),
        "trend": trend,
    }


# ------------------------------------------------------------------ 통합 조회 + 적재
FAIL_BACKOFF = 60  # 초: 기상청 호출 실패 후 이 시간 동안은 재호출하지 않음
_cache: dict = {"at": 0.0, "data": None, "fail_until": 0.0, "fail_msg": ""}
_lock = threading.Lock()


def get_weather(force: bool = False) -> Weather:
    """캐시된 값을 쓰거나 기상청에서 새로 조회. 새로 조회한 경우에만 SQLite 에 적재한다.
    기상청 호출이 실패하면 직전 캐시를 돌려주고, 캐시도 없으면 KMAError 를 올린다."""
    with _lock:
        if not force and _cache["data"] and time.time() - _cache["at"] < CACHE_TTL:
            return _cache["data"]
        if time.time() < _cache["fail_until"]:  # 실패 백오프 중: 기상청을 다시 두드리지 않음
            if _cache["data"]:
                return _cache["data"].model_copy(update={"stale": True})
            raise KMAError(_cache["fail_msg"])
        try:
            data = fetch_kma_weather()
        except Exception as e:
            reason = str(e) if isinstance(e, KMAError) else type(e).__name__  # 인증키 노출 방지
            log("WeatherAgent", f"{SOURCE_NAME} 호출 실패: {reason}", "error")
            _cache.update(fail_until=time.time() + FAIL_BACKOFF,
                          fail_msg=reason if isinstance(e, KMAError) else f"기상청 조회 실패 ({reason})")
            if _cache["data"]:
                log("WeatherAgent", "이전 캐시로 대체 응답 (stale)", "warn")
                return _cache["data"].model_copy(update={"stale": True})
            raise KMAError(_cache["fail_msg"]) from None
        _cache["fail_until"] = 0.0
        w = Weather(location=LOCATION["name"], source=SOURCE_NAME,
                    updated_at=datetime.now(KST).isoformat(timespec="seconds"), **data)
        _cache.update(at=time.time(), data=w)
        log("WeatherAgent", f"{w.location} {w.temperature}°C · {w.condition} · 출처: {SOURCE_NAME}", "ok")
        try:  # DB 오류가 날씨 응답 자체를 막지 않도록 분리
            row_id = db.insert_log(w.temperature, w.condition, w.updated_at)
            log("DBAgent", f"weather_logs 적재 완료 (id={row_id})", "ok")
        except Exception as e:
            log("DBAgent", f"DB 적재 실패: {type(e).__name__}", "error")
        return w

"""날씨 조회: 기상청(KMA) 초안 + Open-Meteo 대체, 캐시, SQLite 적재."""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta
from typing import Optional

import requests
from pydantic import BaseModel

from backend import db
from backend.logbuf import KST, log

# 기본 위치: 서울 (위경도 / 기상청 격자 nx, ny)
LOCATION = {"name": "Seoul", "lat": 37.5665, "lon": 126.9780, "nx": 60, "ny": 127}
KMA_SERVICE_KEY = os.getenv("KMA_SERVICE_KEY", "")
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
    updated_at: str
    trend: list[dict] = []  # [{"time": "14:00", "temp": 12.3}, ...]


WMO = {0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "안개",
       51: "이슬비", 53: "이슬비", 55: "이슬비", 61: "비", 63: "비", 65: "강한 비",
       71: "눈", 73: "눈", 75: "강한 눈", 80: "소나기", 81: "소나기", 82: "강한 소나기",
       95: "뇌우", 96: "뇌우", 99: "뇌우"}
PTY = {0: "맑음/흐림", 1: "비", 2: "비/눈", 3: "눈", 5: "빗방울", 6: "빗방울/눈날림", 7: "눈날림"}


def fetch_kma_weather() -> dict:
    """기상청 초단기실황(getUltraSrtNcst) 호출 초안. KMA_SERVICE_KEY 필요."""
    if not KMA_SERVICE_KEY:
        raise RuntimeError("KMA_SERVICE_KEY 미설정")
    now = datetime.now(KST) - timedelta(minutes=40)  # 실황은 매시 40분 이후 제공
    r = requests.get(
        "http://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst",
        params={"serviceKey": KMA_SERVICE_KEY, "pageNo": 1, "numOfRows": 20, "dataType": "JSON",
                "base_date": now.strftime("%Y%m%d"), "base_time": now.strftime("%H00"),
                "nx": LOCATION["nx"], "ny": LOCATION["ny"]},
        timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    items = r.json()["response"]["body"]["items"]["item"]
    v = {i["category"]: i["obsrValue"] for i in items}
    return {
        "temperature": float(v["T1H"]),
        "humidity": int(float(v["REH"])),
        "wind_speed": float(v["WSD"]),
        "precipitation": float(v.get("RN1", 0)),
        "condition": PTY.get(int(float(v.get("PTY", 0))), "알 수 없음"),
    }


def fetch_open_meteo() -> dict:
    """키가 필요 없는 공개 날씨 API (현재 + 24시간 기온 트렌드)."""
    r = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={"latitude": LOCATION["lat"], "longitude": LOCATION["lon"],
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,"
                           "precipitation,weather_code,wind_speed_10m",
                "hourly": "temperature_2m", "forecast_days": 2, "timezone": "Asia/Seoul",
                "wind_speed_unit": "ms"},
        timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    j = r.json()
    c = j["current"]
    now_key = c["time"][:13]
    times, temps = j["hourly"]["time"], j["hourly"]["temperature_2m"]
    start = next((i for i, t in enumerate(times) if t[:13] >= now_key), 0)
    trend = [{"time": t[11:16], "temp": v} for t, v in zip(times[start:start + 24], temps[start:start + 24])]
    return {
        "temperature": c["temperature_2m"],
        "feels_like": c["apparent_temperature"],
        "humidity": c["relative_humidity_2m"],
        "wind_speed": c["wind_speed_10m"],
        "precipitation": c["precipitation"],
        "condition": WMO.get(c["weather_code"], "알 수 없음"),
        "trend": trend,
    }


_cache: dict = {"at": 0.0, "data": None}
_lock = threading.Lock()


def get_weather(force: bool = False) -> Weather:
    """캐시된 값을 쓰거나 새로 조회. 새로 조회한 경우에만 SQLite 에 적재한다."""
    with _lock:
        if not force and _cache["data"] and time.time() - _cache["at"] < CACHE_TTL:
            return _cache["data"]
        source, data = "Open-Meteo", None
        try:
            data = fetch_kma_weather()
            source = "KMA"
            try:  # 기상청 실황에는 시계열이 없으므로 트렌드는 Open-Meteo 로 보충
                data["trend"] = fetch_open_meteo()["trend"]
            except Exception:
                pass
        except Exception as e:
            if KMA_SERVICE_KEY:
                log("WeatherAgent", f"KMA 호출 실패, Open-Meteo 로 대체 ({type(e).__name__})", "warn")
            try:
                data = fetch_open_meteo()
            except Exception as e2:
                log("WeatherAgent", f"날씨 조회 실패: {type(e2).__name__}", "error")
                if _cache["data"]:
                    return _cache["data"]  # 오래된 캐시라도 반환
                raise
        w = Weather(location=LOCATION["name"], source=source,
                    updated_at=datetime.now(KST).isoformat(timespec="seconds"), **data)
        _cache.update(at=time.time(), data=w)
        log("WeatherAgent", f"{w.location} {w.temperature}°C · {w.condition} ({source})", "ok")
        try:  # DB 오류가 날씨 응답 자체를 막지 않도록 분리
            row_id = db.insert_log(w.temperature, w.condition, w.updated_at)
            log("DBAgent", f"weather_logs 적재 완료 (id={row_id})", "ok")
        except Exception as e:
            log("DBAgent", f"DB 적재 실패: {type(e).__name__}", "error")
        return w

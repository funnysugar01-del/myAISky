"""myAISky - AI Weather & Agent Monitoring Dashboard (FastAPI)

프로젝트 루트에서 실행:
    run.bat
    또는  uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000

데이터 출처: 기상청(KMA) 초단기실황. 프로젝트 루트 .env 의 KMA_SERVICE_KEY 가 필요합니다.
"""
from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

# `python backend/main.py` 로 직접 실행해도 `backend` 패키지를 찾을 수 있게 루트를 경로에 추가
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend import db
from backend.logbuf import get_logs, log
from backend.weather import KMAError, Weather, get_weather as _get_weather

FRONTEND_DIR = ROOT_DIR / "frontend"


def get_weather(force: bool = False) -> Weather:
    """기상청 조회 실패(캐시도 없음)는 500 이 아니라 502 로 알린다."""
    try:
        return _get_weather(force)
    except KMAError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    log("System", "myAISky 서버 시작", "ok")
    log("System", f"SQLite 준비 완료 ({db.DB_PATH.name})", "ok")
    log("System", "Sandbox 모드: 24/7 Active", "info")
    print("\n=== myAISky 실행 안내 ===")
    print("  로컬 :  uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000   (또는 run.bat)")
    print("  샌드박스/외부 :  uvicorn backend.main:app --host 0.0.0.0 --port 8000")
    print("  접속 :  http://127.0.0.1:8000  |  API 문서 : /docs  |  날씨 : /api/weather  |  이력 : /api/weather/history\n")
    yield


app = FastAPI(title="myAISky", description="AI Weather & Agent Monitoring Dashboard", lifespan=lifespan)
# frontend/ 전체를 /static 으로 서빙 → /static/css/style.css, /static/images/sky.jpg ...
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/weather", response_model=Weather)
def api_weather(refresh: bool = False):
    """현재 기상 데이터를 JSON 으로 반환 (새로 조회될 때 SQLite 에 적재). ?refresh=true 로 캐시 무시."""
    return get_weather(force=refresh)


@app.get("/api/weather/history")
def api_weather_history(
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """SQLite 에 적재된 기상 이력 (최신순). 컬럼: id, temperature, condition, timestamp."""
    return {"total": db.count_logs(), "limit": limit, "offset": offset,
            "items": db.fetch_logs(limit, offset)}


@app.post("/api/weather/log")
def api_weather_log():
    """지금 날씨를 새로 조회해서 DB 에 즉시 적재."""
    w = get_weather(force=True)
    return {"status": "ok", "temperature": w.temperature, "condition": w.condition,
            "timestamp": w.updated_at, "total": db.count_logs()}


@app.get("/api/logs")
def api_logs():
    return get_logs()


@app.post("/api/sync")
def api_sync():
    """수동 제어: 데이터 동기화 (조회 + DB 적재)."""
    log("SyncAgent", "수동 데이터 동기화 시작", "info")
    w = get_weather(force=True)
    log("SyncAgent", "동기화 완료", "ok")
    return {"status": "ok", "synced_at": w.updated_at}


@app.post("/api/report")
def api_report():
    """수동 제어: 간단한 텍스트 리포트 생성."""
    w = get_weather()
    trend = [p["temp"] for p in w.trend] or [w.temperature]
    text = (f"[myAISky 리포트] {w.location} 현재 {w.temperature}°C, {w.condition}. "
            f"습도 {w.humidity}%, 풍속 {w.wind_speed}m/s. "
            f"향후 24시간 최고 {max(trend)}°C / 최저 {min(trend)}°C. "
            f"누적 적재 {db.count_logs()}건.")
    log("ReportAgent", "리포트 생성 완료", "ok")
    return {"status": "ok", "report": text}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8000, reload=True)

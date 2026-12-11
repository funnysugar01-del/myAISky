"""myAISky - AI Weather & Agent Monitoring Dashboard (1교시 백엔드)

실행:
    pip install -r requirements.txt
    uvicorn app:app --reload --host 127.0.0.1 --port 8000      # 로컬
    uvicorn app:app --host 0.0.0.0 --port 8000                 # 샌드박스/외부 접속

기상청 단기예보 API(공공데이터포털)를 쓰려면 환경변수 KMA_SERVICE_KEY 를 설정하세요.
키가 없거나 호출이 실패하면 키가 필요 없는 Open-Meteo 로 자동 대체됩니다.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import requests
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))

# 기본 위치: 서울 (위경도 / 기상청 격자 nx, ny)
LOCATION = {"name": "Seoul", "lat": 37.5665, "lon": 126.9780, "nx": 60, "ny": 127}
KMA_SERVICE_KEY = os.getenv("KMA_SERVICE_KEY", "")
HTTP_TIMEOUT = 8
CACHE_TTL = 600  # 초

app = FastAPI(title="myAISky", description="AI Weather & Agent Monitoring Dashboard")
# /images/sky.jpg 로 배경 이미지를 서빙 (경로 깨짐 방지)
app.mount("/images", StaticFiles(directory=BASE_DIR / "images"), name="images")


# ---------------------------------------------------------------- models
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


# ---------------------------------------------------------------- logs
_logs: deque[dict] = deque(maxlen=100)


def log(agent: str, message: str, level: str = "info") -> None:
    _logs.append({"time": datetime.now(KST).strftime("%H:%M:%S"),
                  "agent": agent, "level": level, "message": message})


# ---------------------------------------------------------------- weather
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
        return w


# ---------------------------------------------------------------- API
@app.get("/api/weather", response_model=Weather)
def api_weather(refresh: bool = False):
    """현재 기상 데이터를 JSON 으로 반환. ?refresh=true 로 캐시 무시."""
    return get_weather(force=refresh)


@app.get("/api/logs")
def api_logs():
    return list(_logs)


@app.post("/api/sync")
def api_sync():
    """수동 제어: 데이터 동기화."""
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
            f"향후 24시간 최고 {max(trend)}°C / 최저 {min(trend)}°C.")
    log("ReportAgent", "리포트 생성 완료", "ok")
    return {"status": "ok", "report": text}


# ---------------------------------------------------------------- UI
INDEX_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>myAISky</title>
<style>
  :root { --cream:#F8F5EE; --ink:#2b2a28; --muted:#7a766d; --charcoal:#26282b; --accent:#e08a3c;
          --ok:#6fcf97; --warn:#f2c94c; --err:#eb5757; }
  * { box-sizing:border-box; margin:0; }
  body { min-height:100vh; padding:32px 20px; color:var(--ink);
         font-family:'Segoe UI','Pretendard','Apple SD Gothic Neo','Malgun Gothic',sans-serif;
         background:#9bbbd8 url('/images/sky.jpg') center/cover no-repeat fixed;
         background-size:cover; background-position:center; background-attachment:fixed; }
  .container { max-width:1180px; margin:0 auto; background:rgba(248,245,238,.94); border-radius:28px;
               padding:28px 32px 32px; box-shadow:0 20px 60px rgba(30,50,80,.28); }
  header { display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap; margin-bottom:24px; }
  h1 { font-size:2rem; letter-spacing:-.5px; }
  .sub { color:var(--muted); font-size:.95rem; margin-top:2px; }
  .badge { display:inline-flex; align-items:center; gap:8px; padding:8px 16px; border-radius:999px;
           background:#fff; font-size:.85rem; font-weight:600; box-shadow:0 2px 10px rgba(0,0,0,.08); }
  .dot { width:9px; height:9px; border-radius:50%; background:var(--ok); animation:pulse 2s infinite; }
  @keyframes pulse { 0%{box-shadow:0 0 0 0 rgba(111,207,151,.6)} 70%{box-shadow:0 0 0 8px rgba(111,207,151,0)} 100%{box-shadow:0 0 0 0 rgba(111,207,151,0)} }
  .stats { display:grid; grid-template-columns:repeat(4,1fr); gap:16px; margin-bottom:20px; }
  .card { background:#fff; border-radius:20px; padding:20px; box-shadow:0 4px 18px rgba(0,0,0,.06); }
  .stat .label { font-size:.8rem; color:var(--muted); }
  .stat .value { font-size:1.8rem; font-weight:700; margin-top:6px; }
  .main { display:grid; grid-template-columns:1.4fr 1fr; gap:20px; }
  .card h2 { font-size:1.05rem; margin-bottom:14px; }
  .now { display:flex; align-items:baseline; gap:14px; margin-bottom:10px; }
  .now .temp { font-size:3.4rem; font-weight:700; }
  .now .cond { font-size:1.1rem; color:var(--muted); }
  #chart { width:100%; height:200px; display:block; }
  .meta { font-size:.75rem; color:var(--muted); margin-top:8px; }
  .log { background:var(--charcoal); color:#d8dadd; border-radius:20px; padding:20px; display:flex; flex-direction:column;
         box-shadow:0 4px 18px rgba(0,0,0,.18); min-height:360px; }
  .log h2 { color:#fff; display:flex; justify-content:space-between; align-items:center; }
  .log h2 small { color:var(--ok); font-weight:500; font-size:.75rem; }
  #logbox { flex:1; overflow-y:auto; max-height:340px; font-family:Consolas,'D2Coding',monospace; font-size:.82rem; line-height:1.7; }
  #logbox .t { color:#8b9096; } #logbox .a { color:#8ab4f8; }
  .ok{color:var(--ok)} .warn{color:var(--warn)} .error{color:var(--err)}
  .control { margin-top:20px; display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap; }
  .control h2 { margin:0; }
  .btns { display:flex; gap:10px; }
  button { border:0; cursor:pointer; padding:11px 20px; border-radius:12px; font-size:.9rem; font-weight:600;
           background:var(--ink); color:#fff; transition:transform .1s, opacity .2s; }
  button.alt { background:var(--accent); }
  button:hover { opacity:.88; } button:active { transform:scale(.97); } button:disabled { opacity:.5; cursor:wait; }
  #report { margin-top:14px; padding:14px 16px; border-radius:14px; background:#fff; font-size:.9rem; display:none; }
  @media (max-width:860px) { .main{grid-template-columns:1fr} .stats{grid-template-columns:repeat(2,1fr)} body{padding:16px 10px} .container{padding:20px} }
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>myAISky</h1>
      <div class="sub">AI Weather &amp; Agent Monitoring Dashboard</div>
    </div>
    <div class="badge"><span class="dot"></span>24/7 Sandbox Active</div>
  </header>

  <section class="stats">
    <div class="card stat"><div class="label">현재 기온</div><div class="value" id="s-temp">–</div></div>
    <div class="card stat"><div class="label">체감 온도</div><div class="value" id="s-feel">–</div></div>
    <div class="card stat"><div class="label">습도</div><div class="value" id="s-hum">–</div></div>
    <div class="card stat"><div class="label">풍속</div><div class="value" id="s-wind">–</div></div>
  </section>

  <section class="main">
    <div class="card">
      <h2>실시간 기상 데이터 분석 · 온도 트렌드</h2>
      <div class="now"><span class="temp" id="n-temp">–</span><span class="cond" id="n-cond">불러오는 중…</span></div>
      <svg id="chart" viewBox="0 0 600 200" preserveAspectRatio="none"></svg>
      <div class="meta" id="meta"></div>
    </div>
    <div class="log">
      <h2>AI 에이전트 실시간 로그 <small>● LIVE</small></h2>
      <div id="logbox"></div>
    </div>
  </section>

  <section class="card control">
    <h2>Manual Control Panel</h2>
    <div class="btns">
      <button id="b-sync">데이터 동기화</button>
      <button id="b-report" class="alt">리포트 생성</button>
    </div>
  </section>
  <div id="report"></div>
</div>

<script>
const $ = id => document.getElementById(id);
const fmt = (v, u) => v == null ? '–' : v + u;

function drawChart(trend) {
  const svg = $('chart');
  if (!trend || trend.length < 2) { svg.innerHTML = ''; return; }
  const W = 600, H = 200, pad = 24, ts = trend.map(p => p.temp);
  const lo = Math.min(...ts) - 1, hi = Math.max(...ts) + 1;
  const x = i => pad + i * (W - 2 * pad) / (trend.length - 1);
  const y = t => H - pad - (t - lo) * (H - 2 * pad) / (hi - lo);
  const pts = trend.map((p, i) => x(i) + ',' + y(p.temp)).join(' ');
  let s = `<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#e08a3c" stop-opacity=".35"/><stop offset="1" stop-color="#e08a3c" stop-opacity="0"/></linearGradient></defs>
    <polygon points="${x(0)},${H - pad} ${pts} ${x(trend.length - 1)},${H - pad}" fill="url(#g)"/>
    <polyline points="${pts}" fill="none" stroke="#e08a3c" stroke-width="3" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`;
  [0, 6, 12, 18, 23].filter(i => i < trend.length).forEach(i => {
    s += `<text x="${x(i)}" y="${H - 6}" font-size="11" fill="#7a766d" text-anchor="middle">${trend[i].time}</text>`;
  });
  s += `<text x="${pad}" y="14" font-size="11" fill="#7a766d">${hi.toFixed(0)}°</text>
        <text x="${pad}" y="${H - pad - 4}" font-size="11" fill="#7a766d">${lo.toFixed(0)}°</text>`;
  svg.innerHTML = s;
}

async function loadWeather(refresh) {
  try {
    const w = await (await fetch('/api/weather' + (refresh ? '?refresh=true' : ''))).json();
    $('s-temp').textContent = fmt(w.temperature, '°C');
    $('s-feel').textContent = fmt(w.feels_like, '°C');
    $('s-hum').textContent = fmt(w.humidity, '%');
    $('s-wind').textContent = fmt(w.wind_speed, ' m/s');
    $('n-temp').textContent = fmt(w.temperature, '°C');
    $('n-cond').textContent = w.location + ' · ' + w.condition;
    $('meta').textContent = '출처: ' + w.source + ' · 갱신 ' + w.updated_at.replace('T', ' ').slice(0, 19);
    drawChart(w.trend);
  } catch (e) { $('n-cond').textContent = '기상 데이터를 불러오지 못했습니다'; }
}

async function loadLogs() {
  try {
    const logs = await (await fetch('/api/logs')).json();
    const box = $('logbox'), atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 20;
    box.innerHTML = logs.map(l => `<div><span class="t">${l.time}</span> <span class="a">[${l.agent}]</span> <span class="${l.level}">${l.message}</span></div>`).join('');
    if (atBottom) box.scrollTop = box.scrollHeight;
  } catch (e) {}
}

async function act(btn, url, after) {
  btn.disabled = true;
  try { const r = await (await fetch(url, { method: 'POST' })).json(); await after(r); }
  finally { btn.disabled = false; loadLogs(); }
}
$('b-sync').onclick = e => act(e.target, '/api/sync', () => loadWeather(false));
$('b-report').onclick = e => act(e.target, '/api/report', r => {
  const el = $('report'); el.style.display = 'block'; el.textContent = r.report;
});

loadWeather(); loadLogs();
setInterval(loadLogs, 3000);
setInterval(() => loadWeather(false), 60000);
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index():
    return INDEX_HTML


@app.on_event("startup")
def on_startup():
    log("System", "myAISky 서버 시작", "ok")
    log("System", "Sandbox 모드: 24/7 Active", "info")
    print("\n=== myAISky 실행 안내 ===")
    print("  로컬 :  uvicorn app:app --reload --host 127.0.0.1 --port 8000")
    print("  샌드박스/외부 :  uvicorn app:app --host 0.0.0.0 --port 8000")
    print("  접속 :  http://127.0.0.1:8000   |  API 문서 : /docs   |  날씨 JSON : /api/weather\n")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)

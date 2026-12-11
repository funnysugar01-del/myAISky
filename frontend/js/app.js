const $ = id => document.getElementById(id);
const fmt = (v, u) => v == null ? '–' : v + u;
// 로그 메시지는 서버가 만든 문자열이지만 innerHTML 에 넣기 전에 이스케이프한다
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

// 날씨 상태 문자열 → 이모지 (기상청 SKY/PTY 값)
function iconFor(cond) {
  const c = cond || '';
  if (c.includes('뇌우')) return '⛈️';
  if (c.includes('비/눈') || c.includes('눈날림')) return '🌨️';
  if (c.includes('눈')) return '❄️';
  if (c.includes('비') || c.includes('소나기') || c.includes('이슬비') || c.includes('빗방울')) return '🌧️';
  if (c.includes('안개')) return '🌫️';
  if (c.includes('흐림')) return '☁️';
  if (c.includes('구름')) return '⛅';
  if (c.includes('맑')) return '☀️';
  return '🌤️';
}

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
  const step = Math.max(1, Math.ceil(trend.length / 6));  // 라벨은 최대 6~7개만
  trend.forEach((p, i) => {
    if (i % step) return;
    s += `<circle cx="${x(i)}" cy="${y(p.temp)}" r="4" fill="#fff" stroke="#e08a3c" stroke-width="2"/>
          <text x="${x(i)}" y="${y(p.temp) - 10}" font-size="11" fill="#2b2a28" text-anchor="middle" font-weight="600">${p.temp}°</text>
          <text x="${x(i)}" y="${H - 6}" font-size="11" fill="#7a766d" text-anchor="middle">${p.time}</text>`;
  });
  s += `<text x="${pad}" y="14" font-size="11" fill="#7a766d">${hi.toFixed(0)}°</text>
        <text x="${pad}" y="${H - pad - 4}" font-size="11" fill="#7a766d">${lo.toFixed(0)}°</text>`;
  svg.innerHTML = s;
}

async function loadWeather(refresh) {
  try {
    const res = await fetch('/api/weather' + (refresh ? '?refresh=true' : ''));
    const w = await res.json();
    if (!res.ok) {  // 기상청 조회 실패 (502)
      $('n-icon').textContent = '⚠️';
      $('n-cond').textContent = '기상청 데이터를 가져오지 못했습니다';
      $('n-src').textContent = '';
      $('meta').textContent = w.detail || '';
      return;
    }
    $('s-temp').textContent = fmt(w.temperature, '°C');
    $('s-feel').textContent = fmt(w.feels_like, '°C');
    $('s-hum').textContent = fmt(w.humidity, '%');
    $('s-wind').textContent = fmt(w.wind_speed, ' m/s');
    $('n-temp').textContent = fmt(w.temperature, '°C');
    $('n-icon').textContent = iconFor(w.condition);
    $('n-cond').textContent = w.location + ' · ' + w.condition;
    const src = $('n-src');
    src.textContent = w.source;  // Korea Meteorological Administration (KMA)
    const obs = (w.observed_at || w.updated_at).replace('T', ' ').slice(0, 16);
    $('meta').textContent = '출처: ' + w.source + ' · 관측 ' + obs + ' · 갱신 ' + w.updated_at.replace('T', ' ').slice(0, 19);
    drawChart(w.trend);
  } catch (e) { $('n-cond').textContent = '기상 데이터를 불러오지 못했습니다'; }
}

async function loadLogs() {
  try {
    const logs = await (await fetch('/api/logs')).json();
    const box = $('logbox'), atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 20;
    box.innerHTML = logs.map(l => `<div><span class="t">${esc(l.time)}</span> <span class="a">[${esc(l.agent)}]</span> <span class="${esc(l.level)}">${esc(l.message)}</span></div>`).join('');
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

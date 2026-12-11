const $ = id => document.getElementById(id);
const fmt = (v, u) => v == null ? '–' : v + u;
// 로그 메시지는 서버가 만든 문자열이지만 innerHTML 에 넣기 전에 이스케이프한다
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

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

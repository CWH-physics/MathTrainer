// KaTeX rendering on load and after every htmx swap; hotkeys; timer; sound switch; rating chart.
function renderMath(el) {
  renderMathInElement(el, {
    delimiters: [
      { left: "$$", right: "$$", display: true },
      { left: "\\[", right: "\\]", display: true },
      { left: "\\(", right: "\\)", display: false },
      { left: "$", right: "$", display: false },
    ],
    throwOnError: false,
  });
}

function drawChart(box) {
  const all = JSON.parse(box.dataset.series), pick = document.getElementById("series");
  const title = (t) => t.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  const topics = [...new Set(all.map((p) => p.topic))];
  if (!all.length) return void (box.innerHTML = '<p class="muted">Your rating starts at 1300. Finish a question and it will be plotted here.</p>');
  if (topics.length > 1) pick.hidden = false;
  pick.replaceChildren(...topics.map((t) => new Option(title(t), t)));
  pick.value = all.at(-1).topic;

  function draw() {
    const pts = all.filter((p) => p.topic === pick.value).slice(-60), W = 640, H = 220, L = 44, R = 14, T = 14, B = 26;
    const values = [...pts.map((p) => p.rating), 1300], lo = Math.floor((Math.min(...values) - 15) / 50) * 50, hi = Math.ceil((Math.max(...values) + 15) / 50) * 50;
    const x = (i) => (pts.length === 1 ? (L + W - R) / 2 : L + (i * (W - L - R)) / (pts.length - 1)), y = (v) => T + ((hi - v) * (H - T - B)) / (hi - lo);
    const step = hi - lo > 200 ? 100 : 50, ticks = [];
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) ticks.push(v);
    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${title(pick.value)} rating, now ${pts.at(-1).rating}">
      ${ticks.map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${v}</text>`).join("")}
      <polyline class="line" points="${pts.map((p, i) => `${x(i)},${y(p.rating)}`).join(" ")}"/>
      <line class="cross" y1="${T}" y2="${H - B}" visibility="hidden"/><circle r="5" cx="${x(pts.length - 1)}" cy="${y(pts.at(-1).rating)}"/>
      ${pts.length > 1 ? `<text x="${L}" y="${H - 6}">${pts[0].t}</text>` : ""}<text x="${W - R}" y="${H - 6}" text-anchor="end">${pts.at(-1).t}</text></svg><div class="tip" hidden></div>`;
    const svg = box.querySelector("svg"), tip = box.querySelector(".tip"), cross = box.querySelector(".cross"), dot = box.querySelector("circle");
    const show = (i) => {
      dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(pts[i].rating));
      cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i));
      tip.textContent = `${pts[i].rating}, ${pts[i].t}`;
      tip.style.left = `${Math.min(85, Math.max(15, (100 * x(i)) / W))}%`; tip.style.top = `${(100 * y(pts[i].rating)) / H}%`;
    };
    svg.onpointermove = (e) => {
      const r = svg.getBoundingClientRect(), at = ((e.clientX - r.left) * W) / r.width;
      show(pts.reduce((best, _, i) => (Math.abs(x(i) - at) < Math.abs(x(best) - at) ? i : best), 0));
      tip.hidden = false; cross.setAttribute("visibility", "visible");
    };
    svg.onpointerleave = () => { show(pts.length - 1); tip.hidden = true; cross.setAttribute("visibility", "hidden"); };
  }
  pick.onchange = draw;
  draw();
}

document.addEventListener("DOMContentLoaded", () => {
  renderMath(document.querySelector("main"));
  const chart = document.getElementById("chart");
  if (chart) drawChart(chart);

  const sound = document.getElementById("sound"), label = () => sound.setAttribute("aria-checked", Sound.on());
  label();
  sound.onclick = () => { localStorage.setItem("sound", Sound.on() ? "off" : "on"); label(); Sound.correct(); };

  const timer = document.getElementById("timer");
  if (timer) {
    const start = new Date(document.querySelector(".attempt").dataset.started);
    const tick = () => {
      const s = Math.max(0, Math.floor((Date.now() - start) / 1000)), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, p = (n) => String(n).padStart(2, "0");
      timer.textContent = h ? `${h}:${p(m)}:${p(s % 60)}` : `${m}:${p(s % 60)}`;
    };
    tick();
    setInterval(tick, 1000);
  }
});

document.addEventListener("click", (e) => { if (e.target.closest(".btn, .scale label")) Sound.click(); });
document.addEventListener("htmx:afterSwap", (e) => {
  const target = e.detail.target;
  renderMath(target);
  if (target.id === "hints" && target.querySelector(".hint")) Sound.hint();
  if (target.id === "captures" && !target.querySelector(".error")) Sound.shutter();
  const card = target.querySelector("[data-celebrate]");
  if (card) celebrate(card);
});
// Server or connection failures would otherwise be silent.
for (const name of ["htmx:sendError", "htmx:responseError"])
  document.addEventListener(name, () => toast("!", "That didn't work", "Check that MathTrainer is still running, then try again."));

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
  if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName) && document.activeElement.type !== "radio") return;
  const btn = document.getElementById({ h: "btn-hint", c: "btn-capture", s: "btn-submit", n: "btn-next" }[e.key.toLowerCase()]);
  if (btn && !document.querySelector(".htmx-request")) {
    e.preventDefault();
    btn.click();
  }
});

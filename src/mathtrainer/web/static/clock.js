// The study clock. The server owns the time; this draws it, ticks between heartbeats and moves to and from breaks.
(() => {
  const box = document.getElementById("study");
  if (!box) return;
  const onBreak = document.body.classList.contains("on-break");
  let study, at, shown;

  const marks = Array.from({ length: 12 }, (_, i) => `<line x1="50" y1="${i % 3 ? 14 : 13}" x2="50" y2="${i % 3 ? 17 : 20}" transform="rotate(${i * 30} 50 50)"/>`).join("");
  box.querySelector(".face").innerHTML = `<svg viewBox="0 0 100 100" aria-hidden="true">
    <circle class="track" cx="50" cy="50" r="44"/><circle class="arc" cx="50" cy="50" r="44" pathLength="100" transform="rotate(-90 50 50)"/>
    <g class="marks">${marks}</g><line class="hand" x1="50" y1="50" x2="50" y2="22"/><line class="second" x1="50" y1="57" x2="50" y2="17"/><circle class="pin" cx="50" cy="50" r="3.5"/></svg>`;
  const $ = (q) => box.querySelector(q);

  const clock = (s) => {
    s = Math.max(0, Math.ceil(s));
    const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, p = (n) => String(n).padStart(2, "0");
    return h ? `${h}:${p(m)}:${p(s % 60)}` : `${m}:${p(s % 60)}`;
  };

  function sync(next) {
    if (next?.state === "break" && !onBreak) return location.replace("/break");
    if (!next) return onBreak ? location.replace("/") : box.remove();
    if (onBreak && next.state !== "break") return location.replace("/break");  // the server forwards to the next question
    if (study && next.state === "review" && study.state !== "review") Sound.correct();
    study = next;
    at = performance.now();
    draw();
  }

  async function beat() {
    try {
      const r = await fetch("/session/state", { cache: "no-store" });
      if (r.ok) sync(await r.json());
    } catch { /* app not running: keep the last known time */ }
  }

  function draw() {
    const passed = (performance.now() - at) / 1000, left = study.left - passed, part = Math.min(1, Math.max(0, 1 - left / study.length));
    $(".arc").style.strokeDasharray = `${part * 100} 100`;
    $(".hand").style.transform = `rotate(${part * 360}deg)`;
    // Count whole seconds upwards so the hand always ticks forwards, even past twelve.
    $(".second").style.transform = `rotate(${Math.floor(study.length - left) * 6}deg)`;
    $("[data-time]").textContent = clock(left);
    box.classList.toggle("due", study.state === "review" || (study.state === "work" && left <= 0));
    if (!onBreak) {
      const total = study.total + (study.state === "work" ? passed : 0), h = Math.floor(total / 3600), m = Math.floor(total / 60) % 60;
      $("[data-label]").textContent = study.state === "review" ? "until your break" : left > 0 ? `until a ${study.break_min} min break` : "break after this question";
      $("[data-total]").textContent = `${study.name}, studied ${h ? `${h}h ${m}m` : `${m} min`}`;
      $("form").hidden = study.state !== "work";
      const next = document.getElementById("btn-next");
      if (next && study.state === "review" && !next.dataset.held) {
        next.dataset.held = "1";
        next.textContent = "Start my break now";
      }
    }
    // At zero ask the server, once, what happens next.
    if (left <= 0 && study.state !== "work" && shown !== study.state) { shown = study.state; setTimeout(beat, 250); }
  }

  sync(JSON.parse(box.dataset.study));
  setInterval(() => study && box.isConnected && draw(), 1000);
  setInterval(beat, 30000);
  document.addEventListener("visibilitychange", () => document.hidden || beat());
  document.addEventListener("htmx:afterSwap", (e) => e.detail.target.id === "flow" && beat());
  if (onBreak) Sound.up();
})();

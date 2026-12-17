// Sounds (synthesised, so there are no audio files) and celebrations for the result card.
const Sound = (() => {
  let ctx;
  const on = () => localStorage.getItem("sound") !== "off";
  function note(freq, at = 0, length = 0.15, { type = "triangle", gain = 0.14, slide = 0 } = {}) {
    if (!on()) return;
    ctx ??= new (window.AudioContext || window.webkitAudioContext)();
    if (ctx.state === "suspended") ctx.resume();
    const t = ctx.currentTime + at, osc = ctx.createOscillator(), amp = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t);
    if (slide) osc.frequency.exponentialRampToValueAtTime(freq * slide, t + length);
    amp.gain.setValueAtTime(0.0001, t);
    amp.gain.exponentialRampToValueAtTime(gain, t + 0.012);
    amp.gain.exponentialRampToValueAtTime(0.0001, t + length);
    osc.connect(amp).connect(ctx.destination);
    osc.start(t);
    osc.stop(t + length + 0.03);
  }
  const run = (freqs, gap, length, opts) => freqs.forEach((f, i) => note(f, i * gap, length, opts));
  return {
    on,
    click: () => note(420, 0, 0.05, { type: "square", gain: 0.03 }),
    hint: () => run([660, 880], 0.09, 0.22, { type: "sine" }),
    shutter: () => run([1500, 900], 0.05, 0.04, { type: "square", gain: 0.04 }),
    tick: (p) => note(380 + 520 * p, 0, 0.05, { gain: 0.06 }),
    up: () => run([523, 659, 784, 1047], 0.085, 0.28),
    correct: () => run([659, 988], 0.1, 0.3),
    down: () => note(230, 0, 0.35, { type: "sine", slide: 0.6 }),
    same: () => note(440, 0, 0.15, { type: "sine" }),
    fanfare: () => { run([392, 523, 659, 784], 0.11, 0.2); [1047, 1319, 1568].forEach((f) => note(f, 0.46, 0.7, { gain: 0.08 })); },
  };
})();

const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

function confetti(amount, origin) {
  if (calm) return;
  const canvas = Object.assign(document.createElement("canvas"), { id: "fx", width: innerWidth, height: innerHeight });
  document.body.append(canvas);
  const g = canvas.getContext("2d"), colours = ["#f5b83d", "#63bdea", "#f58a6c", "#7fd79a", "#f4f0e8"];
  const bits = Array.from({ length: amount }, () => {
    const angle = -Math.PI / 2 + (Math.random() - 0.5) * 2.2, speed = 6 + Math.random() * 11;
    return { x: origin.x, y: origin.y, vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed, r: Math.random() * 6, vr: (Math.random() - 0.5) * 0.25,
      size: 15 + Math.random() * 17, glyph: "∫Σπ∇∂√∞∈×ℏφλ"[Math.floor(Math.random() * 12)], colour: colours[Math.floor(Math.random() * colours.length)] };
  });
  const start = performance.now();
  (function frame(now) {
    const age = (now - start) / 2200;
    if (age >= 1) return canvas.remove();
    g.clearRect(0, 0, canvas.width, canvas.height);
    g.globalAlpha = Math.min(1, 2.5 * (1 - age));
    for (const b of bits) {
      b.vy += 0.32; b.vx *= 0.985; b.x += b.vx; b.y += b.vy; b.r += b.vr;
      g.save(); g.translate(b.x, b.y); g.rotate(b.r);
      g.font = `700 ${b.size}px "Cambria Math", Georgia, serif`; g.fillStyle = b.colour; g.fillText(b.glyph, 0, 0);
      g.restore();
    }
    requestAnimationFrame(frame);
  })(start);
}

async function toast(symbol, title, text) {
  let stack = document.querySelector(".toasts");
  if (!stack) document.body.append((stack = Object.assign(document.createElement("div"), { className: "toasts", role: "status" })));
  const el = document.createElement("div"), chip = document.createElement("span"), body = document.createElement("div"), head = document.createElement("b");
  el.className = "toast"; chip.textContent = symbol; head.textContent = title; body.append(head, text); el.append(chip, body);
  stack.append(el);
  setTimeout(() => el.remove(), 4500);
}

async function countElo(card) {
  const el = card.querySelector("#elo");
  if (!el) return;
  const from = +el.dataset.from, to = +el.dataset.to, steps = Math.min(24, Math.abs(to - from));
  if (calm || !steps) return;
  card.classList.add("counting");
  for (let i = 0; i <= steps; i++) {
    el.textContent = Math.round(from + ((to - from) * i) / steps);
    if (to > from) Sound.tick(i / steps);
    await wait(32);
  }
  card.classList.remove("counting");
  el.classList.add("pop");
}

async function celebrate(card) {
  const c = JSON.parse(card.dataset.celebrate);
  card.removeAttribute("data-celebrate");
  card.scrollIntoView({ block: "nearest", behavior: calm ? "auto" : "smooth" });
  await countElo(card);
  const box = (card.querySelector("#elo") ?? card).getBoundingClientRect(), origin = { x: box.left + box.width / 2, y: box.top + box.height / 2 };
  if (c.delta > 0) { Sound.up(); confetti(Math.min(90, 25 + 3 * c.delta), origin); }
  else if (c.delta < 0) Sound.down();
  else if (c.verdict === "correct" || c.verdict === "minor_gaps") Sound.correct();
  else Sound.same();
  const news = [];
  if (c.rank_up) news.push([c.rank_up.symbol, `New rank: ${c.rank_up.name}`, "Your rating has moved up a band."]);
  if (c.level_up) news.push([c.level_up, `Level ${c.level_up}`, "Keep going."]);
  for (const b of c.badges) news.push([b.symbol, b.name, b.description]);
  if (c.goal_met) news.push(["✓", "Daily goal done", "That's today's practice finished."]);
  else if (c.run >= 3) news.push([`${c.run}`, `${c.run} in a row`, "You're on a run."]);
  for (const [i, n] of news.entries()) {
    await wait(i ? 900 : 700);
    Sound.fanfare();
    toast(...n);
    if (i === 0 && (c.rank_up || c.level_up)) confetti(110, { x: innerWidth / 2, y: innerHeight * 0.6 });
  }
}

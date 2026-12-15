// KaTeX rendering on load and after every htmx swap; hotkeys; attempt timer.
function renderMath(el) {
  if (!window.renderMathInElement) return;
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

document.addEventListener("DOMContentLoaded", () => {
  renderMath(document.body);

  const attempt = document.querySelector(".attempt[data-started]");
  const timer = document.getElementById("timer");
  if (attempt && timer) {
    const start = new Date(attempt.dataset.started);
    const tick = () => {
      const s = Math.max(0, Math.floor((Date.now() - start) / 1000));
      timer.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    };
    tick();
    setInterval(tick, 1000);
  }
});

document.addEventListener("htmx:afterSwap", (e) => renderMath(e.detail.target));

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const tag = (document.activeElement && document.activeElement.tagName) || "";
  if (["INPUT", "TEXTAREA", "SELECT"].includes(tag)) return;
  const ids = { h: "btn-hint", c: "btn-capture", s: "btn-submit", n: "btn-next" };
  const btn = document.getElementById(ids[e.key.toLowerCase()]);
  if (btn && !document.querySelector(".htmx-request")) {
    e.preventDefault();
    btn.click();
  }
});

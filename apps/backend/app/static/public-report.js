/* Public report renderer.
 *
 * Loaded by /report/<token> shell. Fetches view-model from
 * /api/reports/<token>, paints the page, tracks views + CTA clicks.
 * No external dependencies — vanilla DOM for resilience.
 */
(function () {
  const token = window.__BV_REPORT_TOKEN__;
  if (!token) return;
  const app = document.getElementById("app");
  const e = (v) =>
    String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[c]));
  const src = (asset) => (asset && asset.url) || "";
  const img = (asset, alt, pending) => {
    const u = src(asset);
    return u
      ? '<img src="' + e(u) + '" alt="' + e(alt) + '">'
      : '<div class="image-placeholder">' + e(pending || "Изображение формируется") + "</div>";
  };
  const list = (items, fb) =>
    Array.isArray(items) && items.length ? items : [fb || "Мягкая зона внимания."];
  const cls = (s) => (s === "good" ? "good" : s === "priority" ? "priority" : "attention");

  async function ctaClick() {
    try {
      const res = await fetch("/api/reports/" + token + "/cta-click", { method: "POST" });
      const data = await res.json();
      if (data && data.target_url) {
        window.location.href = data.target_url;
        return;
      }
    } catch (_) {
      /* swallow */
    }
    window.location.href = "#";
  }
  window.bvCtaClick = ctaClick;

  function render(r) {
    if (!r) {
      app.innerHTML =
        '<div class="loading-card"><div class="eyebrow">Отчёт недоступен</div><p>Не удалось загрузить публичный отчёт.</p></div>';
      return;
    }
    app.className = "";
    const zones = Array.isArray(r.zones) ? r.zones : [];
    const benefits = Array.isArray(r.benefits) ? r.benefits : (r.benefits && r.benefits.items) || [];
    const causes = Array.isArray(r.causes) ? r.causes : (r.causes && r.causes.items) || [];
    const forecast = Array.isArray(r.forecast) ? r.forecast : [];
    app.innerHTML =
      '<main class="bv-sheet">' +
      '<header class="bv-hero"><div><div class="bv-eyebrow">Bella Vladi · Face Protocol</div>' +
      '<h1 class="bv-display">Персональный <em>протокол лица</em></h1>' +
      '<p class="bv-lead">' + e(r.summary && r.summary.main_conclusion) + "</p>" +
      '<div class="bv-meta">' +
        '<div><span>Для</span><b>' + e(r.user && r.user.name) + "</b></div>" +
        '<div><span>Дата</span><b>' + e(r.meta && r.meta.analysis_date) + "</b></div>" +
      "</div></div>" +
      '<div class="bv-photo">' + img(r.images && r.images.original_photo, "Фото пользователя") + "</div>" +
      "</header>" +
      '<section class="bv-section"><h2>Главный вывод</h2>' +
      '<p class="bv-conclusion">' + e(r.summary && r.summary.main_conclusion) + "</p></section>" +
      '<section class="bv-section"><h2>Карта зон лица</h2><div class="bv-zones">' +
      zones
        .map(
          (z) =>
            '<article class="bv-zone bv-' + cls(z.status) + '">' +
            '<span class="bv-num">' + e(z.number) + "</span>" +
            "<div><b>" + e(z.label) + "</b><p>" + e(z.short_comment) + "</p>" +
            '<small>' + e(z.recommended_focus) + "</small></div></article>"
        )
        .join("") +
      "</div></section>" +
      '<section class="bv-section"><h2>Почему это происходит</h2><ul class="bv-bullets">' +
      list(causes, "Лимфоток, тонус мышц, осанка, мимика.")
        .map((c) => "<li>" + e(c) + "</li>").join("") +
      "</ul></section>" +
      '<section class="bv-section"><h2>Что даст фейсфитнес</h2><ul class="bv-bullets">' +
      list(benefits, "Свежесть и поддержка овала.")
        .map((b) => "<li>" + e(b) + "</li>").join("") +
      "</ul></section>" +
      '<section class="bv-section"><h2>Прогноз по времени</h2><div class="bv-timeline">' +
      forecast
        .map(
          (f) =>
            '<div class="bv-tl"><span>' + e(f.period) + "</span><p>" + e(f.text) + "</p></div>"
        )
        .join("") +
      "</div></section>" +
      '<section class="bv-section bv-after"><h2>After-photo</h2><div class="bv-after-grid">' +
      '<figure>' + img(r.images && r.images.original_photo, "До") + "<figcaption>Исходное фото</figcaption></figure>" +
      "<figure>" +
      ((r.after_photo && r.after_photo.state) === "ready"
        ? img(r.images && r.images.after_photo, "AI-визуализация")
        : img(null, "AI-визуализация", (r.after_photo && r.after_photo.message) || "Формируется")) +
      "<figcaption>AI-визуализация</figcaption></figure></div>" +
      '<p class="bv-note">' + e(r.after_photo && r.after_photo.message) + " Визуализация не является гарантией результата.</p></section>" +
      '<section class="bv-cta"><div><h3>Следующий шаг: персональная программа Bella Vladi</h3>' +
      "<p>Программа опирается на ваши зоны внимания и сильные стороны лица.</p></div>" +
      '<button class="bv-btn" type="button" onclick="bvCtaClick()">' + e((r.cta && r.cta.text) || "Получить программу") + " →</button></section>" +
      '<footer class="bv-footer"><span class="bv-brand">Bella Vladi</span><span>' + e(r.disclaimer) + "</span></footer>" +
      "</main>";
  }

  // Track view fire-and-forget
  fetch("/api/reports/" + token + "/view", { method: "POST" }).catch(() => {});

  fetch("/api/reports/" + token)
    .then((r) => {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    })
    .then((d) => render(d.view_model || d))
    .catch(() => render(null));
})();

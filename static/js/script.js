// Sanfte Scroll-Reveal-Animation für News-Karten und Link-Kacheln
document.addEventListener("DOMContentLoaded", () => {
  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const items = document.querySelectorAll(".video-card, .link-card, .news-card");

  if (prefersReducedMotion || !("IntersectionObserver" in window)) {
    items.forEach((el) => { el.style.opacity = 1; });
    return;
  }

  items.forEach((el) => {
    el.style.opacity = 0;
    el.style.transform = "translateY(12px)";
    el.style.transition = "opacity 0.5s ease, transform 0.5s ease";
  });

  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.style.opacity = 1;
          entry.target.style.transform = "translateY(0)";
          observer.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.15 }
  );

  items.forEach((el) => observer.observe(el));
});

// Hell-/Dunkelmodus-Kettchen: Klick "zieht" das Kettchen und schaltet das
// Farbschema um. Die Wahl wird gespeichert, damit sie auf jeder Unterseite
// erhalten bleibt.
document.addEventListener("DOMContentLoaded", () => {
  const toggle = document.querySelector(".theme-pull");
  if (!toggle) return;

  const knob = toggle.querySelector(".theme-pull-knob");
  const root = document.documentElement;

  function isDarkActive() {
    return root.getAttribute("data-theme") === "dark";
  }

  function updateKnob() {
    const dark = isDarkActive();
    if (knob) knob.textContent = dark ? "🌙" : "☀️";
    toggle.setAttribute(
      "aria-label",
      dark ? "Zu Hellmodus wechseln" : "Zu Dunkelmodus wechseln"
    );
  }

  updateKnob();

  toggle.addEventListener("click", () => {
    toggle.classList.add("pulling");
    setTimeout(() => toggle.classList.remove("pulling"), 550);

    if (isDarkActive()) {
      root.removeAttribute("data-theme");
      try { localStorage.setItem("mltv-theme", "light"); } catch (e) {}
    } else {
      root.setAttribute("data-theme", "dark");
      try { localStorage.setItem("mltv-theme", "dark"); } catch (e) {}
    }
    updateKnob();
  });
});

// Dampflok-Navigation: fährt bei Klick vor und am Gleisende wieder zurück
document.addEventListener("DOMContentLoaded", () => {
  const wrap = document.querySelector(".rail-track-wrap");
  const track = document.getElementById("railTrack");
  const loco = document.getElementById("railLocoBtn");
  if (!wrap || !track || !loco) return;

  let offset = 0;
  let direction = 1;

  loco.addEventListener("click", (event) => {
    event.preventDefault();

    const maxScroll = wrap.scrollWidth - wrap.clientWidth;
    if (maxScroll > 8) {
      const step = Math.max(180, Math.round(wrap.clientWidth * 0.55));
      if (wrap.scrollLeft >= maxScroll - 8) direction = -1;
      if (wrap.scrollLeft <= 8) direction = 1;
      wrap.scrollBy({ left: step * direction, behavior: "smooth" });
      loco.classList.toggle("is-reverse", direction === -1);
      return;
    }

    // Genug Spielraum auf Desktop, damit man die Bewegung klar sieht
    const freeSpace = wrap.clientWidth - track.scrollWidth - 28;
    const maxOffset = Math.max(140, freeSpace);

    offset += direction * 110;
    if (offset >= maxOffset) {
      offset = maxOffset;
      direction = -1;
    } else if (offset <= 0) {
      offset = 0;
      direction = 1;
    }

    track.style.transform = `translateX(${offset}px)`;
    loco.classList.toggle("is-reverse", direction === -1);
  });
});
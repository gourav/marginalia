// Progressive enhancement only: every page is fully rendered HTML without this file.
(() => {
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
  const root = document.body.dataset.root || "";

  const quotes = (() => {
    const el = $("#quotes-data");
    return el ? JSON.parse(el.textContent) : [];
  })();

  // ── Theme toggle ─────────────────────────────────────────────────
  $("[data-theme-toggle]")?.addEventListener("click", () => {
    const dark = document.documentElement.classList.toggle("dark");
    try { localStorage.setItem("theme", dark ? "dark" : "light"); } catch (_) {}
  });

  // ── Copy buttons ─────────────────────────────────────────────────
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy]");
    if (!button) return;
    try {
      const value = button.dataset.copy;
      const cut = value.lastIndexOf(" — ");
      await navigator.clipboard.writeText(`“${value.slice(0, cut)}” — ${value.slice(cut + 3)}`);
      const original = button.textContent;
      button.textContent = "Copied";
      setTimeout(() => (button.textContent = original), 1200);
    } catch (_) {}
  });

  const swap = (element, update) => {
    element.classList.add("is-out");
    setTimeout(() => {
      update();
      element.classList.remove("is-out");
    }, 160);
  };

  // ── Quote of the day (same quote all day, changes at local midnight) ──
  const daily = $("#daily");
  if (daily && quotes.length) {
    const body = $("[data-daily-body]", daily);
    const day = Math.floor((Date.now() - new Date().getTimezoneOffset() * 60000) / 86400000);
    // Hero quotes should fit a glance, so prefer short ones.
    const short = quotes.filter((q) => q.text.length <= 240);
    const pool = short.length ? short : quotes;
    let index = (day * 2654435761) % pool.length;

    const show = () => {
      const q = pool[index];
      $("[data-daily-text]", daily).textContent = `“${q.text}”`;
      const link = $("[data-daily-source]", daily);
      link.textContent = q.book;
      link.href = `${root}books/${q.slug}/`;
      const author = $("[data-daily-author]", daily);
      if (author) author.textContent = q.author ? `, ${q.author}` : "";
    };
    show();

    $("[data-daily-shuffle]", daily)?.addEventListener("click", () => {
      if (pool.length < 2) return;
      let next;
      do { next = Math.floor(Math.random() * pool.length); } while (next === index);
      index = next;
      swap(body, show);
    });
  }

  // ── Quotes page: live search + book filter ───────────────────────
  const filters = $("[data-filters]");
  if (filters) {
    const cards = $$("[data-quote]");
    const input = $("[data-filter-text]", filters);
    const select = $("[data-filter-book]", filters);
    const count = $("[data-filter-count]");
    const clear = $("[data-filter-clear]");
    const empty = $("[data-filter-empty]");

    const apply = () => {
      const terms = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      const book = select.value;
      const filtered = terms.length > 0 || book !== "";
      let visible = 0;
      for (const card of cards) {
        const match = (!book || card.dataset.book === book) && terms.every((t) => card.dataset.search.includes(t));
        card.hidden = !match;
        if (match) visible++;
      }
      count.textContent = filtered ? `Showing ${visible} of ${cards.length} quotes` : `${cards.length} quotes`;
      clear.hidden = !filtered;
      empty.hidden = visible > 0;
    };
    input.addEventListener("input", apply);
    select.addEventListener("change", apply);
    clear.addEventListener("click", () => {
      input.value = "";
      select.value = "";
      apply();
      input.focus();
    });
  }

  // ── Revise mode ──────────────────────────────────────────────────
  const revise = $("[data-revise]");
  if (revise && quotes.length) {
    const el = (name) => $(`[data-rv-${name}]`, revise);
    const body = el("body"), text = el("text"), source = el("source"), link = el("link"), author = el("author");
    const bookSelect = el("book"), hideBox = el("hide"), reveal = el("reveal"), count = el("count"), bar = el("bar");

    let deck = [], position = 0, revealed = false;

    const shuffled = (list) => {
      const copy = [...list];
      for (let i = copy.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [copy[i], copy[j]] = [copy[j], copy[i]];
      }
      return copy;
    };

    const render = () => {
      const q = deck[position];
      text.textContent = q ? q.text : "No quotes here yet.";
      link.textContent = q ? q.book : "";
      link.href = q ? `${root}books/${q.slug}/` : "#";
      author.textContent = q && q.author ? `, ${q.author}` : "";
      revealed = !hideBox.checked;
      source.classList.toggle("veiled", !revealed);
      reveal.hidden = revealed;
      count.hidden = !revealed;
      count.textContent = deck.length ? `${position + 1} / ${deck.length}` : "";
      bar.style.width = deck.length ? `${((position + 1) / deck.length) * 100}%` : "0%";
    };

    const go = (step) => {
      if (!deck.length) return;
      position = (position + step + deck.length) % deck.length;
      swap(body, render);
    };

    const rebuild = () => {
      const slug = bookSelect.value;
      deck = shuffled(slug ? quotes.filter((q) => q.slug === slug) : quotes);
      position = 0;
      history.replaceState(null, "", slug ? `#${slug}` : location.pathname);
      swap(body, render);
    };

    const showSource = () => {
      revealed = true;
      source.classList.remove("veiled");
      reveal.hidden = true;
      count.hidden = false;
    };

    const fromHash = location.hash.slice(1);
    if ($$("option", bookSelect).some((o) => o.value === fromHash)) bookSelect.value = fromHash;
    deck = shuffled(bookSelect.value ? quotes.filter((q) => q.slug === bookSelect.value) : quotes);
    render();

    bookSelect.addEventListener("change", rebuild);
    hideBox.addEventListener("change", render);
    el("shuffle").addEventListener("click", rebuild);
    el("next").addEventListener("click", () => go(1));
    el("prev").addEventListener("click", () => go(-1));
    reveal.addEventListener("click", showSource);

    document.addEventListener("keydown", (event) => {
      if (event.metaKey || event.ctrlKey || event.altKey || /^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName)) return;
      if (event.key === "ArrowRight" || event.key === "j") go(1);
      else if (event.key === "ArrowLeft" || event.key === "k") go(-1);
      else if (event.key === "s") rebuild();
      else if (event.key === " ") { event.preventDefault(); if (!revealed) showSource(); else go(1); }
    });
  }
})();

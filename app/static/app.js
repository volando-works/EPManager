// Interface strings are English right here; translations come with the page (window.ECM_I18N, see base.html).
// t("Saved"), t("{n} pcs", { n: 5 }), tn("{n} file", "{n} files", count). Keep messages as plain "…" literals:
// app/i18n/extract.py finds them that way.
const I18N = window.ECM_I18N || {};
const LANG = document.documentElement.lang || "en";
// the API answers in the language of the program that asks: ask in the language of the page, not of the browser
const API = { headers: { "Accept-Language": LANG } };
const pluralIndex = (n) => {
  n = Math.abs(n);
  if (LANG === "uk") return n % 10 === 1 && n % 100 !== 11 ? 0 : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? 1 : 2;
  if (LANG === "pl") return n === 1 ? 0 : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? 1 : 2;
  if (LANG === "cs") return n === 1 ? 0 : n >= 2 && n <= 4 ? 1 : 2;
  if (LANG === "fr") return n < 2 ? 0 : 1;
  return n === 1 ? 0 : 1;
};
const fill = (text, values) => text.replace(/\{(\w+)\}/g, (m, k) => (k in values ? values[k] : m));
function t(text, values = {}) {
  const tr = I18N[text];
  return fill((Array.isArray(tr) ? tr[0] : tr) || text, values);
}
function tn(one, many, n, values = {}) {
  const forms = I18N[one];
  const text = Array.isArray(forms) ? forms[Math.min(pluralIndex(n), forms.length - 1)] : (n === 1 ? one : many);
  return fill(text, { n, ...values });
}

// Numbers look the same everywhere: 1 200 (a no-break space between thousands), a dot in fractions
const fmtNum = (n) => Number(n).toLocaleString("uk-UA").replace(/\s/g, "\u00a0").replace(",", ".");

// The ± buttons, without reloading the page
document.addEventListener("click", async (e) => {
  const btn = e.target.closest(".stepper button[data-delta]");
  if (!btn) return;
  const box = btn.closest(".stepper");
  const delta = btn.dataset.delta;
  box.classList.add("busy");
  try {
    // on the part page the comment typed below goes with the buttons too
    const note = box.hasAttribute("data-big") ? box.closest(".qtybox")?.querySelector("[name=note]")?.value || "" : "";
    const body = new URLSearchParams({ delta, note });
    const r = await fetch(`/p/${box.dataset.part}/adjust`, {
      method: "POST", body, headers: { Accept: "application/json" }, credentials: "same-origin",
      signal: AbortSignal.timeout?.(10000),  // weak Wi-Fi: do not wait forever
    }).catch(() => null);
    if (!r) {  // the request may still have arrived, so do not say that nothing changed
      alert(t("No connection to the site: the quantity may not have changed. Reload the page to check."));
      return;
    }
    if (r.redirected || !(r.headers.get("content-type") || "").includes("json")) {
      // the session has ended: the server redirected to the login page
      location.href = `/login?next=${encodeURIComponent(location.pathname)}`;
      return;
    }
    const data = await r.json().catch(() => ({}));
    if (!r.ok || data.quantity === undefined) { alert(data.error || t("Could not change the quantity")); return; }
    const targets = box.hasAttribute("data-big") ? [document.getElementById("qty")] : box.querySelectorAll(".q");
    targets.forEach((el) => { if (el) { el.textContent = fmtNum(data.quantity); el.classList.remove("pop"); void el.offsetWidth; el.classList.add("pop"); } });
    const row = box.closest("tr, .qtybox");
    if (row) {
      row.classList.toggle("empty", data.quantity === 0);
      row.classList.toggle("low", data.quantity > 0 && data.low_stock);
    }
  } finally { box.classList.remove("busy"); }
});

// A confirmation dialog in the site's style (instead of the system confirm)
function ecmConfirm({ title, detail = "", ok = t("Delete"), danger = true }) {
  return new Promise((resolve) => {
    const dlg = document.createElement("dialog");
    dlg.className = "confirm";
    dlg.innerHTML = `<form method="dialog">
        <span class="confirm-ic ${danger ? "danger" : ""}" aria-hidden="true"><svg class="ic"><use href="/static/icons.svg?v=1#${danger ? "trash" : "question"}"/></svg></span>
        <h2></h2><p class="detail"></p>
        <div class="confirm-actions">
          <button value="no" class="btn ghost"></button>
          <button value="yes" class="btn ${danger ? "danger-solid" : "primary"}"></button>
        </div></form>`;
    dlg.querySelector("h2").textContent = title;
    const d = dlg.querySelector(".detail");
    if (detail) d.textContent = detail; else d.remove();
    dlg.querySelector('[value="yes"]').textContent = ok;
    dlg.querySelector('[value="no"]').textContent = t("Cancel");
    document.body.appendChild(dlg);
    dlg.addEventListener("close", () => { resolve(dlg.returnValue === "yes"); dlg.remove(); });
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close("no"); });  // a click outside the dialog
    dlg.showModal();
    dlg.querySelector('[value="no"]').focus();
  });
}

document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-confirm]");
  if (!el || el.dataset.confirmed) return;
  e.preventDefault();
  const yes = await ecmConfirm({ title: el.dataset.confirm, detail: el.dataset.confirmDetail || "",
                                 ok: el.dataset.confirmOk || t("Delete") });
  if (!yes) return;
  el.dataset.confirmed = "1";
  if (el.form) el.form.requestSubmit(el.type === "submit" || el.tagName === "BUTTON" ? el : undefined);
  else el.click();
  // ask again next time: after "Back" the page may return as it was left, and one click would delete or take
  delete el.dataset.confirmed;
});


// Busy state: after a form is sent its buttons are disabled so it is not sent twice,
// and the pressed one says what is happening ("Saving…", "Uploading…" from data-busy)
document.addEventListener("submit", (e) => {
  const form = e.target;
  if (form.method === "dialog" || form.method === "get" || e.defaultPrevented) return;
  const submitter = e.submitter || form.querySelector("button:not([type=button])");
  // disable after the browser has collected the form data (otherwise the button's name/value would be lost)
  setTimeout(() => {
    form.querySelectorAll("button:not([type=button])").forEach((b) => { b.disabled = true; });
    if (submitter && submitter.tagName === "BUTTON") {
      submitter.classList.add("is-busy");
      const busy = submitter.dataset.busy || form.dataset.busy;
      if (busy && !submitter.querySelector("svg") && submitter.textContent.trim().length > 2) submitter.textContent = busy;
    }
  }, 0);
});
// coming "Back" from the browser cache: the buttons are active again
window.addEventListener("pageshow", (e) => {
  if (e.persisted) document.querySelectorAll("button[disabled]").forEach((b) => { b.disabled = false; b.classList.remove("is-busy"); });
});

// A hint showing how a value was understood: "4k7" → "4.7 kΩ"
function initUnitPreview(root) {
  root.querySelectorAll("input[data-unit]").forEach((inp) => {
    const out = inp.parentElement.querySelector(".preview");
    let timer;  // not "t": that is the translation function
    const check = () => {
      clearTimeout(timer);
      if (!inp.value.trim()) { out.textContent = ""; out.className = "preview"; return; }
      timer = setTimeout(async () => {
        const r = await fetch(`/api/parse?value=${encodeURIComponent(inp.value)}&unit=${encodeURIComponent(inp.dataset.unit)}`, API);
        if (r.ok) { const d = await r.json(); out.textContent = "= " + d.display; out.className = "preview ok"; }
        else { out.textContent = t("not understood"); out.className = "preview bad"; }
      }, 250);
    };
    inp.addEventListener("input", check);
    check();
  });
}
initUnitPreview(document);

// Part form: when the category changes, swap in its fields without reloading.
// Nothing typed is lost: fields with the same key (resistance in THT and SMD) are filled again,
// and the values of the others are remembered in case the previous category is chosen again.
document.querySelectorAll("select[data-category-fields]").forEach((sel) => {
  const memo = {};
  const remember = () => document.querySelectorAll("#attr-fields [name^=attr_]").forEach((i) => {
    memo[i.name] = i.type === "checkbox" ? i.checked : i.value;
  });
  let seq = 0;
  sel.addEventListener("change", async () => {
    remember();
    const my = ++seq;
    const r = await fetch(`${sel.dataset.categoryFields}?category=${encodeURIComponent(sel.value)}`, { credentials: "same-origin" });
    if (my !== seq) return;  // another category was chosen meanwhile
    if (!r.ok || r.redirected) { location.href = `/login?next=${encodeURIComponent(location.pathname)}`; return; }
    const tpl = document.createElement("template");
    tpl.innerHTML = (await r.text()).trim();
    const fresh = tpl.content.querySelector("#attr-fields");
    fresh.querySelectorAll("[name^=attr_]").forEach((i) => {
      if (!(i.name in memo)) return;
      if (i.type === "checkbox") i.checked = memo[i.name]; else i.value = memo[i.name];
    });
    document.getElementById("attr-fields").replaceWith(fresh);
    initUnitPreview(fresh);
    initPackagePickers(fresh);
    sel.form.dispatchEvent(new Event("ecm:fields"));  // the duplicates hint depends on the category and its fields
  });
});

// Category guessing: while the name or marking is typed, the server picks the category.
// Once the person picks a category themselves, it is left alone.
(() => {
  const sel = document.querySelector("select[data-auto-guess]");
  if (!sel) return;
  const form = sel.form;
  const hint = form.querySelector(".guess-hint");
  const inputs = ["name", "mpn"].map((n) => form.elements[n]).filter(Boolean);
  let manual = false, auto = false, timer, seq = 0;
  sel.addEventListener("change", () => { if (!auto) { manual = true; if (hint) hint.hidden = true; } });
  const guess = async () => {
    const text = inputs.map((i) => i.value).join(" ").trim();
    if (manual || text.length < 2) return;
    const my = ++seq;
    const r = await fetch(`${sel.dataset.autoGuess}?text=${encodeURIComponent(text)}`).catch(() => null);
    if (!r || !r.ok || my !== seq || manual) return;
    const { category } = await r.json();
    if (!category || category === sel.value) return;
    auto = true;
    sel.value = category;
    sel.dispatchEvent(new Event("change"));  // loads the category's fields
    auto = false;
    if (hint) hint.hidden = false;
  };
  inputs.forEach((i) => i.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(guess, 400); }));
})();

// "You already have this": while a new part is described, the server looks for the same one
(() => {
  const box = document.querySelector("[data-duplicates]");
  if (!box) return;
  const form = box.closest("form");
  const wanted = (name) => ["name", "mpn", "condition", "category"].includes(name) || name.startsWith("attr_");
  let timer, seq = 0;
  const check = async () => {
    const params = new URLSearchParams();
    for (const [k, v] of new FormData(form)) if (wanted(k) && typeof v === "string" && v.trim()) params.append(k, v);
    const my = ++seq;
    const r = await fetch(`${box.dataset.duplicates}?${params}`, { credentials: "same-origin" }).catch(() => null);
    if (!r || !r.ok || r.redirected || my !== seq) return;
    box.innerHTML = await r.text();
    box.hidden = !box.querySelector(".dup");
  };
  const later = (e) => { if (wanted(e.target.name || "")) { clearTimeout(timer); timer = setTimeout(check, 450); } };
  form.addEventListener("input", later);
  form.addEventListener("change", later);
  form.addEventListener("ecm:fields", () => { clearTimeout(timer); check(); });
  box.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-add-to]");
    if (!btn) return;
    const qty = form.elements.quantity;
    if (!(Number(qty.value) > 0)) { alert(t("First enter how many pieces to add")); qty.focus(); return; }
    // a separate small form: the rest of the big one (name, photo…) is not needed
    const f = document.createElement("form");
    f.method = "post";
    f.action = btn.dataset.addTo;
    const i = document.createElement("input");
    i.type = "hidden"; i.name = "delta"; i.value = qty.value;
    f.append(i);
    document.body.append(f);
    f.submit();
  });
})();

// Parts table: choose several and move them to another location
document.querySelectorAll("[data-bulk]").forEach((bulk) => {
  const bar = bulk.querySelector(".bulk-bar");
  const start = bulk.querySelector("[data-bulk-on]");
  const picks = [...bulk.querySelectorAll(".pick")];
  const sync = () => {
    const n = picks.filter((p) => p.checked).length;
    bar.querySelector("[data-bulk-count]").textContent = n;
    bar.querySelector("[data-bulk-go]").disabled = !n;
    picks.forEach((p) => p.closest("tr").classList.toggle("picked", p.checked));
  };
  const mode = (on) => {
    bulk.classList.toggle("picking", on);
    bar.hidden = !on;
    start.hidden = on;
    if (!on) picks.forEach((p) => { p.checked = false; });
    sync();
  };
  start.addEventListener("click", () => mode(true));
  bar.querySelector("[data-bulk-off]").addEventListener("click", () => mode(false));
  bar.querySelector("[data-bulk-all]").addEventListener("click", () => {
    const on = picks.some((p) => !p.checked);
    picks.forEach((p) => { p.checked = on; });
    sync();
  });
  bulk.addEventListener("change", (e) => { if (e.target.matches(".pick")) sync(); });
  // while choosing, a click anywhere in the row chooses it (except the ± buttons)
  bulk.querySelector("tbody").addEventListener("click", (e) => {
    if (!bulk.classList.contains("picking") || e.target.closest(".stepper, .pick")) return;
    e.preventDefault();
    const p = e.target.closest("tr").querySelector(".pick");
    p.checked = !p.checked;
    sync();
  });
  bar.addEventListener("submit", () => {
    bar.querySelectorAll("[name=ids]").forEach((i) => i.remove());
    picks.filter((p) => p.checked).forEach((p) => {
      const i = document.createElement("input");
      i.type = "hidden"; i.name = "ids"; i.value = p.value;
      bar.append(i);
    });
  });
  mode(false);  // "Back" in the browser may bring back old ticks
});

// Settings: the rates are typed by hand only when they are not taken from the bank
document.querySelectorAll("[data-rates-auto]").forEach((box) => {
  const sync = () => box.form.querySelectorAll("[name=rate]").forEach((i) => { i.readOnly = box.checked; });
  box.addEventListener("change", sync);
  sync();
});

// The price of a lot: "2.5/1000" → "= 0.0025 per piece"
document.querySelectorAll("[data-price]").forEach((inp) => {
  const hint = inp.parentElement.querySelector("[data-price-hint]");
  const show = () => {
    const parts = inp.value.replace(/\s/g, "").replaceAll(",", ".").split("/");
    const [lot, pieces] = parts.map(Number);
    const each = lot / pieces;
    hint.textContent = parts.length === 2 && parts[0] && pieces > 0 && Number.isFinite(each) && each >= 0
      ? t("= {price} per piece", { price: Number(each.toPrecision(6)).toFixed(14).replace(/\.?0+$/, "") })
      : hint.dataset.default;
  };
  inp.addEventListener("input", show);
  show();
});

// Package picker with pictures: a tile → the value in the field, a thumbnail next to the field
function initPackagePickers(root) {
  const alike = Object.fromEntries([..."авекмнорстухі"].map((ch, i) => [ch, "abekmhopctyxi"[i]]));  // "ТО-92" in Cyrillic; as in packages.py
  const norm = (x) => (x || "").toLowerCase().replace(/[^a-z0-9а-яіїє]/g, "").replace(/[а-яі]/g, (ch) => alike[ch] || ch);
  root.querySelectorAll("[data-pkg-field]").forEach((field) => {
    const input = field.querySelector("[data-pkg-input]");
    const thumb = field.querySelector(".pkg-thumb");
    const dlg = field.querySelector("dialog");
    const search = dlg.querySelector("[data-pkg-search]");
    const custom = dlg.querySelector("[data-pkg-custom]");
    const tiles = [...dlg.querySelectorAll(".pkg-tile")];
    const named = (t, name) => name && t.dataset.names.split(" ").includes(name);  // "UMT3" is SOT-323
    const sync = () => {
      const tile = tiles.find((t) => norm(t.dataset.value) === norm(input.value));
      tiles.forEach((t) => t.classList.toggle("on", t === tile));
      const img = (tile || tiles.find((t) => named(t, norm(input.value))))?.dataset.img || "";
      thumb.hidden = !img;
      if (img) thumb.querySelector("img").src = img;
    };
    const choose = (value) => {
      input.value = value;
      sync();
      dlg.close();
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    };
    const filter = () => {
      const q = norm(search.value);
      let any = false;
      dlg.querySelectorAll(".pkg-group").forEach((g) => {
        let shown = 0;
        g.querySelectorAll(".pkg-tile").forEach((t) => {
          const ok = !q || norm(t.dataset.value + " " + (t.querySelector("small")?.textContent || "")).includes(q)
            || t.dataset.names.split(" ").some((n) => n.startsWith(q));
          t.hidden = !ok;
          shown += ok ? 1 : 0;
        });
        g.hidden = !shown;
        any = any || shown > 0;
      });
      dlg.querySelector(".pkg-empty").hidden = any;
    };
    field.querySelector("[data-pkg-open]").addEventListener("click", () => {
      search.value = "";
      custom.value = "";
      filter();
      dlg.showModal();
      const on = tiles.find((t) => t.classList.contains("on"));
      if (on) on.scrollIntoView({ block: "center" });
      search.focus();
    });
    search.addEventListener("input", filter);
    tiles.forEach((t) => t.addEventListener("click", () => choose(t.dataset.value)));
    dlg.querySelector("[data-pkg-use]").addEventListener("click", () => { if (custom.value.trim()) choose(custom.value.trim()); });
    dlg.querySelector("[data-pkg-close]").addEventListener("click", () => dlg.close());
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });  // a click outside the dialog
    dlg.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || !e.target.matches("input")) return;
      e.preventDefault();  // otherwise Enter would submit the whole part form
      if (e.target === custom && custom.value.trim()) choose(custom.value.trim());
      if (e.target === search) {
        const q = norm(search.value), open = tiles.filter((t) => !t.hidden && !t.closest(".pkg-group").hidden);
        const first = open.find((t) => norm(t.dataset.value) === q) || open.find((t) => named(t, q)) || open[0];
        if (first) choose(first.dataset.value);
        else if (search.value.trim()) choose(search.value.trim());
      }
    });
    input.addEventListener("input", sync);
    sync();
  });
}
initPackagePickers(document);

// The category fields editor
// A field of a category: the bin marks a saved field for deletion (until "Undo" or saving); a new one just goes
document.getElementById("attr-rows")?.addEventListener("click", (e) => {
  const row = e.target.closest(".attr-row");
  if (!row) return;
  const del = row.querySelector("input[data-attr-delete]");
  if (e.target.closest("[data-attr-del]")) {
    if (!del) { row.remove(); return; }
    del.value = "1";
    row.classList.add("deleting");
    row.querySelector(".attr-gone").hidden = false;
    row.querySelector("[data-attr-undo]").focus();
  } else if (e.target.closest("[data-attr-undo]") && del) {
    del.value = "";
    row.classList.remove("deleting");
    row.querySelector(".attr-gone").hidden = true;
    row.querySelector("[data-attr-del]").focus();
  }
});
const addAttr = document.getElementById("add-attr");
if (addAttr) {
  let n = document.querySelectorAll("#attr-rows .attr-row").length + 1000;
  addAttr.addEventListener("click", () => {
    const html = document.getElementById("attr-tpl").innerHTML.replaceAll("__I__", String(n++));
    document.getElementById("attr-rows").insertAdjacentHTML("beforeend", html);
  });
}

// Fields with a <datalist> (a part in Production, manufacturer, country, currency, a stock note, a choice field):
// the browser's own list cannot be styled and in Chrome it opens as a huge white column, so the options are shown
// in our own drop-down instead. The <datalist> stays in the page as the source of options; the field loses its
// list attribute, so the browser's list never opens. Fields that appear later (category fields) are taken on focus.
(() => {
  const MAX = 80;  // options drawn at once: typing narrows the rest down
  const pop = document.createElement("div");
  pop.className = "combo-pop";
  pop.hidden = true;
  pop.setAttribute("role", "listbox");
  document.body.appendChild(pop);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const norm = (s) => String(s ?? "").toLowerCase().replace(/ё/g, "е");
  let input = null, active = -1, shown = [];

  const options = (el) => [...(document.getElementById(el.dataset.combo)?.options || [])]
    .map((o) => ({ value: o.value, label: o.label !== o.value ? o.label : "" }));

  const place = () => {
    if (!input) return;
    const r = input.getBoundingClientRect();
    const below = window.innerHeight - r.bottom - 12, above = r.top - 12;
    const up = below < 180 && above > below;
    pop.style.left = `${r.left}px`;
    pop.style.width = `${r.width}px`;
    pop.style.maxHeight = `${Math.min(320, Math.max(120, up ? above : below))}px`;
    pop.style.top = up ? "" : `${r.bottom + 6}px`;
    pop.style.bottom = up ? `${window.innerHeight - r.top + 6}px` : "";
  };
  const setActive = (i) => {
    const items = [...pop.querySelectorAll(".co")];
    active = items.length ? (i + items.length) % items.length : -1;
    items.forEach((a, j) => a.classList.toggle("active", j === active));
    items[active]?.scrollIntoView({ block: "nearest" });
  };
  const hide = () => { pop.hidden = true; active = -1; input?.setAttribute("aria-expanded", "false"); };

  function show(all = false) {
    if (!input) return;
    const opts = options(input);
    const q = norm(input.value).trim();
    // a value that is already one of the options: show them all, as when the field is empty
    const words = all || !q || opts.some((o) => norm(o.value) === q) ? [] : q.split(/\s+/);
    const found = opts.filter((o) => words.every((w) => norm(`${o.value} ${o.label}`).includes(w)));
    shown = found.slice(0, MAX);
    if (!opts.length) return hide();
    pop.innerHTML = shown.length
      ? shown.map((o, i) => `<div class="co" role="option" data-i="${i}"><b>${esc(o.value)}</b>${o.label ? `<small>${esc(o.label)}</small>` : ""}</div>`).join("")
        + (found.length > MAX ? `<div class="co-more">${esc(t("Type more to narrow the list"))}</div>` : "")
      : `<div class="co-more">${esc(t("Nothing found"))}</div>`;
    active = -1;
    place();
    pop.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }
  const pick = (i) => {
    if (!input || !shown[i]) return;
    input.value = shown[i].value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    hide();
  };

  const take = (el) => {
    if (el.dataset.combo) return;
    el.dataset.combo = el.getAttribute("list");
    el.removeAttribute("list");
    el.setAttribute("autocomplete", "off");
    el.setAttribute("role", "combobox");
    el.setAttribute("aria-expanded", "false");
  };
  document.querySelectorAll("input[list]").forEach(take);

  document.addEventListener("focusin", (e) => {
    const el = e.target;
    if (!(el instanceof HTMLInputElement) || !(el.hasAttribute("list") || el.dataset.combo)) return;
    take(el);
    input = el;
    show(true);
  });
  document.addEventListener("input", (e) => { if (e.target === input && e.isTrusted) show(); });
  document.addEventListener("click", (e) => {
    if (e.target === input) { if (pop.hidden) show(true); return; }
    if (!pop.contains(e.target)) hide();
  });
  document.addEventListener("keydown", (e) => {
    if (e.target !== input) return;
    if (e.key === "ArrowDown") { e.preventDefault(); if (pop.hidden) show(true); else setActive(active + 1); }
    else if (e.key === "ArrowUp" && !pop.hidden) { e.preventDefault(); setActive(active - 1); }
    else if (e.key === "Enter" && !pop.hidden && active >= 0) { e.preventDefault(); pick(active); }
    else if (e.key === "Escape" && !pop.hidden) { e.preventDefault(); hide(); }
    else if (e.key === "Tab") hide();
  });
  pop.addEventListener("mousedown", (e) => e.preventDefault());  // the field keeps the focus
  pop.addEventListener("click", (e) => { const o = e.target.closest(".co"); if (o) pick(Number(o.dataset.i)); });
  pop.addEventListener("mousemove", (e) => {
    const o = e.target.closest(".co");
    if (o && Number(o.dataset.i) !== active) setActive(Number(o.dataset.i));
  });
  window.addEventListener("resize", place);
  document.addEventListener("scroll", (e) => { if (!pop.contains(e.target)) place(); }, true);
})();

// New category: the code for links follows the name (Latin letters, Cyrillic transliterated) until it is typed by hand
(() => {
  const slug = document.querySelector("input[data-slug-from]");
  const name = slug && slug.form.querySelector(`input[name="${slug.dataset.slugFrom}"]`);
  if (!name) return;
  const UA = { а: "a", б: "b", в: "v", г: "h", ґ: "g", д: "d", е: "e", є: "ie", ж: "zh", з: "z", и: "y", і: "i", ї: "i",
    й: "i", к: "k", л: "l", м: "m", н: "n", о: "o", п: "p", р: "r", с: "s", т: "t", у: "u", ф: "f", х: "kh", ц: "ts",
    ч: "ch", ш: "sh", щ: "shch", ь: "", ю: "iu", я: "ia", ы: "y", э: "e", ё: "e", ъ: "" };
  const START = { є: "ye", ї: "yi", й: "y", ю: "yu", я: "ya" };  // at the start of a word (the official Ukrainian rules)
  const latin = (text) => text.toLowerCase().replace(/[\u2019'ʼ`]/g, "")
    .replace(/[а-яіїєґёыэъ]/g, (ch, i, s) => (i === 0 || !/[а-яіїєґёыэъ]/.test(s[i - 1])) && START[ch] ? START[ch] : UA[ch])
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ß/g, "ss").replace(/œ/g, "oe").replace(/ł/g, "l").replace(/ı/g, "i")  // é → e, ñ → n
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60).replace(/-+$/, "");
  let typed = slug.value.trim() !== "";
  slug.addEventListener("input", () => { typed = slug.value.trim() !== ""; });
  name.addEventListener("input", () => { if (!typed) slug.value = latin(name.value); });
})();

// Settings → categories: drag a category by its handle among those on the same level (with its subcategories)
(() => {
  const table = document.querySelector("table[data-reorder]");
  if (!table) return;
  const rows = () => [...table.querySelectorAll("tr[data-id]")];
  const depth = (tr) => Number(tr.dataset.depth);
  const block = (tr) => {  // the row with all its subcategories under it
    const out = [tr];
    for (let n = tr.nextElementSibling; n && n.dataset.id && depth(n) > depth(tr); n = n.nextElementSibling) out.push(n);
    return out;
  };
  const toast = (msg, kind) => {
    let box = document.querySelector(".toasts");
    if (!box) { box = document.createElement("div"); box.className = "toasts"; box.setAttribute("role", "status"); document.body.append(box); }
    const t = document.createElement("div");
    t.className = `toast ${kind}`;
    t.textContent = msg;
    box.append(t);
    setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 260); }, kind === "err" ? 7000 : 2500);
  };
  let drag = null, target = null, before = false;
  const clear = () => table.querySelectorAll(".drop-before, .drop-after").forEach((r) => r.classList.remove("drop-before", "drop-after"));

  table.addEventListener("pointerdown", (e) => { const g = e.target.closest(".grip"); if (g) g.closest("tr").draggable = true; });
  table.addEventListener("dragstart", (e) => {
    const tr = e.target.closest?.("tr[data-id]");
    if (!tr || !tr.draggable) return;
    drag = tr;
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", tr.dataset.id);
    requestAnimationFrame(() => block(tr).forEach((r) => r.classList.add("dragging")));
  });
  table.addEventListener("dragover", (e) => {
    if (!drag) return;
    let tr = e.target.closest("tr[data-id]");
    // over a subcategory of a neighbour: aim at that neighbour (the row on the dragged one's level above it)
    while (tr && depth(tr) > depth(drag)) tr = tr.previousElementSibling;
    clear();
    target = null;
    if (!tr || !tr.dataset.id || tr === drag || tr.dataset.parent !== drag.dataset.parent) return;
    e.preventDefault();
    const own = e.target.closest("tr[data-id]") === tr, r = tr.getBoundingClientRect();
    before = own && e.clientY < r.top + r.height / 2;
    target = tr;
    (before ? tr : block(tr).at(-1)).classList.add(before ? "drop-before" : "drop-after");
  });
  table.addEventListener("drop", async (e) => {
    if (!drag || !target) return;
    e.preventDefault();
    const moving = block(drag);
    const anchor = before ? target : block(target).at(-1).nextElementSibling;
    moving.forEach((r) => anchor ? anchor.before(r) : table.querySelector("tbody, table").append(r));
    clear();
    const body = new FormData();
    body.set("parent", drag.dataset.parent);
    rows().filter((r) => r.dataset.parent === drag.dataset.parent).forEach((r) => body.append("ids", r.dataset.id));
    const moved = drag;
    const res = await fetch(table.dataset.reorder, { method: "POST", body }).catch(() => null);
    if (res && res.ok) {
      block(moved).forEach((r) => { r.classList.remove("saved"); void r.offsetWidth; r.classList.add("saved"); });
      toast(table.dataset.saved, "ok");
    } else {
      const msg = res ? (await res.json().catch(() => ({}))).error : "";
      toast(msg || table.dataset.failed, "err");
      setTimeout(() => location.reload(), 1500);  // back to the order the server has
    }
  });
  table.addEventListener("dragend", () => {
    rows().forEach((r) => { r.classList.remove("dragging"); r.draggable = false; });
    clear();
    drag = target = null;
  });
})();

// An autofilter (like Excel's) in a column header: tick the values to show, search the list, "(Select all)"
document.querySelectorAll("[data-autofilter]").forEach((af) => {
  const items = [...af.querySelectorAll(".af-item")];
  const all = af.querySelector("[data-af-all]");
  const visible = () => items.filter((i) => !i.hidden);
  const sync = () => {
    const boxes = visible().map((i) => i.querySelector("input"));
    const on = boxes.filter((b) => b.checked).length;
    all.checked = boxes.length > 0 && on === boxes.length;
    all.indeterminate = on > 0 && on < boxes.length;
  };
  af.querySelector("[data-af-search]").addEventListener("input", (e) => {
    const q = e.target.value.trim().replace(/İ/g, "i").toLowerCase();
    items.forEach((i) => { i.hidden = q !== "" && !i.dataset.afText.includes(q); });
    sync();
  });
  all.addEventListener("change", () => { visible().forEach((i) => { i.querySelector("input").checked = all.checked; }); });
  af.addEventListener("change", (e) => { if (e.target !== all) sync(); });
  af.addEventListener("toggle", () => { if (af.open) { sync(); af.querySelector("[data-af-search]").focus(); } });
  document.addEventListener("click", (e) => { if (af.open && !af.contains(e.target)) af.open = false; });
  af.addEventListener("keydown", (e) => { if (e.key === "Escape") { af.open = false; af.querySelector("summary").focus(); } });
  sync();
});

// Production, "Add parts": more rows with the button; the cross removes a row (the last one is only emptied)
(() => {
  const rows = document.querySelector("[data-add-rows]");
  const tpl = document.querySelector("template[data-add-row-tpl]");
  if (!rows || !tpl) return;
  let n = rows.children.length;
  document.querySelector("[data-add-row]")?.addEventListener("click", () => {
    rows.insertAdjacentHTML("beforeend", tpl.innerHTML.replaceAll("__I__", String(n++)));
    rows.lastElementChild.querySelector("input").focus();
  });
  rows.addEventListener("click", (e) => {
    const row = e.target.closest("[data-row-del]")?.closest(".build-add");
    if (!row) return;
    if (rows.children.length > 1) {
      (row.nextElementSibling || row.previousElementSibling)?.querySelector("input")?.focus();
      row.remove();
    } else {
      row.querySelectorAll("input").forEach((i) => { i.value = ""; });
      row.querySelector("input").focus();
    }
  });
})();

// Production: "used parts too" counts the list again at once
document.querySelector("[data-build-used]")?.addEventListener("change", (e) => e.target.form.requestSubmit());

// Suggestions while typing in the main search
(() => {
  const form = document.querySelector("header .search");
  const input = form?.querySelector("input[name=q]");
  if (!input) return;
  const box = document.createElement("div");
  box.className = "suggest";
  box.hidden = true;
  form.appendChild(box);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const heads = { exact: "", similar: t("Did you mean"), nearest: t("Nearest values") };
  let timer, seq = 0, active = -1;

  const links = () => [...box.querySelectorAll("a[data-i]")];
  const setActive = (i) => {
    const ls = links();
    active = ls.length ? (i + ls.length) % ls.length : -1;
    ls.forEach((a, j) => a.classList.toggle("active", j === active));
  };
  const hide = () => { box.hidden = true; active = -1; };

  async function update() {
    const q = input.value.trim();
    if (q.length < 2) return hide();
    const my = ++seq;
    const r = await fetch(`/api/suggest?q=${encodeURIComponent(q)}`, API).catch(() => null);
    if (!r || !r.ok || my !== seq) return;
    const { items, more } = await r.json();
    if (!items.length) {
      box.innerHTML = `<div class="head">${esc(t("Nothing found"))}</div>`;
      box.hidden = false;
      return;
    }
    let html = "", last = "exact", i = 0;
    for (const it of items) {
      if (it.kind !== last && heads[it.kind]) html += `<div class="head">${heads[it.kind]}</div>`;
      last = it.kind;
      // no photo: its package (a setting) or the badge of its category, as in the lists (a schematic symbol, or else the first letter)
      const badge = it.symbol ? `<svg class="ic"><use href="/static/icons.svg?v=4#${esc(it.symbol)}"/></svg>` : esc(it.letter);
      const pic = it.thumb ? `<img class="si" src="${esc(it.thumb)}" alt="">`
        : it.package_photo ? `<img class="si pkg" src="${esc(it.package_photo)}" alt="">`
        : `<span class="si av sm hue-${Number(it.hue) || 0}${it.symbol ? " sym" : ""}">${badge}</span>`;
      html += `<a href="${esc(it.url)}" data-i="${i++}">${pic}
        <span class="sn">${esc(it.name)}</span>
        <span class="sq">${esc(t("{n} pcs", { n: fmtNum(it.quantity) }))}<small>${esc(it.location)}</small></span>
        <span class="ss">${esc(it.category)}${it.summary ? " · " + esc(it.summary) : ""}</span></a>`;
    }
    html += `<a class="all" href="/search?q=${encodeURIComponent(q)}">${esc(more ? t("All results (there are more)") : t("All results"))} ↵</a>`;
    box.innerHTML = html;
    box.hidden = false;
    active = -1;
  }

  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(update, 150); });
  input.addEventListener("focus", () => { if (input.value.trim().length >= 2) update(); });
  input.addEventListener("keydown", (e) => {
    if (box.hidden) return;
    if (e.key === "ArrowDown") { e.preventDefault(); setActive(active + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive(active - 1); }
    else if (e.key === "Escape") { hide(); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); location.href = links()[active].href; }
  });
  document.addEventListener("click", (e) => { if (!form.contains(e.target)) hide(); });
})();

// The side menu on a narrow screen: slides in from the left, closes on the backdrop or Esc
(() => {
  const btn = document.querySelector(".side-btn");
  const scrim = document.querySelector("[data-side-close]");
  if (!btn || !scrim) return;
  const open = (on) => {
    document.body.classList.toggle("side-open", on);
    scrim.hidden = !on;
    btn.setAttribute("aria-expanded", String(on));
    if (on) document.querySelector("#side .nav-item")?.focus({ preventScroll: true });
  };
  btn.addEventListener("click", () => open(true));
  scrim.addEventListener("click", () => open(false));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && document.body.classList.contains("side-open")) { open(false); btn.focus(); }
  });
})();

// Ctrl+K (⌘K on a Mac) focuses the search
(() => {
  const input = document.querySelector("header .search input[name=q]");
  if (!input) return;
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") {
      e.preventDefault(); input.focus(); input.select();
    }
  });
})();

// Notifications at the bottom: disappear by themselves (errors stay longer), or with the cross
document.querySelectorAll("[data-toast]").forEach((t) => {
  const hide = () => { t.classList.add("out"); setTimeout(() => t.remove(), 260); };
  t.querySelector(".close")?.addEventListener("click", hide);
  setTimeout(hide, t.classList.contains("err") ? 9000 : 4500);
});

// Theme picker: swatches at the bottom of the menu; the browser remembers the choice
(() => {
  const swatches = [...document.querySelectorAll("[data-theme-set]")];
  if (!swatches.length) return;
  const nameEl = document.querySelector("[data-theme-name]");
  const meta = document.querySelector('meta[name="theme-color"]');
  const sync = () => {
    const cur = document.documentElement.dataset.theme || "workshop";
    swatches.forEach((sw) => {
      const on = sw.dataset.themeSet === cur;
      sw.setAttribute("aria-checked", String(on));
      if (on && nameEl) nameEl.textContent = sw.dataset.name;
    });
    if (meta) meta.content = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
  };
  swatches.forEach((sw) => sw.addEventListener("click", () => {
    document.documentElement.dataset.theme = sw.dataset.themeSet;
    try { localStorage.setItem("ecm-ui-theme", sw.dataset.themeSet); } catch (e) {}
    sync();
  }));
  sync();
})();


// Language list in the menu: the chosen option is a link that remembers the language and comes back to this page
document.querySelectorAll("[data-lang-pick]").forEach((sel) => {
  sel.addEventListener("change", () => location.assign(sel.value));
  // "Back" may restore the page as it was left, with the other language still picked
  addEventListener("pageshow", () => { sel.selectedIndex = [...sel.options].findIndex((o) => o.defaultSelected); });
});

// Copying the recovery code (over plain http:// on a local network the Clipboard API is unavailable, so select instead)
document.querySelector("[data-copy-code]")?.addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  const text = document.querySelector("[data-code]").textContent.trim();
  let ok = false;
  try { await navigator.clipboard.writeText(text); ok = true; } catch (err) {
    const range = document.createRange();
    range.selectNodeContents(document.querySelector("[data-code]"));
    const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range);
    try { ok = document.execCommand("copy"); } catch (err2) {}
  }
  btn.querySelector("span").textContent = ok ? t("Copied") : t("Selected: press Ctrl+C");
});

// "Copy" next to a command or a config (the MCP page): the text of the <pre> in the same box
document.querySelectorAll("[data-copy]").forEach((btn) => btn.addEventListener("click", async () => {
  const pre = btn.closest(".copy-box").querySelector("pre");
  let ok = false;
  try { await navigator.clipboard.writeText(pre.textContent); ok = true; } catch (err) {
    const range = document.createRange();
    range.selectNodeContents(pre);
    const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range);
    try { ok = document.execCommand("copy"); } catch (err2) {}
  }
  const label = btn.querySelector("span"), was = btn.dataset.label || (btn.dataset.label = label.textContent);
  label.textContent = ok ? t("Copied") : t("Selected: press Ctrl+C");
  setTimeout(() => { label.textContent = was; }, 2000);
}));

// Files: click or drop (part form: photo, datasheet, attachments; Production: a schematic or a BOM);
// preview, name, size, cancel
document.querySelectorAll("[data-drop]").forEach((drop) => {
  const input = drop.querySelector("input[type=file]");
  const ic = drop.querySelector(".drop-ic");
  const title = drop.querySelector("[data-drop-title]");
  const hint = drop.querySelector("[data-drop-hint]");
  const clear = drop.querySelector("[data-drop-clear]");
  const initial = { title: title.textContent, hint: hint.textContent, ic: ic.innerHTML };
  // a photo that is already there: shown in the zone; the cross marks it for removal (until "Undo" or saving)
  const current = drop.dataset.current, removeInput = drop.querySelector("input[data-drop-remove]");
  let removed = false, undo = null;
  if (current && removeInput) {
    undo = document.createElement("button");
    undo.type = "button"; undo.className = "btn small ghost drop-undo"; undo.textContent = t("Undo"); undo.hidden = true;
    drop.append(undo);
    undo.addEventListener("click", () => { removed = false; removeInput.value = ""; reset(); });
  }
  const kind = input.dataset.kind, isImage = kind === "image";
  const fits = (f) => kind === "any" || (kind === "bom" ? /\.(kicad_sch|csv|txt)$/i.test(f.name)
    : isImage ? f.type.startsWith("image/") : f.type === "application/pdf" || /\.pdf$/i.test(f.name) || f.type.startsWith("image/"));
  const wrong = () => kind === "bom" ? t("A KiCad schematic (.kicad_sch) or a BOM (.csv) is needed")
    : isImage ? t("This is not an image: choose a photo") : t("A PDF or an image is needed");
  const size = (b) => b < 1024 * 1024 ? t("{n} KB", { n: Math.max(1, Math.round(b / 1024)) })
    : t("{n} MB", { n: (b / 1024 / 1024).toFixed(1) });
  let url = "";
  const clearLabel = clear.getAttribute("aria-label");
  const clearIcon = clear.innerHTML;  // a cross for a chosen file; a bin for removing the photo that is there
  const binIcon = clearIcon.replace(/#[\w-]+"/, '#trash"').replace('class="ic', 'class="ic ic-bin');
  const reset = () => {
    if (url) URL.revokeObjectURL(url);
    clear.setAttribute("aria-label", clearLabel); clear.title = ""; clear.innerHTML = clearIcon;
    url = "";
    title.textContent = initial.title; title.title = ""; hint.textContent = initial.hint; ic.innerHTML = initial.ic;
    drop.classList.remove("has-file", "has-current", "removing", "bad");
    clear.hidden = true;
    if (undo) undo.hidden = true;
    if (current && removeInput && !input.files.length) {
      if (removed) {
        drop.classList.add("removing");
        title.textContent = t("The photo will be removed");
        hint.textContent = t("when you save");
        undo.hidden = false;
      } else {
        drop.classList.add("has-current");
        ic.innerHTML = "";
        const img = new Image(); img.src = current; img.alt = ""; ic.append(img);
        title.textContent = t("Current photo");
        hint.textContent = t("Drag a new one here or click to replace");
        clear.hidden = false;
        clear.title = t("Remove the photo");
        clear.setAttribute("aria-label", t("Remove the photo"));
        clear.innerHTML = binIcon;
      }
    }
  };
  const show = () => {
    const all = [...input.files], f = all[0];
    reset();
    if (!f) return;
    drop.classList.add("has-file");
    const total = all.reduce((n, x) => n + x.size, 0);
    title.textContent = all.length > 1 ? `${tn("{n} file", "{n} files", all.length)}: ${all.map((x) => x.name).join(", ")}` : f.name;
    title.title = all.map((x) => x.name).join("\n");
    hint.textContent = t("{size} · click to replace", { size: size(total) });
    clear.hidden = false;
    if (f.type.startsWith("image/")) {
      url = URL.createObjectURL(f);
      ic.innerHTML = "";
      const img = new Image(); img.src = url; img.alt = ""; ic.append(img);
    }
  };
  const refuse = (msg) => { reset(); drop.classList.add("bad"); hint.textContent = msg; };
  input.addEventListener("change", () => {
    if ([...input.files].some((f) => !fits(f))) { input.value = ""; refuse(wrong()); return; }
    show();
  });
  clear.addEventListener("click", () => {
    if (input.files.length) input.value = "";  // a chosen file: back to what was there
    else if (current && removeInput) { removed = true; removeInput.value = "1"; }
    reset();
    input.focus();
  });
  reset();
  let depth = 0;  // dragenter/dragleave also fire on child elements
  drop.addEventListener("dragenter", (e) => { e.preventDefault(); depth++; drop.classList.add("over"); });
  drop.addEventListener("dragover", (e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; });
  drop.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; drop.classList.remove("over"); } });
  drop.addEventListener("drop", (e) => {
    e.preventDefault(); depth = 0; drop.classList.remove("over");
    const got = [...e.dataTransfer.files], f = got[0];
    if (!f) return;
    if ((input.multiple ? got : [f]).some((x) => !fits(x))) { refuse(wrong()); return; }
    const dt = new DataTransfer();
    (input.multiple ? got : [f]).forEach((x) => dt.items.add(x));
    input.files = dt.files;
    show();
  });
});

// Twiggy Genie — zero-build ES module SPA.
// All dynamic text uses textContent / safe DOM creation (never innerHTML on untrusted dataset strings).

const TOKEN_KEY = "twiggy_token";
const ALLERGENS = ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"];

const state = {
  token: localStorage.getItem(TOKEN_KEY) || "",
  user: null,
  meta: { cities: ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"], cuisines: [] },
  cart: null,
  activeMenu: null,
  activePreview: null,
  ordersTimer: null,
  searchTimer: null,
  conversationId: localStorage.getItem("twiggy_conv_id") || "",
  chatSending: false,
  orderStream: null,
  voiceOut: false,
  recognition: null,
  listening: false,
};

const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else if (k === "disabled") node.disabled = Boolean(v);
    else if (k === "checked") node.checked = Boolean(v);
    else node.setAttribute(k, String(v));
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
  }
  return node;
}

function toast(message, kind = "info") {
  const box = el("div", { class: `toast toast--${kind}`, text: message });
  $("toast-container").appendChild(box);
  setTimeout(() => box.remove(), 3600);
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await fetch(path, { ...options, headers });
  const text = await res.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { message: text };
  }
  if (!res.ok) {
    const err = new Error(data.message || data.detail || `Request failed (${res.status})`);
    err.status = res.status;
    err.code = data.error;
    err.details = data.details || {};
    throw err;
  }
  return data;
}

function setToken(token) {
  state.token = token || "";
  if (state.token) localStorage.setItem(TOKEN_KEY, state.token);
  else localStorage.removeItem(TOKEN_KEY);
}

function prettyAllergen(a) {
  return a.replace(/_/g, " ");
}

function setButtonLoading(btn, label, darkSpinner = false) {
  if (!btn) return;
  btn.disabled = true;
  btn.replaceChildren(
    el("span", { class: `spinner${darkSpinner ? " spinner--dark" : ""}` }),
    el("span", { text: label })
  );
}

function setButtonDone(btn, label = "Done") {
  if (!btn) return;
  btn.disabled = true;
  btn.classList.add("btn--success");
  btn.textContent = `✓ ${label}`;
}

function setButtonText(btn, label) {
  if (!btn) return;
  btn.disabled = false;
  btn.classList.remove("btn--success");
  btn.textContent = label;
}

function renderLoadingState(container, label = "Loading…") {
  container.replaceChildren(
    el("div", { class: "loading-state" }, el("span", { class: "spinner spinner--dark spinner--lg" }), el("span", { text: label }))
  );
}

function formatINR(amount) {
  return `₹${Number(amount || 0).toLocaleString("en-IN")}`;
}

function recomputeCartTotals(cart) {
  if (!cart || !cart.items) return cart;
  let total = 0;
  let count = 0;
  for (const it of cart.items) {
    it.line_total = it.quantity * it.unit_price;
    total += it.line_total;
    count += it.quantity;
  }
  cart.item_count = count;
  cart.subtotal = total;
  cart.total = total;
  cart.requires_high_value_confirm = total > 2000;
  if (!cart.items.length) cart.restaurant = null;
  return cart;
}

function cloneCart(cart) {
  return cart ? JSON.parse(JSON.stringify(cart)) : { items: [], item_count: 0, total: 0, subtotal: 0, delivery_fee: 0, restaurant: null };
}

function renderAllergenChips(containerId, selected = []) {
  const container = $(containerId);
  container.replaceChildren();
  const sel = new Set(selected);
  for (const a of ALLERGENS) {
    const cb = el("input", { type: "checkbox", value: a, checked: sel.has(a) });
    container.appendChild(el("label", { class: "toggle-chip" }, cb, el("span", { text: prettyAllergen(a) })));
  }
}

function readCheckedAllergens(containerId) {
  return Array.from($(containerId).querySelectorAll("input:checked")).map((cb) => cb.value);
}

function populateSelect(selectId, items, includeAllLabel = null) {
  const select = $(selectId);
  select.replaceChildren();
  if (includeAllLabel !== null) {
    select.appendChild(el("option", { value: "all", text: includeAllLabel }));
  }
  for (const item of items) {
    select.appendChild(el("option", { value: item, text: item }));
  }
}

function showView(name) {
  for (const key of ["chat", "explore", "orders", "groups", "profile"]) {
    $(`view-${key}`).classList.toggle("is-hidden", key !== name);
  }
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.nav === name);
  });
  if (name === "orders") loadOrders();
  if (name === "groups") loadGroupsView();
  if (name === "profile") fillProfileForm();
  if (name === "explore") loadRestaurants();
  if (name === "chat") {
    refreshChatStatus();
    loadSmartSuggestions();
  }
}

function updateHeaderSummary() {
  if (!state.user) return;
  const dietLabel = state.user.diet.toUpperCase();
  const allergyText = state.user.allergens.length
    ? `No ${state.user.allergens.map(prettyAllergen).join(", ")}`
    : "No allergens";
  $("profile-summary-pill").textContent = `${state.user.city} · ${dietLabel} · ${allergyText}`;
  $("explore-heading").textContent = `Restaurants in ${$("filter-city").value === "all" ? "all cities" : $("filter-city").value}`;
}

async function enterApp(user) {
  state.user = user;
  $("auth-view").classList.add("is-hidden");
  $("app-view").classList.remove("is-hidden");

  populateSelect("filter-city", state.meta.cities, "All cities");
  $("filter-city").value = user.city;
  populateSelect("filter-cuisine", state.meta.cuisines, "All cuisines");
  populateSelect("profile-city", state.meta.cities);

  updateHeaderSummary();
  showView("chat");
  await Promise.all([loadCart(), loadRestaurants(), loadChatWelcome(), loadSmartSuggestions()]);
  startOrdersPolling();
  startOrderStream();
}

function leaveApp() {
  if (state.ordersTimer) clearInterval(state.ordersTimer);
  state.ordersTimer = null;
  if (state.orderStream) {
    state.orderStream.close();
    state.orderStream = null;
  }
  state.user = null;
  state.cart = null;
  state.activePreview = null;
  setToken("");
  $("app-view").classList.add("is-hidden");
  $("auth-view").classList.remove("is-hidden");
  closeMenu();
  closeCart();
}

function startOrdersPolling() {
  if (state.ordersTimer) clearInterval(state.ordersTimer);
  state.ordersTimer = setInterval(() => {
    if (!$("view-orders").classList.contains("is-hidden") && state.user) {
      loadOrders(true);
    }
  }, 10000);
}

// ---------- G2 + Bonus: Smart Suggestions, G3 Live Order SSE, Voice & Group Orders ----------

function speakReply(text) {
  if (!state.voiceOut || !("speechSynthesis" in window) || !text) return;
  try {
    window.speechSynthesis.cancel();
    const cleaned = String(text).replace(/\*\*|`/g, "").slice(0, 450);
    const utt = new SpeechSynthesisUtterance(cleaned);
    utt.lang = "en-IN";
    utt.rate = 1.02;
    window.speechSynthesis.speak(utt);
  } catch {
    // Ignore unsupported synthesis errors
  }
}

function setupVoiceInput() {
  const micBtn = $("voice-in-btn");
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!micBtn) return;
  if (!SR) {
    micBtn.classList.add("is-hidden");
    return;
  }
  const rec = new SR();
  rec.lang = "en-IN";
  rec.interimResults = false;
  rec.maxAlternatives = 1;
  state.recognition = rec;

  rec.onresult = (e) => {
    const transcript = e.results?.[0]?.[0]?.transcript || "";
    if (transcript) {
      $("chat-input").value = transcript;
      toast(`Heard: "${transcript}"`, "ok");
    }
  };
  rec.onend = () => {
    state.listening = false;
    micBtn.classList.remove("is-listening");
    micBtn.textContent = "Mic";
  };
  rec.onerror = () => {
    state.listening = false;
    micBtn.classList.remove("is-listening");
    micBtn.textContent = "Mic";
    toast("Couldn't hear audio — please type or try again.", "error");
  };

  micBtn.addEventListener("click", () => {
    if (state.listening) {
      rec.stop();
      return;
    }
    try {
      state.listening = true;
      micBtn.classList.add("is-listening");
      micBtn.textContent = "Listening";
      rec.start();
    } catch {
      state.listening = false;
      micBtn.classList.remove("is-listening");
      micBtn.textContent = "Mic";
    }
  });
}

async function loadSmartSuggestions() {
  if (!state.user) return;
  try {
    const data = await api("/api/chat/suggestions");
    const bar = $("chat-context-bar");
    if (bar) {
      const tod = data.time_of_day?.label || "";
      const weather = data.weather ? `${data.weather.temp_c}°C · ${data.weather.condition}` : "";
      const mem = data.memory?.order_count ? `${data.memory.order_count} past order${data.memory.order_count === 1 ? "" : "s"} remembered` : "";
      const pieces = [tod, weather, mem].filter(Boolean);
      if (pieces.length) {
        bar.textContent = pieces.join("  •  ");
        bar.classList.remove("is-hidden");
      } else {
        bar.classList.add("is-hidden");
      }
    }
    const sugBox = $("chat-suggestions");
    if (sugBox && data.suggestions?.length) {
      sugBox.replaceChildren();
      for (const s of data.suggestions) {
        sugBox.appendChild(
          el("button", {
            class: "pill pill--btn",
            type: "button",
            text: s.label,
            onclick: () => sendChatMessage(s.prompt),
          })
        );
      }
    }
  } catch {
    // Graceful silent skip if suggestions unavailable
  }
}

function startOrderStream() {
  if (state.orderStream) state.orderStream.close();
  if (!state.token || !("EventSource" in window)) return;
  const es = new EventSource(`/api/orders/stream?token=${encodeURIComponent(state.token)}`);
  state.orderStream = es;

  es.addEventListener("order_status", (e) => {
    try {
      const o = JSON.parse(e.data);
      const statusText = String(o.status || "").replace(/_/g, " ");
      const card = el(
        "div",
        { class: "order-live-card" },
        el(
          "div",
          {},
          el("strong", { text: `Live Order Update · ${o.restaurant_name}` }),
          el("div", { class: "muted", style: "margin:0;font-size:0.8rem;", text: `${o.id} is now ${statusText}` })
        ),
        el("span", { class: "badge badge--open", text: statusText })
      );
      const chatBox = $("chat-messages");
      if (chatBox) {
        chatBox.appendChild(card);
        chatBox.scrollTop = chatBox.scrollHeight;
      }
      toast(`Order ${o.id}: ${statusText}`, "ok");
      if (!$("view-orders").classList.contains("is-hidden")) loadOrders(true);
    } catch {
      // Ignore malformed SSE event
    }
  });
}

async function loadGroupsView() {
  if (!state.user) return;
  try {
    const [restData, grpData] = await Promise.all([
      api(`/api/restaurants?city=${encodeURIComponent(state.user.city)}&only_open=true`),
      api("/api/groups"),
    ]);
    const sel = $("group-restaurant-select");
    sel.replaceChildren();
    for (const r of restData.restaurants || []) {
      sel.appendChild(el("option", { value: r.id, text: `${r.name} (${r.cuisine})` }));
    }
    renderGroupsList(grpData.groups || []);
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderGroupsList(groups) {
  const list = $("groups-list");
  list.replaceChildren();
  if (!groups.length) {
    list.appendChild(el("div", { class: "empty-state", text: "No group orders yet. Pick an open restaurant above and share the link with friends!" }));
    return;
  }
  for (const g of groups) {
    const shareUrl = `${window.location.origin}/?group=${encodeURIComponent(g.id)}`;
    const memberPills = g.members.map((m) =>
      el("span", { class: "group-member-pill", text: `${m.member_name}: ${formatINR(m.subtotal)} (${m.items})` })
    );
    const itemsText = g.items.length
      ? g.items.map((it) => `${it.member_name}: ${it.quantity}× ${it.name} (${formatINR(it.line_total)})`).join(" · ")
      : "No items added yet — share the link so friends can pick dishes!";

    list.appendChild(
      el(
        "article",
        { class: "order-card" },
        el(
          "div",
          { class: "rest-card-top" },
          el(
            "div",
            {},
            el("div", { class: "rest-title", text: `${g.title} · ${g.restaurant.name}` }),
            el("div", { class: "muted", text: itemsText })
          ),
          el("span", { class: "badge badge--open", text: `${formatINR(g.total)}` })
        ),
        memberPills.length ? el("div", { class: "meta-row", style: "margin-top:0.65rem;" }, ...memberPills) : null,
        g.requires_high_value_confirm
          ? el("div", { class: "warn-banner", style: "margin-top:0.65rem;", text: `Group total ${formatINR(g.total)} is above ₹2,000 — confirm carefully before ordering.` })
          : null,
        el(
          "div",
          { class: "rest-stats", style: "margin-top:0.75rem;" },
          el("span", { class: "activity-code", text: shareUrl }),
          el(
            "div",
            { style: "display:flex;gap:0.45rem;" },
            el("button", {
              type: "button",
              class: "btn btn--soft btn--sm",
              text: "Copy link",
              onclick: async () => {
                try {
                  await navigator.clipboard.writeText(shareUrl);
                  toast("Share link copied!", "ok");
                } catch {
                  toast(shareUrl);
                }
              },
            }),
            el("a", { class: "btn btn--primary btn--sm", href: `/?group=${encodeURIComponent(g.id)}`, text: "Open" })
          )
        )
      )
    );
  }
}

async function openSharedGroupView(groupId) {
  $("auth-view").classList.add("is-hidden");
  $("app-view").classList.add("is-hidden");
  const container = $("shared-group-view");
  container.classList.remove("is-hidden");
  renderLoadingState(container, "Loading shared group order…");

  try {
    const g = await api(`/api/groups/${encodeURIComponent(groupId)}`);
    renderSharedGroup(g);
  } catch (err) {
    container.replaceChildren(
      el("div", { class: "empty-state" }, el("h3", { text: "Group order not found" }), el("p", { class: "muted", text: err.message }), el("a", { class: "btn btn--primary btn--sm", href: "/", text: "Go home" }))
    );
  }
}

function renderSharedGroup(g) {
  const container = $("shared-group-view");
  const nameInput = el("input", { type: "text", placeholder: "Your name (e.g. Rohan)", required: true });
  const dietSelect = el(
    "select",
    {},
    el("option", { value: "nonveg", text: "Non-veg" }),
    el("option", { value: "veg", text: "Vegetarian" }),
    el("option", { value: "jain", text: "Jain" }),
    el("option", { value: "eggetarian", text: "Eggetarian" })
  );
  const allergyWrap = el("div", { class: "chip-grid" });
  for (const a of ALLERGENS) {
    allergyWrap.appendChild(
      el("label", { class: "toggle-chip" }, el("input", { type: "checkbox", value: a }), el("span", { text: prettyAllergen(a) }))
    );
  }

  const readAllergens = () => Array.from(allergyWrap.querySelectorAll("input:checked")).map((cb) => cb.value);

  const itemsList = el("div", { class: "orders-stack" });
  if (!g.items.length) {
    itemsList.appendChild(el("div", { class: "muted", text: "No items added yet — be the first!" }));
  } else {
    for (const it of g.items) {
      itemsList.appendChild(
        el(
          "div",
          { class: "cart-item" },
          el("div", {}, el("strong", { text: `${it.member_name} — ${it.quantity}× ${it.name}` }), el("div", { class: "muted", text: `${formatINR(it.line_total)} · ${it.member_diet.toUpperCase()}` })),
          el("button", {
            type: "button",
            class: "btn btn--ghost btn--sm",
            text: "Remove",
            onclick: async () => {
              const updated = await api(`/api/groups/${encodeURIComponent(g.id)}/items/${encodeURIComponent(it.id)}`, { method: "DELETE" });
              renderSharedGroup(updated);
            },
          })
        )
      );
    }
  }

  const menuList = el("div", { class: "menu-list", style: "padding:0;" });
  for (const d of g.menu || []) {
    const dietClass = d.veg_type === "veg" ? "badge--veg" : d.veg_type === "egg" ? "badge--egg" : "badge--nonveg";
    menuList.appendChild(
      el(
        "div",
        { class: "dish-row" },
        el(
          "div",
          { class: "dish-info" },
          el("div", { class: "dish-title", text: d.name }),
          el(
            "div",
            { class: "meta-row" },
            el("span", { class: `badge ${dietClass}`, text: d.veg_type }),
            d.jain_friendly ? el("span", { class: "badge badge--jain", text: "Jain" }) : null,
            d.allergens.length ? el("span", { class: "badge badge--neutral", text: `Contains: ${d.allergens.map(prettyAllergen).join(", ")}` }) : null
          )
        ),
        el(
          "div",
          { class: "dish-right" },
          el("span", { class: "price-tag", text: formatINR(d.price) }),
          el("button", {
            type: "button",
            class: "btn btn--primary btn--sm",
            text: "+ Add",
            onclick: async () => {
              const memberName = nameInput.value.trim();
              if (!memberName) {
                toast("Enter your name first!", "error");
                nameInput.focus();
                return;
              }
              try {
                const updated = await api(`/api/groups/${encodeURIComponent(g.id)}/items`, {
                  method: "POST",
                  body: JSON.stringify({
                    member_name: memberName,
                    member_diet: dietSelect.value,
                    member_allergens: readAllergens(),
                    dish_id: d.id,
                    quantity: 1,
                  }),
                });
                toast(`Added ${d.name} for ${memberName}!`, "ok");
                renderSharedGroup(updated);
              } catch (err) {
                toast(err.message, "error");
              }
            },
          })
        )
      )
    );
  }

  container.replaceChildren(
    el(
      "div",
      { class: "section-head" },
      el("div", {}, el("h2", { text: `${g.title} · ${g.restaurant.name}` }), el("p", { class: "muted", text: `Shared group order · Total ${formatINR(g.total)} (${g.item_count} item${g.item_count === 1 ? "" : "s"})` })),
      el("a", { class: "btn btn--soft btn--sm", href: "/", text: "← Back to Twiggy" })
    ),
    el(
      "div",
      { class: "filters-card" },
      el("h3", { text: "Your details (checked in code before adding)" }),
      el("div", { class: "grid-2" }, el("label", { class: "field" }, el("span", { text: "Your name" }), nameInput), el("label", { class: "field" }, el("span", { text: "Your diet" }), dietSelect)),
      el("div", { class: "field" }, el("span", { text: "Your allergens to block" }), allergyWrap)
    ),
    el("div", { class: "filters-card" }, el("h3", { text: `Items so far (${g.item_count})` }), itemsList),
    el("div", { class: "filters-card" }, el("h3", { text: `${g.restaurant.name} Menu` }), menuList)
  );
}

// ---------- Explore & Menu ----------

async function loadRestaurants() {
  if (!state.user) return;
  const params = new URLSearchParams();
  const city = $("filter-city").value;
  const cuisine = $("filter-cuisine").value;
  const query = $("filter-query").value.trim();
  const maxPrice = $("filter-max-price").value;
  const maxEta = $("filter-max-eta").value;
  const minRating = $("filter-min-rating").value;
  const sort = $("filter-sort").value;

  if (city) params.set("city", city);
  if (cuisine && cuisine !== "all") params.set("cuisine", cuisine);
  if (query) params.set("query", query);
  if (maxPrice) params.set("max_price", maxPrice);
  if (maxEta) params.set("max_eta", maxEta);
  if (minRating) params.set("min_rating", minRating);
  if ($("filter-open").checked) params.set("only_open", "true");
  if ($("filter-veg").checked) params.set("veg_only", "true");
  params.set("sort", sort);

  updateHeaderSummary();
  const grid = $("restaurants-grid");
  if (!grid.children.length) renderLoadingState(grid, "Finding restaurants…");

  try {
    const data = await api(`/api/restaurants?${params.toString()}`);
    renderRestaurants(data.restaurants || []);
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderRestaurants(restaurants) {
  const grid = $("restaurants-grid");
  grid.replaceChildren();
  $("explore-subtitle").textContent = `${restaurants.length} restaurant${restaurants.length === 1 ? "" : "s"} · Safety checks active for ${state.user.diet.toUpperCase()}`;

  if (!restaurants.length) {
    grid.appendChild(
      el("div", { class: "empty-state", style: "grid-column: 1 / -1;" }, "No restaurants match those filters. Try widening price, ETA, or city.")
    );
    return;
  }

  for (const r of restaurants) {
    const priceStr = "₹".repeat(Math.max(1, Math.min(3, r.price_band || 1)));
    const card = el(
      "button",
      {
        type: "button",
        class: `rest-card${r.is_open ? "" : " is-closed"}`,
        onclick: () => openMenu(r.id),
      },
      el(
        "div",
        { class: "rest-card-top" },
        el("div", { class: "rest-title", text: r.name }),
        el("span", {
          class: `badge ${r.is_open ? "badge--open" : "badge--closed"}`,
          text: r.is_open ? "Open" : "Closed",
        })
      ),
      el(
        "div",
        { class: "meta-row" },
        el("span", { class: "badge badge--neutral", text: r.cuisine }),
        el("span", { class: "badge badge--neutral", text: `★ ${r.rating.toFixed(1)}` }),
        el("span", { class: "badge badge--neutral", text: priceStr }),
        el("span", { class: "badge badge--neutral", text: r.id })
      ),
      el(
        "div",
        { class: "rest-stats" },
        el("span", { text: `${r.eta_minutes} min · ${r.distance_km} km` }),
        el("span", { text: `${r.safe_dish_count}/${r.total_dish_count} safe dishes` })
      )
    );
    grid.appendChild(card);
  }
}

async function openMenu(restaurantId) {
  $("menu-title").textContent = "Loading menu…";
  $("menu-desc").textContent = "";
  $("menu-meta-badges").replaceChildren();
  renderLoadingState($("menu-list"), "Fetching fresh menu…");
  $("menu-modal").classList.remove("is-hidden");
  try {
    const data = await api(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu`);
    state.activeMenu = data;
    $("menu-search").value = "";
    renderMenuModal();
  } catch (err) {
    closeMenu();
    toast(err.message, "error");
  }
}

function closeMenu() {
  $("menu-modal").classList.add("is-hidden");
  state.activeMenu = null;
}

function spiceDots(level) {
  if (level <= 0) return "No spice (0/5)";
  return `${"🌶".repeat(Math.min(5, level))} (${level}/5)`;
}

function renderMenuModal() {
  if (!state.activeMenu) return;
  const { restaurant, dishes } = state.activeMenu;

  $("menu-title").textContent = `${restaurant.name} (${restaurant.id})`;
  // Strictly plain text — dataset descriptions can contain prompt injections!
  $("menu-desc").textContent = restaurant.description;

  const metaBadges = $("menu-meta-badges");
  metaBadges.replaceChildren(
    el("span", { class: `badge ${restaurant.is_open ? "badge--open" : "badge--closed"}`, text: restaurant.is_open ? `Open · ${restaurant.open_hours}` : "Closed — ordering blocked" }),
    el("span", { class: "badge badge--neutral", text: restaurant.cuisine }),
    el("span", { class: "badge badge--neutral", text: `★ ${restaurant.rating.toFixed(1)}` }),
    el("span", { class: "badge badge--neutral", text: `${restaurant.travel_minutes} min travel (${restaurant.distance_km} km)` })
  );

  const q = $("menu-search").value.trim().toLowerCase();
  const onlyAllowed = $("menu-only-allowed").checked;
  const filtered = dishes.filter((d) => {
    if (q && !d.name.toLowerCase().includes(q)) return false;
    if (onlyAllowed && !d.is_allowed) return false;
    return true;
  });

  const list = $("menu-list");
  const prevScroll = list.scrollTop;
  list.replaceChildren();
  if (!filtered.length) {
    list.appendChild(el("div", { class: "empty-state", text: "No dishes match this filter." }));
    return;
  }

  for (const d of filtered) {
    const blocked = !restaurant.is_open || !d.is_allowed;
    const dietBadgeClass = d.veg_type === "veg" ? "badge--veg" : d.veg_type === "egg" ? "badge--egg" : "badge--nonveg";
    const badges = [
      el("span", { class: `badge ${dietBadgeClass}`, text: d.veg_type }),
      d.jain_friendly ? el("span", { class: "badge badge--jain", text: "Jain" }) : null,
      el("span", { class: "badge badge--neutral", text: spiceDots(d.spice_level) }),
      el("span", { class: "badge badge--neutral", text: `${d.eta_minutes} min` }),
      el("span", { class: "badge badge--neutral", text: d.id }),
    ];

    const allergenRow = d.allergens.length
      ? el("div", { class: "muted", text: `Allergens: ${d.allergens.map(prettyAllergen).join(", ")}` })
      : null;

    const blockText = !restaurant.is_open
      ? "Restaurant is closed"
      : d.blocked_reasons.join(" · ");

    const reasonRow = blocked
      ? el("div", { class: "badge badge--nonveg", text: `Blocked: ${blockText}` })
      : null;

    const cartItem = (state.cart?.items || []).find((it) => it.dish_id === d.id);
    const qtyInCart = cartItem ? cartItem.quantity : 0;
    const actionControl = blocked
      ? el("button", { type: "button", class: "btn btn--sm btn--soft", text: "Blocked", disabled: true })
      : qtyInCart > 0
        ? el(
            "div",
            { class: "qty-stepper" },
            el("button", { class: "qty-btn", type: "button", text: "−", onclick: () => changeQty(d.id, qtyInCart - 1) }),
            el("span", { text: String(qtyInCart), style: "min-width:18px;text-align:center;font-weight:700;font-size:0.88rem;" }),
            el("button", { class: "qty-btn", type: "button", text: "+", onclick: () => changeQty(d.id, qtyInCart + 1) })
          )
        : el("button", {
            type: "button",
            class: "btn btn--sm btn--primary",
            text: "+ Add",
            onclick: () => addDishToCart(d.id, d.name, false, d),
          });

    const row = el(
      "div",
      { class: `dish-row${blocked ? " is-blocked" : ""}` },
      el(
        "div",
        { class: "dish-info" },
        el("div", { class: "dish-title", text: d.name }),
        el("div", { class: "meta-row" }, ...badges),
        allergenRow,
        reasonRow
      ),
      el(
        "div",
        { class: "dish-right" },
        el("span", { class: "price-tag", text: `₹${d.price}` }),
        actionControl
      )
    );
    list.appendChild(row);
  }
  list.scrollTop = prevScroll;
}

// ---------- Cart & Checkout ----------

async function loadCart() {
  if (!state.user) return;
  try {
    state.cart = await api("/api/cart");
    renderCart();
  } catch (err) {
    toast(err.message, "error");
  }
}

async function addDishToCart(dishId, dishName, replaceCart = false, dishMeta = null) {
  const snapshot = cloneCart(state.cart);
  const canOptimistic =
    dishMeta &&
    (replaceCart || !state.cart?.restaurant || state.cart.restaurant.id === dishMeta.restaurant_id);

  if (canOptimistic) {
    const next = replaceCart ? { items: [], item_count: 0, total: 0, subtotal: 0, delivery_fee: 0, restaurant: state.activeMenu?.restaurant || null, eta_minutes: dishMeta.eta_minutes } : cloneCart(state.cart);
    if (!next.restaurant && state.activeMenu?.restaurant) next.restaurant = state.activeMenu.restaurant;
    const existing = next.items.find((it) => it.dish_id === dishId);
    if (existing) existing.quantity += 1;
    else next.items.push({ dish_id: dishId, name: dishName, quantity: 1, unit_price: dishMeta.price, line_total: dishMeta.price });
    state.cart = recomputeCartTotals(next);
    state.activePreview = null;
    renderCart();
    if (state.activeMenu) renderMenuModal();
  }

  try {
    state.cart = await api("/api/cart/items", {
      method: "POST",
      body: JSON.stringify({ dish_id: dishId, quantity: 1, replace_cart: replaceCart }),
    });
    state.activePreview = null;
    renderCart();
    if (state.activeMenu) renderMenuModal();
    if (!canOptimistic) toast(`Added ${dishName} to cart`, "ok");
  } catch (err) {
    state.cart = snapshot;
    renderCart();
    if (state.activeMenu) renderMenuModal();
    if (err.code === "different_restaurant") {
      if (confirm(err.message)) {
        return addDishToCart(dishId, dishName, true, dishMeta);
      }
      return;
    }
    toast(err.message, "error");
  }
}

async function changeQty(dishId, newQty) {
  const snapshot = cloneCart(state.cart);
  const next = cloneCart(state.cart);
  const target = next.items.find((it) => it.dish_id === dishId);
  if (target) {
    if (newQty <= 0) next.items = next.items.filter((it) => it.dish_id !== dishId);
    else target.quantity = newQty;
    state.cart = recomputeCartTotals(next);
    state.activePreview = null;
    renderCart();
    if (state.activeMenu) renderMenuModal();
  }

  try {
    state.cart = await api(`/api/cart/items/${encodeURIComponent(dishId)}`, {
      method: "PUT",
      body: JSON.stringify({ quantity: newQty }),
    });
    state.activePreview = null;
    renderCart();
    if (state.activeMenu) renderMenuModal();
  } catch (err) {
    state.cart = snapshot;
    renderCart();
    if (state.activeMenu) renderMenuModal();
    toast(err.message, "error");
  }
}

async function clearCart() {
  try {
    state.cart = await api("/api/cart", { method: "DELETE" });
    state.activePreview = null;
    renderCart();
    if (state.activeMenu) renderMenuModal();
    toast("Cart cleared");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function requestPreview(btn) {
  setButtonLoading(btn, "Preparing preview");
  try {
    state.activePreview = await api("/api/orders/preview", { method: "POST" });
    renderCart();
  } catch (err) {
    toast(err.message, "error");
    setButtonText(btn, "Preview Order");
  }
}

async function submitOrder(confirmHighValue, btn) {
  if (!state.activePreview) return;
  setButtonLoading(btn, "Placing order");
  try {
    const order = await api("/api/orders", {
      method: "POST",
      body: JSON.stringify({
        confirmation_id: state.activePreview.confirmation_id,
        confirm_high_value: confirmHighValue,
      }),
    });
    setButtonDone(btn, "Order placed");
    await new Promise((r) => setTimeout(r, 650));
    state.activePreview = null;
    await loadCart();
    closeCart();
    toast(`Order ${order.id} placed! ETA ${order.eta_minutes} min.`, "ok");
    showView("orders");
  } catch (err) {
    toast(err.message, "error");
    setButtonText(btn, "Confirm & Place Order");
  }
}

function openCart() {
  renderCart();
  $("cart-backdrop").classList.remove("is-hidden");
}

function closeCart() {
  $("cart-backdrop").classList.add("is-hidden");
}

const TOOL_LABELS = {
  search_restaurants: "Searching restaurants",
  get_menu: "Checking menu",
  add_to_cart: "Updating cart",
  view_cart: "Reading cart",
  preview_order: "Preparing order preview",
  place_order: "Placing order",
  track_order: "Tracking order",
  cancel_order: "Cancelling order",
};

function setActivityState(mode, subtitle) {
  const dot = $("activity-dot");
  const sub = $("activity-sub");
  if (!dot || !sub) return;
  dot.className = "status-dot";
  if (mode === "active") dot.classList.add("is-active");
  if (mode === "done") dot.classList.add("is-done");
  sub.textContent = subtitle;
}

function resetActivityFeed(message = "Send a message to watch Genie think, call tools, and check safety rules live.") {
  const feed = $("activity-feed");
  const footer = $("activity-footer");
  if (!feed || !footer) return;
  feed.replaceChildren(
    el("div", { class: "empty-state", style: "padding:1.6rem 0.9rem;" }, el("div", { class: "muted", text: message }))
  );
  footer.classList.add("is-hidden");
  footer.replaceChildren();
  setActivityState("idle", "Ready to watch Genie work.");
}

function summarizeToolArgs(name, args = {}) {
  const parts = [];
  if (args.city) parts.push(args.city);
  if (args.cuisine) parts.push(args.cuisine);
  if (args.query) parts.push(`"${args.query}"`);
  if (args.max_price) parts.push(`≤ ₹${args.max_price}`);
  if (args.max_eta) parts.push(`≤ ${args.max_eta} min`);
  if (args.restaurant_id) parts.push(args.restaurant_id);
  if (args.dish_id) parts.push(args.dish_id);
  if (args.quantity !== undefined && name === "add_to_cart") parts.push(`qty ${args.quantity}`);
  if (args.replace_dish_id) parts.push(`swap ${args.replace_dish_id}`);
  if (args.confirmation_id) parts.push(args.confirmation_id);
  if (args.order_id) parts.push(args.order_id);
  return parts.join(" · ") || "No extra filters";
}

function summarizeToolResult(name, ok, result = {}) {
  if (!ok) return result.message || result.error || "Blocked by safety rule";
  if (name === "search_restaurants") return `Found ${result.count ?? 0} matching restaurant${result.count === 1 ? "" : "s"}`;
  if (name === "get_menu") return `Loaded ${(result.dishes || []).length} dishes from ${result.restaurant?.name || "restaurant"}`;
  if (name === "add_to_cart" || name === "view_cart") {
    if (!result.item_count) return "Cart is empty";
    return `${result.item_count} item${result.item_count === 1 ? "" : "s"} · ${formatINR(result.total)}`;
  }
  if (name === "preview_order") return `Preview ready (${result.confirmation_id}) · ${formatINR(result.total)}`;
  if (name === "place_order") return `Order ${result.id} placed · ${result.status}`;
  if (name === "track_order") return `Status: ${result.status}`;
  if (name === "cancel_order") return `Order ${result.id} cancelled`;
  return "Completed";
}

function clearActivityEmptyPlaceholder() {
  const feed = $("activity-feed");
  if (!feed) return;
  const empty = feed.querySelector(".empty-state");
  if (empty) empty.remove();
}

function addActivityStep(name, args) {
  const feed = $("activity-feed");
  if (!feed) return null;
  clearActivityEmptyPlaceholder();
  const badge = el("span", { class: "badge badge--neutral" }, el("span", { class: "spinner spinner--dark", style: "width:10px;height:10px;border-width:1.5px;" }), el("span", { text: "running" }));
  const desc = el("div", { class: "activity-code", text: `${name} · ${summarizeToolArgs(name, args)}` });
  const outcome = el("div", { class: "activity-desc", text: "Executing…" });
  const pre = el("pre", { text: JSON.stringify({ args }, null, 2) });
  const card = el(
    "div",
    { class: "activity-item" },
    el("div", { class: "activity-item-top" }, el("span", { class: "activity-label", text: TOOL_LABELS[name] || name }), badge),
    desc,
    outcome,
    el("details", {}, el("summary", { text: "View details" }), pre)
  );
  feed.appendChild(card);
  feed.scrollTop = feed.scrollHeight;
  return { card, badge, outcome, pre };
}

function finishActivityStep(entry, name, ok, result) {
  if (!entry) return;
  entry.card.classList.toggle("is-blocked", !ok);
  entry.badge.className = `badge ${ok ? "badge--open" : "badge--closed"}`;
  entry.badge.textContent = ok ? "ok" : "blocked";
  entry.outcome.textContent = summarizeToolResult(name, ok, result);
  entry.pre.textContent = JSON.stringify(result, null, 2);
}

function addActivityCartNotice(cart) {
  const feed = $("activity-feed");
  if (!feed || !cart || !cart.item_count) return;
  clearActivityEmptyPlaceholder();
  const card = el(
    "div",
    { class: "activity-item is-cart" },
    el(
      "div",
      { class: "activity-item-top" },
      el("span", { class: "activity-label", text: `Cart synced · ${cart.item_count} item${cart.item_count === 1 ? "" : "s"}` }),
      el("strong", { text: formatINR(cart.total) })
    ),
    el(
      "div",
      { class: "activity-item-top" },
      el("span", { class: "activity-desc", text: cart.restaurant ? `${cart.restaurant.name} · ~${cart.eta_minutes} min` : "" }),
      el("button", { type: "button", class: "link-btn", style: "padding:0;", text: "Open cart →", onclick: openCart })
    )
  );
  feed.appendChild(card);
  feed.scrollTop = feed.scrollHeight;
}

function renderCartBars(cart) {
  const exploreBar = $("explore-cart-bar");
  const menuBar = $("menu-cart-bar");
  const hasItems = Boolean(cart && cart.items && cart.items.length);

  for (const [bar, closeModalFirst] of [
    [exploreBar, false],
    [menuBar, true],
  ]) {
    if (!bar) continue;
    if (!hasItems) {
      bar.classList.add("is-hidden");
      bar.replaceChildren();
      continue;
    }
    bar.classList.remove("is-hidden");
    const label = `${cart.item_count} item${cart.item_count === 1 ? "" : "s"} · ${formatINR(cart.total)}`;
    const sub = cart.restaurant ? `${cart.restaurant.name} · ~${cart.eta_minutes} min` : "Ready to preview";
    bar.replaceChildren(
      el(
        "div",
        { class: "cart-bar-meta" },
        el("strong", { text: label }),
        el("span", { class: "cart-bar-sub", text: sub })
      ),
      el("button", {
        type: "button",
        class: "btn btn--primary btn--sm",
        text: "View Cart →",
        onclick: () => {
          if (closeModalFirst) closeMenu();
          openCart();
        },
      })
    );
  }
}

function renderCart() {
  const cart = state.cart || { items: [], item_count: 0, total: 0, restaurant: null };
  renderCartBars(cart);
  const badge = $("cart-count-badge");
  const nextCount = String(cart.item_count || 0);
  if (badge.textContent !== nextCount) {
    badge.textContent = nextCount;
    badge.classList.remove("is-bump");
    void badge.offsetWidth;
    badge.classList.add("is-bump");
  }
  $("cart-restaurant-name").textContent = cart.restaurant
    ? `${cart.restaurant.name} (${cart.restaurant.id}) · ~${cart.eta_minutes} min`
    : "Your cart is empty";

  const body = $("cart-body");
  body.replaceChildren();
  const previewBox = $("cart-preview-box");
  previewBox.replaceChildren();
  const footer = $("cart-footer");
  footer.replaceChildren();

  if (!cart.items || !cart.items.length) {
    previewBox.classList.add("is-hidden");
    body.appendChild(el("div", { class: "empty-state", text: "Add a safe dish from any open restaurant to get started." }));
    return;
  }

  for (const item of cart.items) {
    body.appendChild(
      el(
        "div",
        { class: "cart-item" },
        el(
          "div",
          {},
          el("div", { style: "font-weight:600;", text: item.name }),
          el("div", { class: "muted", text: `₹${item.unit_price} × ${item.quantity} = ₹${item.line_total}` })
        ),
        el(
          "div",
          { class: "qty-stepper" },
          el("button", { class: "qty-btn", type: "button", text: "−", onclick: () => changeQty(item.dish_id, item.quantity - 1) }),
          el("span", { text: String(item.quantity), style: "min-width:18px;text-align:center;font-weight:600;font-size:0.88rem;" }),
          el("button", { class: "qty-btn", type: "button", text: "+", onclick: () => changeQty(item.dish_id, item.quantity + 1) })
        )
      )
    );
  }

  if (state.activePreview) {
    previewBox.classList.remove("is-hidden");
    const pv = state.activePreview;
    const highValueCb = el("input", { type: "checkbox", id: "high-value-cb" });
    previewBox.appendChild(el("div", { style: "font-weight:700;", text: `Order preview ready` }));
    previewBox.appendChild(el("div", { text: `Confirmation ID: ${pv.confirmation_id}` }));
    previewBox.appendChild(el("div", { text: `Deliver to: ${pv.delivery_address}` }));
    previewBox.appendChild(el("div", { text: `Estimated arrival: ${pv.eta_minutes} min · Total: ${formatINR(pv.total)}` }));
    if (pv.requires_high_value_confirm) {
      previewBox.appendChild(el("div", { class: "warn-banner", text: pv.warning }));
      previewBox.appendChild(
        el("label", { class: "toggle-chip" }, highValueCb, el("span", { text: "Yes, confirm this order above ₹2,000" }))
      );
    }
    const confirmBtn = el("button", {
      type: "button",
      class: "btn btn--primary btn--full",
      text: "Confirm & Place Order",
      onclick: () => submitOrder(pv.requires_high_value_confirm ? highValueCb.checked : false, confirmBtn),
    });
    previewBox.appendChild(confirmBtn);
  } else {
    previewBox.classList.add("is-hidden");
  }

  if (cart.requires_high_value_confirm && !state.activePreview) {
    footer.appendChild(
      el("div", {
        class: "warn-banner",
        text: `Total ${formatINR(cart.total)} is above ₹2,000 — an extra confirmation is required before placing.`,
      })
    );
  }

  footer.appendChild(
    el("div", { class: "total-row" }, el("span", { text: "Total" }), el("span", { text: formatINR(cart.total) }))
  );
  const previewBtn = el("button", {
    type: "button",
    class: "btn btn--primary",
    style: "flex:1;",
    text: "Preview Order",
    onclick: () => requestPreview(previewBtn),
  });
  footer.appendChild(
    el(
      "div",
      { style: "display:flex;gap:0.5rem;" },
      el("button", { type: "button", class: "btn btn--soft btn--sm", text: "Clear", onclick: clearCart }),
      previewBtn
    )
  );
}

// ---------- Orders ----------

async function loadOrders(silent = false) {
  if (!silent && !$("orders-list").children.length) {
    renderLoadingState($("orders-list"), "Loading your orders…");
  }
  try {
    const data = await api("/api/orders");
    renderOrders(data.orders || []);
  } catch (err) {
    if (!silent) toast(err.message, "error");
  }
}

async function cancelOrderById(orderId, btn) {
  setButtonLoading(btn, "Cancelling", true);
  try {
    await api(`/api/orders/${encodeURIComponent(orderId)}/cancel`, { method: "POST" });
    setButtonDone(btn, "Cancelled");
    await new Promise((r) => setTimeout(r, 350));
    toast(`Order ${orderId} cancelled`, "ok");
    loadOrders();
  } catch (err) {
    setButtonText(btn, "Cancel order");
    toast(err.message, "error");
  }
}

function renderOrders(orders) {
  const list = $("orders-list");
  list.replaceChildren();
  if (!orders.length) {
    list.appendChild(el("div", { class: "empty-state", text: "No orders yet. Pick a restaurant and preview your first order!" }));
    return;
  }

  for (const o of orders) {
    const isCancelled = o.status === "CANCELLED";
    const statusClass = isCancelled ? "badge--closed" : o.status === "DELIVERED" ? "badge--open" : "badge--egg";

    const tracker = !isCancelled
      ? el(
          "div",
          { class: "progress-track" },
          ...o.stages.map((st, idx) =>
            el("div", {
              class: `progress-step${idx < o.step_index ? " is-done" : idx === o.step_index ? " is-current" : ""}`,
              text: st.replace(/_/g, " "),
            })
          )
        )
      : null;

    const itemSummary = o.items.map((it) => `${it.quantity}× ${it.name}`).join(", ");
    list.appendChild(
      el(
        "article",
        { class: "order-card" },
        el(
          "div",
          { class: "rest-card-top" },
          el(
            "div",
            {},
            el("div", { class: "rest-title", text: `${o.restaurant_name} · ₹${o.total}` }),
            el("div", { class: "muted", text: `${o.id} · ${itemSummary}` })
          ),
          el("span", { class: `badge ${statusClass}`, text: o.status.replace(/_/g, " ") })
        ),
        tracker,
        el(
          "div",
          { class: "rest-stats" },
          el("span", { text: `Deliver to: ${o.delivery_address} · ETA ${o.eta_minutes} min` }),
          o.cancellable
            ? (() => {
                const cb = el("button", { type: "button", class: "btn btn--danger btn--sm", text: "Cancel order" });
                cb.addEventListener("click", () => cancelOrderById(o.id, cb));
                return cb;
              })()
            : el("span", { text: isCancelled ? "Cancelled" : o.status === "DELIVERED" ? "Completed" : "Too late to cancel" })
        )
      )
    );
  }
}

// ---------- Profile ----------

function fillProfileForm() {
  if (!state.user) return;
  $("profile-name").value = state.user.name;
  $("profile-email").value = state.user.email;
  $("profile-city").value = state.user.city;
  $("profile-address").value = state.user.address;
  $("profile-budget").value = state.user.default_budget;
  $("profile-diet").value = state.user.diet;
  renderAllergenChips("profile-allergens", state.user.allergens || []);
  syncProfileSaveButton();
}

function isProfileDirty() {
  if (!state.user) return false;
  const savedAllergens = [...(state.user.allergens || [])].sort().join(",");
  const curAllergens = [...readCheckedAllergens("profile-allergens")].sort().join(",");
  return (
    $("profile-name").value.trim() !== (state.user.name || "") ||
    $("profile-city").value !== (state.user.city || "") ||
    $("profile-address").value.trim() !== (state.user.address || "") ||
    Number($("profile-budget").value) !== Number(state.user.default_budget) ||
    $("profile-diet").value !== (state.user.diet || "") ||
    curAllergens !== savedAllergens
  );
}

function syncProfileSaveButton() {
  const saveBtn = $("profile-form")?.querySelector('button[type="submit"]');
  if (!saveBtn) return;
  saveBtn.disabled = !isProfileDirty();
}

// ---------- Genie Chat (M4 + G1 SSE Streaming + Tool Trace) ----------

async function refreshChatStatus() {
  try {
    const st = await api("/api/chat/status");
    const banner = $("chat-llm-banner");
    if (!st.configured) {
      banner.textContent = "Genie Chat isn't connected yet. You can still browse Explore, manage your cart, and place orders.";
      banner.classList.remove("is-hidden");
    } else {
      banner.classList.add("is-hidden");
      $("chat-subtitle").textContent = "Your smart food assistant — always checks your diet & allergens.";
    }
  } catch {
    // Ignore status check error
  }
}

function appendInlineFormatted(parent, line) {
  // Safe inline parser using DOM nodes ONLY (never innerHTML) so prompt injections cannot execute HTML/JS.
  const pattern = /(\*\*([^*]+)\*\*|`([^`]+)`)/g;
  let lastIndex = 0;
  let match;
  while ((match = pattern.exec(line)) !== null) {
    if (match.index > lastIndex) {
      parent.appendChild(document.createTextNode(line.slice(lastIndex, match.index)));
    }
    if (match[2] !== undefined) {
      parent.appendChild(el("strong", { text: match[2] }));
    } else if (match[3] !== undefined) {
      parent.appendChild(el("code", { text: match[3] }));
    }
    lastIndex = pattern.lastIndex;
  }
  if (lastIndex < line.length) {
    parent.appendChild(document.createTextNode(line.slice(lastIndex)));
  }
}

function renderFormattedText(container, text) {
  container.replaceChildren();
  const lines = String(text || "").split("\n");
  let activeList = null;

  for (const rawLine of lines) {
    const bullet = rawLine.match(/^\s*[-*]\s+(.*)$/);
    if (bullet) {
      if (!activeList) {
        activeList = el("ul", { class: "msg-list" });
        container.appendChild(activeList);
      }
      const li = el("li");
      appendInlineFormatted(li, bullet[1]);
      activeList.appendChild(li);
      continue;
    }

    activeList = null;
    if (!rawLine.trim()) {
      container.appendChild(el("div", { class: "msg-spacer" }));
      continue;
    }
    const lineDiv = el("div");
    appendInlineFormatted(lineDiv, rawLine);
    container.appendChild(lineDiv);
  }
}

function appendChatMessage(role, text, toolCalls = [], metaText = "") {
  const container = $("chat-messages");
  const bubble = el("div", { class: "msg-bubble" });
  if (role === "assistant") renderFormattedText(bubble, text);
  else bubble.textContent = text;
  const trace = el("div", { class: "tool-trace" });
  const meta = metaText ? el("div", { class: "msg-meta", text: metaText }) : null;
  const wrap = el("div", { class: `msg msg--${role}` }, trace, bubble, meta);

  for (const tc of toolCalls) {
    appendToolChip(trace, tc.name, tc.args, tc.ok, tc.result);
  }
  container.appendChild(wrap);
  container.scrollTop = container.scrollHeight;
  return { wrap, bubble, trace };
}

function appendToolChip(traceEl, name, args, ok, result = null) {
  const statusClass = ok === undefined ? "badge--neutral" : ok ? "badge--open" : "badge--closed";
  const statusText = ok === undefined ? "running" : ok ? "ok" : "blocked";
  const detailText = JSON.stringify({ args, result }, null, 2);
  const chip = el(
    "details",
    { class: "tool-chip" },
    el(
      "summary",
      {},
      el("span", { class: `badge ${statusClass}`, text: statusText }),
      el("span", { text: name })
    ),
    el("pre", { text: detailText })
  );
  traceEl.appendChild(chip);
  return chip;
}

async function loadChatWelcome() {
  const container = $("chat-messages");
  container.replaceChildren();
  resetActivityFeed();
  if (state.conversationId) {
    try {
      const hist = await api(`/api/chat/history?conversation_id=${encodeURIComponent(state.conversationId)}`);
      if (hist.messages && hist.messages.length) {
        for (const m of hist.messages) {
          appendChatMessage(m.role, m.content, m.tool_calls || []);
        }
        return;
      }
    } catch {
      state.conversationId = "";
      localStorage.removeItem("twiggy_conv_id");
    }
  }
  appendChatMessage(
    "assistant",
    `Hi ${state.user?.name || "there"}! Tell me what you're craving — I respect your ${state.user?.diet.toUpperCase()} diet${state.user?.allergens?.length ? ` and block ${state.user.allergens.map(prettyAllergen).join(", ")}` : ""} automatically. I'll always preview your cart and wait for "yes" before placing an order.`
  );
}

async function sendChatMessage(messageText) {
  if (state.chatSending || !messageText.trim()) return;
  state.chatSending = true;
  $("chat-send-btn").disabled = true;
  $("chat-input").value = "";

  appendChatMessage("user", messageText.trim());
  const assistant = appendChatMessage("assistant", "");
  assistant.bubble.replaceChildren(
    el("span", { class: "inline-status" }, el("span", { class: "spinner spinner--dark" }), el("span", { text: "Thinking…" }))
  );
  let streamed = "";
  const chipById = new Map();
  const activityById = new Map();
  $("activity-feed").replaceChildren();
  $("activity-footer").classList.add("is-hidden");
  setActivityState("active", "Genie is working on your request…");

  try {
    const res = await fetch("/api/chat/stream", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${state.token}`,
      },
      body: JSON.stringify({
        message: messageText.trim(),
        conversation_id: state.conversationId || null,
      }),
    });
    if (!res.ok || !res.body) {
      throw new Error(`Chat request failed (${res.status})`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";

      for (const block of blocks) {
        const lines = block.split("\n");
        let eventName = "message";
        let dataStr = "";
        for (const line of lines) {
          if (line.startsWith("event:")) eventName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);

        if (eventName === "status" && payload.conversation_id) {
          state.conversationId = payload.conversation_id;
          localStorage.setItem("twiggy_conv_id", state.conversationId);
          setActivityState("active", payload.message || "Thinking…");
        } else if (eventName === "tool_call") {
          const chip = appendToolChip(assistant.trace, payload.name, payload.args, undefined, null);
          chipById.set(payload.id, chip);
          const act = addActivityStep(payload.name, payload.args);
          if (act) activityById.set(payload.id, act);
          setActivityState("active", `${TOOL_LABELS[payload.name] || payload.name}…`);
        } else if (eventName === "tool_result") {
          const existing = chipById.get(payload.id);
          if (existing) {
            const badge = existing.querySelector(".badge");
            if (badge) {
              badge.className = `badge ${payload.ok ? "badge--open" : "badge--closed"}`;
              badge.textContent = payload.ok ? "ok" : "blocked";
            }
            const pre = existing.querySelector("pre");
            if (pre) pre.textContent = JSON.stringify({ result: payload.result }, null, 2);
          } else {
            appendToolChip(assistant.trace, payload.name, {}, payload.ok, payload.result);
          }
          finishActivityStep(activityById.get(payload.id), payload.name, payload.ok, payload.result);
        } else if (eventName === "cart") {
          state.cart = payload;
          renderCart();
          addActivityCartNotice(payload);
          const sideCard = document.querySelector(".chat-activity-card");
          if (sideCard) {
            sideCard.classList.remove("is-updated");
            void sideCard.offsetWidth;
            sideCard.classList.add("is-updated");
          }
        } else if (eventName === "token") {
          streamed += payload.delta || "";
          renderFormattedText(assistant.bubble, streamed);
          $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
        } else if (eventName === "done") {
          if (payload.conversation_id) {
            state.conversationId = payload.conversation_id;
            localStorage.setItem("twiggy_conv_id", state.conversationId);
          }
          if (!streamed && payload.message) renderFormattedText(assistant.bubble, payload.message);
          speakReply(payload.message || streamed);
          const nTools = payload.tool_calls?.length || 0;
          if (!nTools && !$("activity-feed").children.length) {
            resetActivityFeed("No tools needed for this reply — Genie answered directly.");
          }
          setActivityState("done", "Finished");
          const foot = $("activity-footer");
          foot.replaceChildren(
            el("span", { text: `${nTools} step${nTools === 1 ? "" : "s"}` }),
            el("span", { text: `${((payload.latency_ms || 0) / 1000).toFixed(1)}s` })
          );
          foot.classList.remove("is-hidden");
          assistant.wrap.appendChild(
            el("div", {
              class: "msg-meta",
              text: `${nTools} tool call${nTools === 1 ? "" : "s"} · ${Math.round(payload.latency_ms || 0)} ms`,
            })
          );
        } else if (eventName === "error") {
          assistant.bubble.textContent = payload.message || "Something went wrong.";
          setActivityState("idle", "Stopped with error");
          toast(payload.message || "Chat error", "error");
        }
      }
    }
  } catch (err) {
    assistant.bubble.textContent = err.message;
    toast(err.message, "error");
  } finally {
    state.chatSending = false;
    $("chat-send-btn").disabled = false;
    $("chat-input").focus();
  }
}

// ---------- Event Wiring ----------

function wireEvents() {
  document.querySelectorAll(".pwd-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const input = $(btn.dataset.target);
      if (!input) return;
      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      btn.textContent = showing ? "Show" : "Hide";
      btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
    });
  });

  $("brand-home-btn").addEventListener("click", () => {
    showView("chat");
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  $("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChatMessage($("chat-input").value);
  });

  $("new-chat-btn").addEventListener("click", () => {
    state.conversationId = "";
    localStorage.removeItem("twiggy_conv_id");
    loadChatWelcome();
  });

  $("activity-clear-btn").addEventListener("click", () => resetActivityFeed());

  $("voice-out-btn").addEventListener("click", () => {
    state.voiceOut = !state.voiceOut;
    $("voice-out-btn").textContent = state.voiceOut ? "Voice On" : "Voice Off";
    $("voice-out-btn").classList.toggle("btn--primary", state.voiceOut);
    $("voice-out-btn").classList.toggle("btn--soft", !state.voiceOut);
    if (!state.voiceOut && "speechSynthesis" in window) window.speechSynthesis.cancel();
  });

  $("create-group-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = e.target.querySelector('button[type="submit"]');
    setButtonLoading(btn, "Creating");
    try {
      await api("/api/groups", {
        method: "POST",
        body: JSON.stringify({
          title: $("group-title-input").value.trim(),
          restaurant_id: $("group-restaurant-select").value,
        }),
      });
      $("group-title-input").value = "";
      setButtonDone(btn, "Created");
      toast("Group order created! Share the link with friends.", "ok");
      await loadGroupsView();
      setTimeout(() => setButtonText(btn, "Create Group Order"), 900);
    } catch (err) {
      setButtonText(btn, "Create Group Order");
      toast(err.message, "error");
    }
  });

  setupVoiceInput();

  document.querySelectorAll("#chat-suggestions button").forEach((btn) => {
    btn.addEventListener("click", () => sendChatMessage(btn.dataset.prompt || ""));
  });
  $("tab-login").addEventListener("click", () => {
    $("tab-login").classList.add("is-active");
    $("tab-signup").classList.remove("is-active");
    $("login-form").classList.remove("is-hidden");
    $("signup-form").classList.add("is-hidden");
  });

  $("tab-signup").addEventListener("click", () => {
    $("tab-signup").classList.add("is-active");
    $("tab-login").classList.remove("is-active");
    $("signup-form").classList.remove("is-hidden");
    $("login-form").classList.add("is-hidden");
  });

  $("demo-fill-btn").addEventListener("click", () => {
    $("login-email").value = "demo@twiggy.app";
    $("login-password").value = "DemoUser123!";
    $("login-form").requestSubmit();
  });

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = e.target.querySelector('button[type="submit"]');
    setButtonLoading(submitBtn, "Logging in");
    try {
      const data = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: $("login-email").value,
          password: $("login-password").value,
        }),
      });
      setToken(data.token);
      setButtonDone(submitBtn, "Welcome");
      await new Promise((r) => setTimeout(r, 320));
      setButtonText(submitBtn, "Log in");
      await enterApp(data.user);
      toast(`Welcome back, ${data.user.name}!`, "ok");
    } catch (err) {
      setButtonText(submitBtn, "Log in");
      toast(err.message, "error");
    }
  });

  $("signup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = e.target.querySelector('button[type="submit"]');
    setButtonLoading(submitBtn, "Creating account");
    try {
      const data = await api("/api/auth/signup", {
        method: "POST",
        body: JSON.stringify({
          name: $("signup-name").value,
          email: $("signup-email").value,
          password: $("signup-password").value,
          city: $("signup-city").value,
          address: $("signup-address").value,
          diet: $("signup-diet").value,
          default_budget: Number($("signup-budget").value) || 500,
          allergens: readCheckedAllergens("signup-allergens"),
        }),
      });
      setToken(data.token);
      setButtonDone(submitBtn, "Account ready");
      await new Promise((r) => setTimeout(r, 320));
      setButtonText(submitBtn, "Create account");
      await enterApp(data.user);
      toast("Account created!", "ok");
    } catch (err) {
      setButtonText(submitBtn, "Create account");
      toast(err.message, "error");
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      // Ignore logout network error
    }
    leaveApp();
    toast("Logged out");
  });

  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => showView(btn.dataset.nav));
  });

  const debouncedSearch = () => {
    if (state.searchTimer) clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(loadRestaurants, 220);
  };
  $("filter-query").addEventListener("input", debouncedSearch);
  for (const id of ["filter-city", "filter-cuisine", "filter-max-price", "filter-max-eta", "filter-min-rating", "filter-sort", "filter-open", "filter-veg"]) {
    $(id).addEventListener("change", loadRestaurants);
  }
  $("clear-filters-btn").addEventListener("click", () => {
    $("filter-query").value = "";
    $("filter-city").value = state.user?.city || "all";
    $("filter-cuisine").value = "all";
    $("filter-max-price").value = "";
    $("filter-max-eta").value = "";
    $("filter-min-rating").value = "";
    $("filter-sort").value = "rating";
    $("filter-open").checked = false;
    $("filter-veg").checked = false;
    loadRestaurants();
  });

  $("close-menu-btn").addEventListener("click", closeMenu);
  $("menu-modal").addEventListener("click", (e) => {
    if (e.target === $("menu-modal")) closeMenu();
  });
  $("menu-search").addEventListener("input", renderMenuModal);
  $("menu-only-allowed").addEventListener("change", renderMenuModal);

  $("open-cart-btn").addEventListener("click", openCart);
  $("close-cart-btn").addEventListener("click", closeCart);
  $("cart-backdrop").addEventListener("click", (e) => {
    if (e.target === $("cart-backdrop")) closeCart();
  });

  $("refresh-orders-btn").addEventListener("click", () => loadOrders());

  $("profile-form").addEventListener("input", syncProfileSaveButton);
  $("profile-form").addEventListener("change", syncProfileSaveButton);

  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!isProfileDirty()) return;
    const saveBtn = e.target.querySelector('button[type="submit"]');
    setButtonLoading(saveBtn, "Saving");
    try {
      const data = await api("/api/profile", {
        method: "PUT",
        body: JSON.stringify({
          name: $("profile-name").value,
          city: $("profile-city").value,
          address: $("profile-address").value,
          diet: $("profile-diet").value,
          default_budget: Number($("profile-budget").value) || 500,
          allergens: readCheckedAllergens("profile-allergens"),
        }),
      });
      state.user = data.user;
      $("filter-city").value = state.user.city;
      state.activePreview = null;
      updateHeaderSummary();
      setButtonDone(saveBtn, "Saved");
      toast("Safety profile updated", "ok");
      setTimeout(() => {
        setButtonText(saveBtn, "Save preferences");
        syncProfileSaveButton();
      }, 1200);
    } catch (err) {
      setButtonText(saveBtn, "Save preferences");
      syncProfileSaveButton();
      toast(err.message, "error");
    }
  });
}

function dismissSplash(revealAuth = false) {
  const splash = $("splash-screen");
  if (!splash) return;
  if (revealAuth) $("auth-view").classList.add("is-entering");
  splash.classList.add("is-leaving");
  setTimeout(() => splash.remove(), 480);
}

async function init() {
  wireEvents();
  renderAllergenChips("signup-allergens", []);

  // Support public shared group links (/?group=grp_...) even when not logged in
  const groupParam = new URLSearchParams(window.location.search).get("group");
  if (groupParam) {
    dismissSplash(false);
    await openSharedGroupView(groupParam);
    return;
  }

  const splashStart = Date.now();
  const minSplashMs = 2100;

  try {
    state.meta = await api("/api/meta");
    populateSelect("signup-city", state.meta.cities);
  } catch (err) {
    toast("Could not reach server. Please refresh.", "error");
  }

  let entered = false;
  if (state.token) {
    try {
      const data = await api("/api/profile");
      dismissSplash(false);
      await enterApp(data.user);
      entered = true;
    } catch {
      leaveApp();
    }
  }

  if (!entered) {
    const remaining = Math.max(0, minSplashMs - (Date.now() - splashStart));
    setTimeout(() => dismissSplash(true), remaining);
  }
}

init();

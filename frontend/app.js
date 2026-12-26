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
  for (const key of ["chat", "explore", "orders", "profile"]) {
    $(`view-${key}`).classList.toggle("is-hidden", key !== name);
  }
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.nav === name);
  });
  if (name === "orders") loadOrders();
  if (name === "profile") fillProfileForm();
  if (name === "explore") loadRestaurants();
  if (name === "chat") refreshChatStatus();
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
  await Promise.all([loadCart(), loadRestaurants(), loadChatWelcome()]);
  startOrdersPolling();
}

function leaveApp() {
  if (state.ordersTimer) clearInterval(state.ordersTimer);
  state.ordersTimer = null;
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
  try {
    const data = await api(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu`);
    state.activeMenu = data;
    $("menu-search").value = "";
    renderMenuModal();
    $("menu-modal").classList.remove("is-hidden");
  } catch (err) {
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
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Loading…";
  }
  try {
    state.activePreview = await api("/api/orders/preview", { method: "POST" });
    renderCart();
  } catch (err) {
    toast(err.message, "error");
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Preview Order";
    }
  }
}

async function submitOrder(confirmHighValue, btn) {
  if (!state.activePreview) return;
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Placing order…";
  }
  try {
    const order = await api("/api/orders", {
      method: "POST",
      body: JSON.stringify({
        confirmation_id: state.activePreview.confirmation_id,
        confirm_high_value: confirmHighValue,
      }),
    });
    state.activePreview = null;
    await loadCart();
    closeCart();
    toast(`Order ${order.id} placed! ETA ${order.eta_minutes} min.`, "ok");
    showView("orders");
  } catch (err) {
    toast(err.message, "error");
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Confirm & Place Order";
    }
  }
}

function openCart() {
  renderCart();
  $("cart-backdrop").classList.remove("is-hidden");
}

function closeCart() {
  $("cart-backdrop").classList.add("is-hidden");
}

function renderMiniCart(cart) {
  const box = $("mini-cart-body");
  if (!box) return;
  box.replaceChildren();
  if (!cart.items || !cart.items.length) {
    $("mini-cart-sub").textContent = "Empty cart";
    box.appendChild(el("div", { class: "muted", text: "Ask Genie to add a dish, or browse Explore." }));
    return;
  }
  $("mini-cart-sub").textContent = cart.restaurant ? `${cart.restaurant.name} · ~${cart.eta_minutes} min` : "";
  for (const it of cart.items) {
    box.appendChild(
      el(
        "div",
        { style: "display:flex;justify-content:space-between;gap:0.5rem;" },
        el("span", { text: `${it.quantity}× ${it.name}` }),
        el("strong", { text: `₹${it.line_total}` })
      )
    );
  }
  box.appendChild(
    el(
      "div",
      { class: "total-row", style: "border-top:1px dashed var(--border);padding-top:0.5rem;margin-top:0.25rem;font-size:0.95rem;" },
      el("span", { text: "Total" }),
      el("span", { text: formatINR(cart.total) })
    )
  );
  if (cart.requires_high_value_confirm) {
    box.appendChild(el("div", { class: "warn-banner", text: "Above ₹2,000 — extra confirmation required." }));
  }
}

function renderCart() {
  const cart = state.cart || { items: [], item_count: 0, total: 0, restaurant: null };
  renderMiniCart(cart);
  $("cart-count-badge").textContent = String(cart.item_count || 0);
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
  try {
    const data = await api("/api/orders");
    renderOrders(data.orders || []);
  } catch (err) {
    if (!silent) toast(err.message, "error");
  }
}

async function cancelOrderById(orderId) {
  try {
    await api(`/api/orders/${encodeURIComponent(orderId)}/cancel`, { method: "POST" });
    toast(`Order ${orderId} cancelled`, "ok");
    loadOrders();
  } catch (err) {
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
            ? el("button", { type: "button", class: "btn btn--danger btn--sm", text: "Cancel order", onclick: () => cancelOrderById(o.id) })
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
}

// ---------- Genie Chat (M4 + G1 SSE Streaming + Tool Trace) ----------

async function refreshChatStatus() {
  try {
    const st = await api("/api/chat/status");
    const banner = $("chat-llm-banner");
    if (!st.configured) {
      banner.textContent = "LLM API key not set yet. Add LLM_API_KEY (Gemini / Groq / OpenRouter) to .env and restart to chat with Genie. Explore, Cart, Orders, and /mcp already work!";
      banner.classList.remove("is-hidden");
    } else {
      banner.classList.add("is-hidden");
      $("chat-subtitle").textContent = `Model: ${st.model} · Using the exact same 8 MCP tools at /mcp.`;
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
  const assistant = appendChatMessage("assistant", "Thinking…");
  let streamed = "";
  const chipById = new Map();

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
        } else if (eventName === "tool_call") {
          const chip = appendToolChip(assistant.trace, payload.name, payload.args, undefined, null);
          chipById.set(payload.id, chip);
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
        } else if (eventName === "cart") {
          state.cart = payload;
          renderCart();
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
          assistant.wrap.appendChild(
            el("div", {
              class: "msg-meta",
              text: `${payload.tool_calls?.length || 0} tool call${(payload.tool_calls?.length || 0) === 1 ? "" : "s"} · ${Math.round(payload.latency_ms || 0)} ms`,
            })
          );
        } else if (eventName === "error") {
          assistant.bubble.textContent = payload.message || "Something went wrong.";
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

  $("mini-cart-open-btn").addEventListener("click", openCart);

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
    try {
      const data = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          email: $("login-email").value,
          password: $("login-password").value,
        }),
      });
      setToken(data.token);
      await enterApp(data.user);
      toast(`Welcome back, ${data.user.name}!`, "ok");
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("signup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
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
      await enterApp(data.user);
      toast("Account created!", "ok");
    } catch (err) {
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

  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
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
      toast("Safety profile updated", "ok");
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

async function init() {
  wireEvents();
  renderAllergenChips("signup-allergens", []);

  try {
    state.meta = await api("/api/meta");
    populateSelect("signup-city", state.meta.cities);
  } catch (err) {
    toast("Could not reach server. Please refresh.", "error");
  }

  if (state.token) {
    try {
      const data = await api("/api/profile");
      await enterApp(data.user);
    } catch {
      leaveApp();
    }
  }
}

init();

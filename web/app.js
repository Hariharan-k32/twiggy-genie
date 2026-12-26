// Twiggy Genie web client. All dynamic text is inserted with textContent / DOM nodes, never innerHTML.
(function initTheme() {
  try {
    const saved = localStorage.getItem("twiggy-theme");
    document.documentElement.dataset.theme = saved === "dark" ? "dark" : "light";
  } catch (_) {
    document.documentElement.dataset.theme = "light";
  }
})();

const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("token");
let authMode = "login";
let forgotStep = 1;
let forgotEmail = "";
let forgotChallenge = "";
let forgotResendTimer = null;
let busy = false;
let cartBusy = false;
let profile = null;
const favoriteIds = new Set();

const ordersState = new Map();
const activeTracks = new Map();
let groupState = null;
let groupMenuDishes = [];
let groupDeadline = 0;

const STATUS_ORDER = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const STATUS_LABELS = {
  PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery", DELIVERED: "Delivered", CANCELLED: "Cancelled",
};
const DIET_LABELS = { veg: "🥗 Veg", nonveg: "🍗 Non-veg", jain: "🙏 Jain", eggetarian: "🥚 Eggetarian" };
const MEAL_ICONS = { breakfast: "🍳", lunch: "🍛", snacks: "🍿", dinner: "🍽️" };
const TOOL_LABELS = {
  view_cart: ["🛒", "Checked your cart"],
  search_restaurants: ["🔍", "Searched restaurants"],
  get_menu: ["📖", "Opened a menu"],
  add_to_cart: ["➕", "Updated your cart"],
  preview_order: ["🧾", "Prepared order preview"],
  place_order: ["✅", "Placed order"],
  track_order: ["📍", "Tracked order"],
  cancel_order: ["🚫", "Cancelled order"],
};
const ALIAS_GROUPS = {
  peanut: ["peanut", "peanuts", "groundnut", "groundnuts"],
  dairy: ["dairy", "milk", "lactose"],
  egg: ["egg", "eggs"],
  gluten: ["gluten", "wheat"],
  soy: ["soy", "soya"],
  tree_nut: ["tree_nut", "tree nut", "tree nuts", "nut", "nuts"],
  shellfish: ["shellfish", "prawn", "prawns"],
};

// ---------- small helpers ----------
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function toast(message, type) {
  const box = $("toasts");
  if (!box) return;
  const node = el("div", "toast" + (type ? " " + type : ""), message);
  box.append(node);
  setTimeout(() => {
    node.classList.add("leaving");
    setTimeout(() => node.remove(), 250);
  }, 3200);
}

function confirmDialog(options = {}) {
  const title = options.title || "Please confirm";
  const message = options.message || "";
  const confirmLabel = options.confirmLabel || "Confirm";
  const cancelLabel = options.cancelLabel || "Cancel";
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const backdrop = el("div", "confirm-backdrop");
    const dialog = el("div", "confirm-dialog");
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    dialog.setAttribute("aria-label", title);
    const heading = el("h3", "confirm-title", title);
    const body = el("p", "confirm-message", message);
    const actions = el("div", "confirm-actions");
    const cancel = el("button", "btn ghost", cancelLabel);
    cancel.type = "button";
    const accept = el("button", "btn " + (options.danger ? "danger" : "primary"), confirmLabel);
    accept.type = "button";
    actions.append(cancel, accept);
    dialog.append(heading, body, actions);
    backdrop.append(dialog);
    document.body.append(backdrop);

    function close(result) {
      document.removeEventListener("keydown", onKey, true);
      backdrop.remove();
      if (previous && typeof previous.focus === "function") previous.focus();
      resolve(result);
    }
    function onKey(event) {
      if (event.key === "Escape") { event.preventDefault(); close(false); return; }
      if (event.key !== "Tab") return;
      event.preventDefault();
      const next = event.shiftKey ? (document.activeElement === cancel ? accept : cancel)
        : (document.activeElement === accept ? cancel : accept);
      next.focus();
    }
    cancel.addEventListener("click", () => close(false));
    accept.addEventListener("click", () => close(true));
    backdrop.addEventListener("click", (event) => { if (event.target === backdrop) close(false); });
    document.addEventListener("keydown", onKey, true);
    setTimeout(() => cancel.focus(), 0);
  });
}

async function api(path, body) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  return fetch(path, {
    method: body !== undefined ? "POST" : "GET",
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
}

async function readEvents(response, onEvent) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value.replace(/\r\n/g, "\n");
    const parts = buffer.split("\n\n");
    buffer = parts.pop();
    for (const part of parts) {
      const line = part.split("\n").find((l) => l.startsWith("data:"));
      if (!line) continue;
      try { onEvent(JSON.parse(line.slice(5).trim())); } catch (_) { /* ignore malformed frame */ }
    }
  }
  const tail = buffer.trim();
  if (tail.startsWith("data:")) {
    try { onEvent(JSON.parse(tail.slice(5).trim())); } catch (_) { /* ignore */ }
  }
}

// ---------- storefront helpers ----------
function updateCityLabels(city) {
  const name = String(city || "").trim();
  if (!name) return;
  const headerCity = $("headerCity");
  if (headerCity) headerCity.textContent = name;
  const heroCity = $("heroCity");
  if (heroCity) heroCity.textContent = `${name}?`;
}

function updateCartNavCount(count) {
  const badge = $("cartNavCount");
  if (!badge) return;
  badge.hidden = !count;
  badge.textContent = String(count || 0);
}

function injectStructuredData() {
  try {
    if (document.querySelector('script[data-seo="ld"]')) return;
    const base = `${window.location.origin}/`;
    const data = {
      "@context": "https://schema.org",
      "@graph": [
        {
          "@type": "WebSite", "@id": `${base}#website`, "url": base,
          "name": "Twiggy Genie", "inLanguage": "en-IN",
          "description": "Diet-safe food ordering with an AI food concierge: browse open restaurants, search dishes filtered for your diet and allergens, and order in six Indian cities.",
        },
        {
          "@type": "Organization", "@id": `${base}#organization`, "name": "Twiggy Genie",
          "url": base, "logo": `${base}favicon.svg`,
        },
        {
          "@type": "WebApplication", "name": "Twiggy Genie", "url": base,
          "applicationCategory": "FoodApplication", "operatingSystem": "Web",
          "browserRequirements": "Requires JavaScript",
          "areaServed": ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"],
          "featureList": [
            "Browse open restaurants and menus filtered for your diet and allergens",
            "Search dishes without waiting for a model",
            "Ask Genie for safe picks and build a cart",
            "Group orders with bill split",
            "Live order tracking and order history",
          ],
          "offers": {"@type": "Offer", "price": "0", "priceCurrency": "INR"},
        },
      ],
    };
    const node = document.createElement("script");
    node.type = "application/ld+json";
    node.dataset.seo = "ld";
    node.textContent = JSON.stringify(data);
    document.head.append(node);
  } catch (_) { /* structured data is optional */ }
}

// ---------- theme ----------
function currentTheme() {
  return document.documentElement.dataset.theme === "dark" ? "dark" : "light";
}

function updateThemeButton() {
  const btn = $("themeToggle");
  if (!btn) return;
  const dark = currentTheme() === "dark";
  btn.textContent = dark ? "☀️" : "🌙";
  btn.title = dark ? "Switch to light mode" : "Switch to dark mode";
  btn.setAttribute("aria-label", btn.title);
}

function toggleTheme() {
  const next = currentTheme() === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem("twiggy-theme", next); } catch (_) { /* storage blocked */ }
  updateThemeButton();
}

// ---------- auth view ----------
function stopForgotCountdown() {
  if (forgotResendTimer) { clearInterval(forgotResendTimer); forgotResendTimer = null; }
}

function renderForgotStep() {
  const login = forgotStep === 1;
  $("forgotStep2").hidden = login;
  $("fpEmail").disabled = !login;
  $("forgotSubmit").textContent = login ? "Continue" : "Reset password";
  if (login) $("forgotOtpFields").hidden = true;
}

function resetForgotForm() {
  forgotStep = 1;
  forgotEmail = "";
  forgotChallenge = "";
  stopForgotCountdown();
  $("forgotForm").reset();
  $("forgotStep2").hidden = true;
  $("forgotOtpFields").hidden = true;
  $("forgotAddressFields").hidden = true;
  if ($("fpCity")) $("fpCity").value = "";
  $("forgotError").textContent = "";
  $("forgotResendHint").textContent = "";
  $("forgotResend").disabled = false;
  $("fpEmail").disabled = false;
  $("forgotSubmit").disabled = false;
  $("forgotSubmit").textContent = "Continue";
}

function setAuthMode(mode) {
  authMode = mode;
  const isSignup = mode === "signup";
  if ($("forgotForm")) resetForgotForm();
  $("forgotForm").hidden = true;
  $("auth").hidden = false;
  $("authTabs").hidden = false;
  $("tabLogin").classList.toggle("is-active", !isSignup);
  $("tabSignup").classList.toggle("is-active", isSignup);
  $("tabLogin").setAttribute("aria-selected", String(!isSignup));
  $("tabSignup").setAttribute("aria-selected", String(isSignup));
  $("signupFields").hidden = !isSignup;
  $("forgotLinkWrap").hidden = isSignup;
  $("authTitle").textContent = isSignup ? "Create your account" : "Welcome back";
  $("authSubtitle").textContent = isSignup
    ? "Set your city, diet and allergens so every suggestion is safe for you."
    : "Log in to continue with Genie.";
  $("authSubmit").textContent = isSignup ? "Create account" : "Log in";
  $("password").setAttribute("autocomplete", isSignup ? "new-password" : "current-password");
  $("error").textContent = "";
}

function openForgot() {
  resetForgotForm();
  $("auth").hidden = true;
  $("authTabs").hidden = true;
  $("forgotForm").hidden = false;
  $("authTitle").textContent = "Reset your password";
  $("authSubtitle").textContent = "Enter your email — we'll verify it's you before setting a new password.";
  $("fpEmail").focus();
}

function closeForgot() {
  setAuthMode("login");
  $("email").focus();
}

function startForgotCountdown(seconds) {
  stopForgotCountdown();
  let left = Math.max(0, Math.floor(Number(seconds) || 0));
  const resend = $("forgotResend");
  const hint = $("forgotResendHint");
  const paint = () => {
    if (left > 0) {
      resend.disabled = true;
      hint.textContent = `You can resend in ${left}s`;
    } else {
      resend.disabled = false;
      hint.textContent = "";
      stopForgotCountdown();
    }
    left -= 1;
  };
  paint();
  if (left >= 0) forgotResendTimer = setInterval(paint, 1000);
}

function finishPasswordReset() {
  const email = forgotEmail;
  stopForgotCountdown();
  setAuthMode("login");
  $("email").value = email;
  $("password").value = "";
  $("password").focus();
  toast("Password reset. Log in with your new password.", "success");
}

function bindForgot() {
  $("forgotLink").addEventListener("click", openForgot);
  $("forgotBack").addEventListener("click", closeForgot);

  $("forgotResend").addEventListener("click", async () => {
    if (forgotStep !== 2 || !forgotChallenge) return;
    const button = $("forgotResend");
    const error = $("forgotError");
    if (button.disabled) return;
    error.textContent = "";
    button.disabled = true;
    try {
      const response = await api("/api/forgot/resend", { challenge_id: forgotChallenge });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        error.textContent = data.error || "Could not resend the code.";
        const wait = Number(response.headers.get("Retry-After")) || Number((String(data.error || "").match(/\d+/) || [])[0]) || 0;
        if (wait > 0) startForgotCountdown(wait); else button.disabled = false;
        return;
      }
      $("fpCode").value = "";
      $("fpCode").focus();
      toast("A new reset code is on its way.", "success");
      startForgotCountdown(data.resend_after_seconds || 60);
    } catch (_) {
      error.textContent = "Network error. Check your connection and try again.";
      button.disabled = false;
    }
  });

  $("forgotForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = $("forgotError");
    const button = $("forgotSubmit");
    error.textContent = "";
    if (button.disabled) return;

    if (forgotStep === 1) {
      const email = $("fpEmail").value.trim();
      if (!email || !email.includes("@")) {
        error.textContent = "Enter a valid email address."; $("fpEmail").focus(); return;
      }
      button.disabled = true;
      button.textContent = "Checking…";
      try {
        const response = await api("/api/forgot/start", { email });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
          error.textContent = data.error || "Could not start password reset. Please try again.";
          return;
        }
        forgotEmail = email;
        forgotStep = 2;
        error.textContent = "";
        $("fpPassword").value = "";
        $("fpConfirm").value = "";
        renderForgotStep();
        if (data.method === "email_otp" && data.challenge_id) {
          forgotChallenge = data.challenge_id;
          $("forgotOtpFields").hidden = false;
          $("forgotAddressFields").hidden = true;
          const minutes = Math.max(1, Math.round((Number(data.expires_in_seconds) || 300) / 60));
          $("forgotMethod").textContent = `We sent a 6-digit reset code to ${data.email || "your registered email"}. It expires in ${minutes} minute${minutes === 1 ? "" : "s"}.`;
          $("authSubtitle").textContent = "Enter the code from your email and choose a new password.";
          $("fpCode").value = "";
          $("fpCode").focus();
          startForgotCountdown(data.resend_after_seconds || 60);
        } else {
          forgotChallenge = "";
          $("forgotOtpFields").hidden = true;
          $("forgotAddressFields").hidden = false;
          $("forgotMethod").textContent = data.message || "Enter the city and delivery address saved on your account to verify it's you.";
          $("authSubtitle").textContent = "Verify the city and delivery address saved at signup, then choose a new password.";
          $("fpCity").value = "";
          $("fpAddress").value = "";
          $("fpCity").focus();
        }
      } catch (_) {
        error.textContent = "Network error. Check your connection and try again.";
      } finally {
        button.disabled = false;
        if (forgotStep === 1) button.textContent = "Continue";
      }
      return;
    }

    const usingCode = forgotOtpFieldsShown();
    const password = $("fpPassword").value;
    const confirm = $("fpConfirm").value;
    if (usingCode) {
      const code = $("fpCode").value.trim();
      if (!/^\d{6}$/.test(code)) {
        error.textContent = "Enter the 6-digit code from your email."; $("fpCode").focus(); return;
      }
    } else {
      const city = $("fpCity").value;
      const address = $("fpAddress").value.trim();
      if (!city) {
        error.textContent = "Choose the city saved on your account."; $("fpCity").focus(); return;
      }
      if (address.length < 3) {
        error.textContent = "Enter the delivery address saved on your account."; $("fpAddress").focus(); return;
      }
    }
    if (password.length < 8) { error.textContent = "New password must be at least 8 characters."; $("fpPassword").focus(); return; }
    if (password !== confirm) { error.textContent = "The passwords do not match."; $("fpConfirm").focus(); return; }

    button.disabled = true;
    button.textContent = "Resetting…";
    try {
      const body = usingCode
        ? { challenge_id: forgotChallenge, code: $("fpCode").value.trim(), new_password: password }
        : { email: forgotEmail, city: $("fpCity").value, address: $("fpAddress").value.trim(), new_password: password };
      const response = await api("/api/forgot/reset", body);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        error.textContent = data.error || "Could not reset your password.";
        return;
      }
      finishPasswordReset();
    } catch (_) {
      error.textContent = "Network error. Check your connection and try again.";
    } finally {
      button.disabled = false;
      if (forgotStep === 2) button.textContent = "Reset password";
    }
  });
}

function forgotOtpFieldsShown() {
  return !$("forgotOtpFields").hidden;
}

function allergenList() {
  return $("allergens").value.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
}

function normalizeAllergen(value) {
  const key = String(value).trim().toLowerCase();
  for (const [canonical, group] of Object.entries(ALIAS_GROUPS)) {
    if (group.includes(key)) return canonical;
  }
  return key;
}

function syncAllergenChips() {
  const raw = allergenList();
  const active = new Set(raw.map(normalizeAllergen));
  if (raw.some((v) => v === "nut" || v === "nuts")) { active.add("peanut"); active.add("tree_nut"); }
  document.querySelectorAll(".chip-toggle").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(active.has(btn.dataset.allergen)));
  });
}

async function finishLogin(newToken, wasSignup) {
  if (!newToken) { $("error").textContent = "Could not finish logging in. Please try again."; return; }
  token = newToken;
  sessionStorage.setItem("token", token);
  $("auth").reset();
  $("error").textContent = "";
  syncAllergenChips();
  setAuthMode("login");
  await show();
  toast(wasSignup ? "Welcome to Twiggy Genie! 🎉" : "Welcome back! 👋", "success");
}

function bindAuth() {
  $("tabLogin").addEventListener("click", () => setAuthMode("login"));
  $("tabSignup").addEventListener("click", () => setAuthMode("signup"));
  bindForgot();

  $("allergens").addEventListener("input", syncAllergenChips);
  document.querySelectorAll(".chip-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const allergen = btn.dataset.allergen;
      const group = new Set(ALIAS_GROUPS[allergen] || [allergen]);
      const current = allergenList();
      const pressed = btn.getAttribute("aria-pressed") === "true";
      const next = pressed
        ? current.filter((v) => !group.has(v))
        : [...current.filter((v) => !group.has(v)), allergen];
      $("allergens").value = next.join(", ");
      syncAllergenChips();
    });
  });

  $("budgetRange").addEventListener("input", () => { $("budget").value = $("budgetRange").value; });
  $("budget").addEventListener("input", () => {
    const n = Number($("budget").value);
    if (Number.isFinite(n)) $("budgetRange").value = String(Math.min(2000, Math.max(100, n)));
  });

  $("auth").addEventListener("submit", async (event) => {
    event.preventDefault();
    const email = $("email").value.trim();
    const password = $("password").value;
    const error = $("error");
    error.textContent = "";
    if (!email || !email.includes("@")) { error.textContent = "Enter a valid email address."; $("email").focus(); return; }
    if (password.length < 8) { error.textContent = "Password must be at least 8 characters."; $("password").focus(); return; }

    const body = { email, password };
    if (authMode === "signup") {
      const dietInput = document.querySelector('input[name="diet"]:checked');
      const budget = Number($("budget").value);
      if (!Number.isFinite(budget) || budget < 1 || budget > 100000) {
        error.textContent = "Budget must be between ₹1 and ₹1,00,000."; $("budget").focus(); return;
      }
      const address = $("address").value.trim();
      if (address.length < 3) {
        error.textContent = "Enter your delivery address (at least 3 characters) — it also verifies password resets.";
        $("address").focus(); return;
      }
      Object.assign(body, {
        city: $("city").value,
        diet: dietInput ? dietInput.value : "veg",
        address,
        budget,
        allergens: allergenList(),
      });
    }

    const submit = $("authSubmit");
    const label = submit.textContent;
    submit.disabled = true;
    submit.textContent = authMode === "signup" ? "Creating account…" : "Logging in…";
    try {
      const response = await api(`/api/${authMode}`, body);
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        error.textContent = data.error || "Something went wrong. Please try again.";
        return;
      }
      if (data.token) {
        await finishLogin(data.token, authMode === "signup");
        return;
      }
      error.textContent = "Something went wrong. Please try again.";
    } catch (_) {
      error.textContent = "Network error. Check your connection and try again.";
    } finally {
      submit.disabled = false;
      submit.textContent = label;
    }
  });
}

// ---------- app shell ----------
function showAuth() {
  closeProfileEdit();
  setAuthMode("login");
  document.body.classList.add("auth-mode");
  $("app").hidden = true;
  $("authView").hidden = false;
  $("userChip").hidden = true;
}

function forceLogout(message) {
  token = null;
  sessionStorage.removeItem("token");
  busy = false;
  cartBusy = false;
  setSending(false);
  resetTrace();
  activeTracks.forEach((controller) => controller.abort());
  activeTracks.clear();
  ordersState.clear();
  favoriteIds.clear();
  groupState = null;
  groupMenuDishes = [];
  groupDeadline = 0;
  const chat = $("chat");
  chat.textContent = "";
  delete chat.dataset.started;
  showAuth();
  if (message) toast(message, "error");
}

async function show() {
  try {
    const [meResponse, cartResponse, ordersResponse, favResponse, insightsResponse] = await Promise.all([
      api("/api/me"), api("/api/cart"), api("/api/orders"), api("/api/favourites"), api("/api/insights"),
    ]);
    if (meResponse.status === 401 || cartResponse.status === 401) { forceLogout(); return; }
    if (!meResponse.ok || !cartResponse.ok) throw new Error("load failed");
    profile = await meResponse.json();
    const cart = await cartResponse.json();
    const ordersData = ordersResponse.ok ? await ordersResponse.json() : { orders: [] };
    const favData = favResponse.ok ? await favResponse.json() : { favorites: [] };
    const insightsData = insightsResponse.ok ? await insightsResponse.json() : null;

    document.body.classList.remove("auth-mode");
    $("authView").hidden = true;
    $("app").hidden = false;
    $("userChip").hidden = false;
    renderProfile(profile);
    showCart(cart);
    showFavorites(favData);
    renderInsights(insightsData);
    loadSuggestions();
    ordersState.clear();
    (ordersData.orders || []).forEach((order) => ordersState.set(order.order_id, order));
    renderOrders();
    ordersState.forEach((order, id) => { if (!isTerminal(order.status)) trackOrder(id); });
    initGroupView();
    if (!document.getElementById("chat").dataset.started) startChat();
    if (!browseState.initialized) { browseState.initialized = true; setView("browse"); }
    loadBrowseRestaurants();
  } catch (_) {
    showAuth();
    if (token) toast("Could not reach the server. Please try again.", "error");
  }
}

function renderProfile(p) {
  const email = p.email || "?";
  $("profileAvatar").textContent = email.trim().charAt(0).toUpperCase() || "🙂";
  $("profileEmail").textContent = email;
  const tags = $("profileTags");
  tags.textContent = "";
  tags.append(el("span", "tag", `📍 ${p.city}`));
  tags.append(el("span", "tag", DIET_LABELS[p.diet] || p.diet));
  if (p.budget) tags.append(el("span", "tag", `💰 ₹${p.budget}`));
  const allergens = p.allergens || [];
  if (allergens.length) {
    allergens.forEach((a) => tags.append(el("span", "tag tag-allergen", `⚠️ ${String(a).replace(/_/g, " ")}`)));
  } else {
    tags.append(el("span", "tag tag-safe", "✓ No allergens set"));
  }
  $("userChip").textContent = `${p.city} · ${DIET_LABELS[p.diet] || p.diet}`;
  updateCityLabels(p.city);
}

// ---------- profile editing ----------
function profileAllergenList() {
  return $("pfAllergens").value.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
}

function syncProfileAllergenChips() {
  const raw = profileAllergenList();
  const active = new Set(raw.map(normalizeAllergen));
  if (raw.some((v) => v === "nut" || v === "nuts")) { active.add("peanut"); active.add("tree_nut"); }
  document.querySelectorAll("#pfAllergenChips .chip-toggle").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(active.has(btn.dataset.pfAllergen)));
  });
}

function openProfileEdit() {
  if (!profile) return;
  const form = $("profileForm");
  form.hidden = false;
  $("profileEditBtn").setAttribute("aria-expanded", "true");
  $("pfError").textContent = "";
  document.querySelectorAll('input[name="pf-diet"]').forEach((input) => {
    input.checked = input.value === profile.diet;
  });
  $("pfAllergens").value = (profile.allergens || []).join(", ");
  $("pfBudget").value = profile.budget || 500;
  syncProfileAllergenChips();
  $("pfAllergens").focus();
}

function closeProfileEdit() {
  const form = $("profileForm");
  if (!form) return;
  form.hidden = true;
  $("profileEditBtn").setAttribute("aria-expanded", "false");
  $("pfError").textContent = "";
}

function bindProfile() {
  $("profileEditBtn").addEventListener("click", () => {
    if ($("profileForm").hidden) openProfileEdit(); else closeProfileEdit();
  });
  $("profileCancelBtn").addEventListener("click", closeProfileEdit);
  $("pfAllergens").addEventListener("input", syncProfileAllergenChips);
  document.querySelectorAll("#pfAllergenChips .chip-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const allergen = btn.dataset.pfAllergen;
      const group = new Set(ALIAS_GROUPS[allergen] || [allergen]);
      const current = profileAllergenList();
      const pressed = btn.getAttribute("aria-pressed") === "true";
      const next = pressed
        ? current.filter((v) => !group.has(v))
        : [...current.filter((v) => !group.has(v)), allergen];
      $("pfAllergens").value = next.join(", ");
      syncProfileAllergenChips();
    });
  });
  $("profileForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!profile) return;
    const error = $("pfError");
    error.textContent = "";
    const dietInput = document.querySelector('input[name="pf-diet"]:checked');
    const budget = Number($("pfBudget").value);
    if (!Number.isFinite(budget) || budget < 1 || budget > 100000) {
      error.textContent = "Budget must be between ₹1 and ₹1,00,000."; $("pfBudget").focus(); return;
    }
    const button = $("profileSaveBtn");
    if (button.disabled) return;
    button.disabled = true;
    const label = button.textContent;
    button.textContent = "Saving…";
    try {
      const response = await api("/api/profile", {
        diet: dietInput ? dietInput.value : profile.diet,
        allergens: profileAllergenList(),
        budget,
      });
      const data = await response.json().catch(() => ({}));
      if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
      if (!response.ok) { error.textContent = data.error || "Could not save your profile."; return; }
      profile = { ...profile, ...data };
      renderProfile(profile);
      const cartResponse = await api("/api/cart");
      if (cartResponse.ok) showCart(await cartResponse.json());
      await Promise.all([loadSuggestions(), loadFavorites(), refreshBrowse()]);
      const removed = data.removed_from_cart || [];
      closeProfileEdit();
      toast(removed.length
        ? `Profile saved. Removed ${removed.join(", ")} from your cart because it no longer fits.`
        : "Profile preferences saved.", "success");
    } catch (_) {
      error.textContent = "Network error while saving your profile.";
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  });
}

// ---------- sidebar app menu (one section open at a time) ----------
function openSidebarMenu(id) {
  const menu = $(id);
  if (!menu || menu.open) return;
  document.querySelectorAll(".side-menu").forEach((other) => {
    if (other !== menu && other.open) other.open = false;
  });
  menu.open = true;
}

function bindSidebarMenus() {
  const menus = Array.from(document.querySelectorAll(".side-menu"));
  menus.forEach((menu) => {
    menu.addEventListener("toggle", () => {
      if (!menu.open) return;
      menus.forEach((other) => { if (other !== menu && other.open) other.open = false; });
    });
  });
}

const PLACEHOLDER_IMAGE = "/images/placeholder.svg";

function safeImagePath(value) {
  return typeof value === "string" && /^\/images\/[a-z0-9_]+\.(?:jpg|jpeg|png|svg)$/.test(value)
    ? value : PLACEHOLDER_IMAGE;
}

function createFoodPhoto(dish) {
  const wrap = el("div", "food-photo");
  const img = document.createElement("img");
  img.src = safeImagePath(dish.image);
  img.alt = `${dish.name} — representative image`;
  img.loading = "lazy";
  img.decoding = "async";
  img.addEventListener("error", () => {
    if (img.getAttribute("src") !== PLACEHOLDER_IMAGE) img.src = PLACEHOLDER_IMAGE;
  });
  wrap.append(img, el("span", "food-rep", "Representative image"));
  return wrap;
}

async function addDishToCart(dish, button) {
  if (button.disabled) return;
  button.disabled = true;
  const label = button.textContent;
  button.textContent = "Adding…";
  try {
    const response = await api("/api/cart/item", { dish_id: dish.dish_id, quantity: 1, mode: "add" });
    const result = await response.json().catch(() => ({}));
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    if (!response.ok) {
      if (response.status === 400 && /another restaurant/i.test(String(result.error || ""))) {
        const confirmed = await confirmDialog({
          title: "Replace your cart?",
          message: `Your cart already has dishes from another restaurant. Replace them with ${dish.name}?`,
          confirmLabel: "Replace cart",
          danger: true,
        });
        if (!confirmed) return;
        button.textContent = "Replacing…";
        const replaceResponse = await api("/api/cart/replace", { dish_id: dish.dish_id, quantity: 1 });
        const replaced = await replaceResponse.json().catch(() => ({}));
        if (replaceResponse.status === 401) { forceLogout("Session expired. Please log in again."); return; }
        if (!replaceResponse.ok) { toast(replaced.error || "Could not replace your cart.", "error"); return; }
        showCart(replaced);
        toast(`Cart replaced with ${dish.name}.`, "success");
        return;
      }
      toast(result.error || "Could not add that dish.", "error"); return;
    }
    showCart(result);
    toast(`${dish.name} added to your cart.`, "success");
  } catch (_) {
    toast("Network error while adding to cart.", "error");
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

function foodCard(dish, options = {}) {
  const card = el("article", "food-card");
  const photo = createFoodPhoto(dish);
  const saved = favoriteIds.has(dish.dish_id);
  const fav = el("button", "fav-btn", saved ? "❤️" : "🤍");
  fav.type = "button";
  fav.dataset.dishId = dish.dish_id;
  fav.dataset.dishName = dish.name;
  fav.setAttribute("aria-pressed", String(saved));
  fav.setAttribute("aria-label", saved ? `Remove ${dish.name} from favourites` : `Save ${dish.name} to favourites`);
  fav.title = saved ? "Remove from favourites" : "Save to favourites";
  fav.addEventListener("click", () => toggleFavorite(dish));
  photo.append(fav);
  card.append(photo);
  const body = el("div", "food-body");
  body.append(el("h4", "food-name", dish.name));
  body.append(el("p", "food-restaurant", dish.restaurant || ""));
  const meta = el("div", "food-meta");
  meta.append(el("span", "food-price", `₹${dish.price}`));
  meta.append(el("span", "", `⏱️ ${dish.eta_minutes} min`));
  meta.append(el("span", "", `⭐ ${dish.rating}`));
  if (dish.spice_level >= 4) meta.append(el("span", "food-spicy", "🌶️ spicy"));
  body.append(meta);
  const actions = el("div", "food-actions");
  if (options.askPrompt) {
    const ask = el("button", "btn ghost small food-ask", "Ask Genie");
    ask.type = "button";
    ask.dataset.prompt = options.askPrompt;
    actions.append(ask);
  }
  const add = el("button", "btn primary small food-add", "Add");
  add.type = "button";
  add.addEventListener("click", () => addDishToCart(dish, add));
  actions.append(add);
  body.append(actions);
  card.append(body);
  return card;
}

function restaurantCard(restaurant) {
  const card = el("article", "food-card restaurant-card");
  const photo = createFoodPhoto(restaurant);
  card.append(photo);
  const body = el("div", "food-body");
  body.append(el("h4", "food-name", restaurant.name || "Restaurant"));
  const sub = [restaurant.cuisine, restaurant.city].filter(Boolean).join(" · ");
  if (sub) body.append(el("p", "food-restaurant", sub));
  const meta = el("div", "food-meta");
  meta.append(el("span", "restaurant-rating", `⭐ ${restaurant.rating}`));
  body.append(meta);
  const actions = el("div", "food-actions");
  const view = el("button", "btn primary small restaurant-menu", "View menu");
  view.type = "button";
  view.addEventListener("click", () => {
    setView("browse");
    if (restaurant.restaurant_id) openBrowseMenu(restaurant.restaurant_id);
    else loadBrowseRestaurants();
  });
  actions.append(view);
  body.append(actions);
  card.append(body);
  return card;
}

function renderRestaurantsMessage(data) {
  const restaurants = Array.isArray(data && data.restaurants) ? data.restaurants : [];
  if (!restaurants.length) return;
  const msg = el("div", "msg bot cards-msg restaurants-msg");
  const avatar = el("div", "avatar", "🧞");
  avatar.setAttribute("aria-hidden", "true");
  const bubble = el("div", "bubble cards-bubble restaurants-bubble");
  const head = el("div", "cards-head");
  head.append(el("div", "cards-title", data.title || "Restaurants for you"));
  if (data.subtitle) head.append(el("div", "cards-subtitle", data.subtitle));
  bubble.append(head);
  const grid = el("div", "food-grid restaurant-grid");
  restaurants.forEach((restaurant) => grid.append(restaurantCard(restaurant)));
  bubble.append(grid);
  msg.append(avatar, bubble);
  $("chat").append(msg);
  scrollChat();
}

function renderCardsMessage(data) {
  const dishes = Array.isArray(data && data.dishes) ? data.dishes : [];
  if (!dishes.length) return;
  const msg = el("div", "msg bot cards-msg");
  const avatar = el("div", "avatar", "🧞");
  avatar.setAttribute("aria-hidden", "true");
  const bubble = el("div", "bubble cards-bubble");
  const head = el("div", "cards-head");
  head.append(el("div", "cards-title", data.title || "Picks from Genie"));
  if (data.subtitle) head.append(el("div", "cards-subtitle", data.subtitle));
  bubble.append(head);
  const grid = el("div", "food-grid");
  dishes.forEach((dish) => grid.append(foodCard(dish)));
  bubble.append(grid);
  msg.append(avatar, bubble);
  $("chat").append(msg);
  scrollChat();
}

async function loadSuggestions() {
  try {
    const response = await api("/api/suggestions");
    if (!response.ok) return;
    const data = await response.json();
    const wrap = $("suggestions");
    wrap.textContent = "";
    const label = data.label || "For you";
    $("mealLabel").textContent = `${MEAL_ICONS[data.meal] || "✨"} ${label} picks`;
    (data.suggestions || []).forEach((item) => {
      wrap.append(foodCard(item, { askPrompt: item.prompt }));
    });
    if (data.surprise_prompt) {
      const surprise = el("button", "suggestion surprise-chip");
      surprise.type = "button";
      surprise.dataset.prompt = data.surprise_prompt;
      surprise.textContent = "🎲 Surprise me";
      wrap.append(surprise);
    }
  } catch (_) { /* keep the static fallback chips */ }
}

// ---------- favourites ----------
function syncFavButtons() {
  document.querySelectorAll(".fav-btn").forEach((button) => {
    const saved = favoriteIds.has(button.dataset.dishId);
    const name = button.dataset.dishName || "dish";
    button.textContent = saved ? "❤️" : "🤍";
    button.setAttribute("aria-pressed", String(saved));
    button.setAttribute("aria-label", saved ? `Remove ${name} from favourites` : `Save ${name} to favourites`);
    button.title = saved ? "Remove from favourites" : "Save to favourites";
  });
}

function showFavorites(data) {
  favoriteIds.clear();
  const list = (data && data.favorites) || [];
  list.forEach((item) => favoriteIds.add(item.dish_id));
  const wrap = $("favorites");
  $("favCount").hidden = !list.length;
  $("favCount").textContent = String(list.length);
  syncFavButtons();
  wrap.textContent = "";
  if (!list.length) {
    wrap.append(el("p", "muted tiny center", "Tap 🤍 on any dish card to save it here."));
    return;
  }
  list.forEach((item) => {
    const row = el("div", "fav-item" + (item.available ? "" : " is-blocked"));
    const info = el("div", "fav-info");
    info.append(el("span", "fav-name", item.name));
    const sub = item.available
      ? `${item.restaurant} · ₹${item.price} · ⏱️ ${item.eta_minutes} min`
      : `Unavailable: ${item.reason}`;
    info.append(el("span", "fav-sub", sub));
    const actions = el("div", "fav-actions");
    if (item.available) {
      const add = el("button", "btn primary small", "Add");
      add.type = "button";
      add.addEventListener("click", () => addDishToCart(item, add));
      actions.append(add);
    }
    const remove = el("button", "remove-btn", "✕");
    remove.type = "button";
    remove.title = `Remove ${item.name} from favourites`;
    remove.setAttribute("aria-label", `Remove ${item.name} from favourites`);
    remove.addEventListener("click", () => toggleFavorite(item));
    actions.append(remove);
    row.append(info, actions);
    wrap.append(row);
  });
}

async function loadFavorites() {
  try {
    const response = await api("/api/favourites");
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    if (!response.ok) return;
    showFavorites(await response.json());
  } catch (_) { /* keep the current list */ }
}

async function toggleFavorite(dish) {
  const next = !favoriteIds.has(dish.dish_id);
  const buttons = Array.from(document.querySelectorAll(".fav-btn"))
    .filter((button) => button.dataset.dishId === dish.dish_id);
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const response = await api("/api/favourites", { dish_id: dish.dish_id, favorite: next });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    if (!response.ok) { toast(data.error || "Could not update favourites.", "error"); return; }
    showFavorites(data);
    toast(next ? `${dish.name} saved to favourites.` : `${dish.name} removed from favourites.`, next ? "success" : "info");
  } catch (_) {
    toast("Network error while updating favourites.", "error");
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
  }
}

// ---------- spending insights ----------
function renderInsights(data) {
  const wrap = $("insights");
  wrap.textContent = "";
  if (!data || !data.orders) {
    wrap.append(el("p", "muted tiny center", "No orders yet — your spending summary will appear here."));
    return;
  }
  const line = (label, value) => {
    const row = el("div", "insight-row");
    row.append(el("span", "insight-label", label));
    row.append(el("strong", "insight-value", value));
    return row;
  };
  const plural = (n) => `${n} order${n === 1 ? "" : "s"}`;
  wrap.append(line(`This month (${data.this_month.month})`, `₹${data.this_month.spent} · ${plural(data.this_month.orders)}`));
  wrap.append(line("Last 30 days", `₹${data.last_30_days.spent} · ${plural(data.last_30_days.orders)}`));
  wrap.append(line(`All time (${plural(data.orders)})`, `₹${data.total_spent}`));
  wrap.append(el("p", "muted tiny", `Average order ₹${data.average_order}`));
  if (data.top_dish) wrap.append(line("Top dish", `${data.top_dish.name} × ${data.top_dish.quantity}`));
  if (data.top_restaurant) wrap.append(line("Top restaurant", `${data.top_restaurant.name} · ₹${data.top_restaurant.spent}`));
}

async function loadInsights() {
  try {
    const response = await api("/api/insights");
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    if (!response.ok) return;
    renderInsights(await response.json());
  } catch (_) { /* keep the current summary */ }
}

const activeFilters = new Set();

function renderFilterBubble(data) {
  const labels = (data.filters || []).map((f) => f.label).join(" + ");
  const dishes = data.dishes || [];
  const msg = el("div", "msg bot filter-msg");
  const avatar = el("div", "avatar", "🧞");
  avatar.setAttribute("aria-hidden", "true");
  const bubble = el("div", "bubble filter-bubble");
  bubble.append(el("div", "filter-result-title", `⚡ ${labels || "Filters"} · ${dishes.length} safe dish${dishes.length === 1 ? "" : "es"}`));
  if (!dishes.length) {
    bubble.append(el("p", "muted", "No dishes match all of those filters right now. Try removing one."));
  } else {
    const grid = el("div", "food-grid");
    dishes.forEach((dish) => grid.append(foodCard(dish)));
    bubble.append(grid);
  }
  msg.append(avatar, bubble);
  $("chat").append(msg);
  scrollChat();
}

function bindFilters() {
  $("filterChips").addEventListener("click", async (event) => {
    const chip = event.target.closest(".filter-chip");
    if (!chip) return;
    const key = chip.dataset.filter;
    if (activeFilters.has(key)) activeFilters.delete(key); else activeFilters.add(key);
    chip.setAttribute("aria-pressed", String(activeFilters.has(key)));
    if (!activeFilters.size) return;
    const query = [...activeFilters].map((k) => `filter=${encodeURIComponent(k)}`).join("&");
    try {
      const response = await api(`/api/filters?${query}`);
      const data = await response.json().catch(() => ({}));
      if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
      if (!response.ok) { toast(data.error || "Could not apply filters.", "error"); return; }
      setView("chat");
      renderFilterBubble(data);
    } catch (_) {
      toast("Network error while filtering dishes.", "error");
    }
  });
}

// ---------- browse: real restaurant & menu view (works without the model) ----------
let currentView = "browse";
let browseState = { mode: "restaurants", restaurantId: null, query: "", initialized: false };
let browseSort = "recommended";
let browseTopOnly = false;
let browseRestaurantsCache = null;

function setView(view) {
  currentView = view === "chat" ? "chat" : "browse";
  const chat = currentView === "chat";
  $("browseView").hidden = chat;
  $("chatView").hidden = !chat;
  $("tabBrowse").classList.toggle("is-active", !chat);
  $("tabChat").classList.toggle("is-active", chat);
  $("tabBrowse").setAttribute("aria-pressed", String(!chat));
  $("tabChat").setAttribute("aria-pressed", String(chat));
  if (chat) {
    scrollChat();
    if (!$("message").disabled) $("message").focus();
  }
}

function browseHeading(title, subtitle) {
  $("browseTitle").textContent = title;
  $("browseSub").textContent = subtitle || "";
}

function browseNotice(message, extraClass) {
  const box = el("div", "browse-notice" + (extraClass ? " " + extraClass : ""));
  box.append(el("p", "", message));
  return box;
}

function browseBackButton() {
  const back = el("button", "btn ghost small browse-back", "← All restaurants");
  back.type = "button";
  back.addEventListener("click", () => loadBrowseRestaurants());
  return back;
}

function browseDishGrid(dishes) {
  const grid = el("div", "food-grid browse-grid");
  dishes.forEach((dish) => grid.append(foodCard(dish)));
  return grid;
}

function browseRestaurantCard(restaurant) {
  const count = Number(restaurant.safe_dish_count || 0);
  const card = el("article", "food-card restaurant-card browse-restaurant-card" + (count ? "" : " is-empty"));
  const photo = createFoodPhoto(restaurant);
  if (count) {
    const price = Number(restaurant.min_price || 0);
    photo.append(el("span", "rest-offer", price ? `Items from ₹${price}` : "Safe menu"));
  }
  card.append(photo);
  const body = el("div", "food-body");
  body.append(el("h4", "food-name", restaurant.name || "Restaurant"));
  const stats = el("div", "rest-stats");
  stats.append(el("span", "rest-rating", `★ ${Number(restaurant.rating || 0).toFixed(1)}`));
  if (count && restaurant.eta_minutes) stats.append(el("span", "rest-eta", `From ${restaurant.eta_minutes} min`));
  if (!count) stats.append(el("span", "rest-eta is-empty", "No safe dishes"));
  body.append(stats);
  const sub = [restaurant.cuisine, restaurant.city].filter(Boolean).join(" · ");
  if (sub) body.append(el("p", "food-restaurant", sub));
  const meta = el("div", "food-meta");
  meta.append(el("span", count ? "browse-count" : "browse-count is-empty",
    count ? `${count} dish${count === 1 ? "" : "es"} fit your profile` : "No dishes fit your profile"));
  body.append(meta);
  const actions = el("div", "food-actions");
  const view = el("button", "btn primary small", count ? "View menu" : "See menu");
  view.type = "button";
  view.addEventListener("click", () => openBrowseMenu(restaurant.restaurant_id));
  actions.append(view);
  body.append(actions);
  card.append(body);
  return card;
}

function renderBrowseRestaurantList() {
  const body = $("browseBody");
  if (!browseRestaurantsCache) return;
  const { restaurants, city, withSafe } = browseRestaurantsCache;
  body.textContent = "";
  let list = restaurants.slice();
  if (browseTopOnly) list = list.filter((r) => Number(r.rating || 0) >= 4.5);
  if (browseSort === "rating") {
    list.sort((a, b) => Number(b.rating || 0) - Number(a.rating || 0) || String(a.name).localeCompare(String(b.name)));
  } else if (browseSort === "name") {
    list.sort((a, b) => String(a.name).localeCompare(String(b.name)));
  }
  if (!list.length) {
    body.append(browseNotice(browseTopOnly
      ? "No open restaurants rated 4.5 or above match right now. Turn off “4.5+ only” to see all open restaurants."
      : "No open restaurants in your city right now. Try again a little later."));
    return;
  }
  browseHeading(`Top restaurants in ${city}`,
    `${restaurants.length} open restaurants · ${withSafe} with dishes that fit your diet and allergens`);
  const grid = el("div", "food-grid browse-grid restaurant-grid");
  list.forEach((r) => grid.append(browseRestaurantCard(r)));
  body.append(grid);
  if (browseTopOnly) {
    body.append(el("p", "muted tiny browse-filter-note",
      `Showing ${list.length} of ${restaurants.length} open restaurants rated 4.5 or higher.`));
  }
  body.append(el("p", "muted tiny browse-foot",
    "Every menu is filtered for your profile: dishes with your allergens or outside your diet are never shown. Images are representative."));
}

async function loadBrowseRestaurants() {
  browseState = { ...browseState, mode: "restaurants", restaurantId: null, query: "" };
  browseRestaurantsCache = null;
  if ($("browseTools")) $("browseTools").hidden = false;
  document.querySelectorAll("#categoryRail .choice").forEach((choice) => choice.classList.remove("is-active"));
  $("browseSearch").value = "";
  $("browseSearchClear").hidden = true;
  const body = $("browseBody");
  browseHeading("Top restaurants near you", "Loading open restaurants…");
  body.textContent = "";
  body.append(el("p", "browse-loading", "Loading open restaurants and menus…"));
  try {
    const response = await api("/api/restaurants");
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    body.textContent = "";
    if (!response.ok) {
      browseHeading("Restaurants", "");
      body.append(browseNotice(data.error || "Could not load restaurants."));
      return;
    }
    const restaurants = Array.isArray(data.restaurants) ? data.restaurants : [];
    const city = data.city || (profile && profile.city) || "your city";
    const withSafe = restaurants.filter((r) => Number(r.safe_dish_count || 0) > 0).length;
    updateCityLabels(city);
    browseRestaurantsCache = { restaurants, city, withSafe };
    renderBrowseRestaurantList();
  } catch (_) {
    body.textContent = "";
    browseHeading("Restaurants", "");
    body.append(browseNotice("Network error while loading restaurants. Please try again."));
  }
}

async function openBrowseMenu(restaurantId) {
  browseState = { ...browseState, mode: "menu", restaurantId, query: "" };
  browseRestaurantsCache = null;
  if ($("browseTools")) $("browseTools").hidden = true;
  document.querySelectorAll("#categoryRail .choice").forEach((choice) => choice.classList.remove("is-active"));
  $("browseSearch").value = "";
  $("browseSearchClear").hidden = true;
  const body = $("browseBody");
  browseHeading("Menu", "Loading menu…");
  body.textContent = "";
  body.append(el("p", "browse-loading", "Loading dishes…"));
  try {
    const response = await api(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu`);
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    body.textContent = "";
    if (!response.ok) {
      browseHeading("Menu", "");
      body.append(browseNotice(data.error || "Could not load that menu."));
      body.append(browseBackButton());
      return;
    }
    const restaurant = data.restaurant || {};
    const dishes = Array.isArray(data.dishes) ? data.dishes : [];
    const hidden = Number(data.hidden_for_safety || 0);
    browseHeading(restaurant.name || "Menu",
      [restaurant.cuisine, restaurant.city, `⭐ ${restaurant.rating}`].filter(Boolean).join(" · "));
    const bar = el("div", "browse-toolbar");
    bar.append(browseBackButton());
    if (profile && profile.budget) bar.append(el("span", "browse-budget", `Your order budget: ₹${profile.budget}`));
    body.append(bar);
    if (!dishes.length) {
      body.append(browseNotice(`None of the dishes at ${restaurant.name || "this restaurant"} fit your diet and allergens, so they are hidden for your safety. Try another restaurant.`, "is-warn"));
      return;
    }
    body.append(browseDishGrid(dishes));
    if (hidden) {
      body.append(el("p", "muted tiny browse-foot",
        `${hidden} dish${hidden === 1 ? " does" : "es do"} not fit your profile and ${hidden === 1 ? "is" : "are"} hidden for your safety.`));
    }
    body.append(el("p", "muted tiny browse-foot",
      "Add dishes to your cart, then review and place the order in chat."));
  } catch (_) {
    body.textContent = "";
    browseHeading("Menu", "");
    body.append(browseNotice("Network error while loading the menu. Please try again."));
    body.append(browseBackButton());
  }
}

async function runBrowseSearch(rawQuery) {
  const query = String(rawQuery || "").trim();
  if (!query) { await loadBrowseRestaurants(); return; }
  browseState = { ...browseState, mode: "search", restaurantId: null, query };
  browseRestaurantsCache = null;
  if ($("browseTools")) $("browseTools").hidden = true;
  document.querySelectorAll("#categoryRail .choice").forEach((choice) => {
    choice.classList.toggle("is-active", choice.dataset.query === query);
  });
  $("browseSearch").value = query;
  $("browseSearchClear").hidden = false;
  const body = $("browseBody");
  browseHeading(`Results for “${query}”`, "Searching menus…");
  body.textContent = "";
  body.append(el("p", "browse-loading", "Searching every open restaurant for you…"));
  try {
    const response = await api(`/api/search?q=${encodeURIComponent(query)}`);
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    body.textContent = "";
    if (!response.ok) {
      browseHeading(`Results for “${query}”`, "");
      body.append(browseNotice(data.error || "Search failed. Please try again."));
      return;
    }
    const dishes = Array.isArray(data.dishes) ? data.dishes : [];
    const advice = data.advice || null;
    const city = data.city || (profile && profile.city) || "your city";
    if (dishes.length) {
      browseHeading(`Results for “${query}”`,
        `${dishes.length} dish${dishes.length === 1 ? "" : "es"} match in ${city} · checked against your diet and allergens`);
      body.append(browseDishGrid(dishes));
      body.append(el("p", "muted tiny browse-foot",
        "Every dish shown is safe for your profile. Add to cart, then review the order in chat."));
      return;
    }
    const message = advice && advice.message
      ? advice.message : `Nothing named “${query}” is on an open menu in ${city}.`;
    browseHeading(`No matches for “${query}”`, `We checked every open menu in ${city} for your profile`);
    const notice = el("div", "browse-advice");
    notice.append(el("p", "", message));
    body.append(notice);
    const alternatives = advice && Array.isArray(advice.alternatives) ? advice.alternatives : [];
    if (alternatives.length) {
      body.append(el("h3", "browse-subhead", "Safe picks for you instead"));
      body.append(browseDishGrid(alternatives));
    } else {
      body.append(browseNotice("Try a different dish or browse the restaurants list."));
    }
    const bar = el("div", "browse-toolbar");
    bar.append(browseBackButton());
    body.append(bar);
  } catch (_) {
    body.textContent = "";
    browseHeading(`Results for “${query}”`, "");
    body.append(browseNotice("Network error while searching. Please try again."));
  }
}

function refreshBrowse() {
  if (browseState.mode === "menu" && browseState.restaurantId) {
    return openBrowseMenu(browseState.restaurantId);
  }
  if (browseState.mode === "search" && browseState.query) {
    return runBrowseSearch(browseState.query);
  }
  return loadBrowseRestaurants();
}

function bindBrowse() {
  $("tabBrowse").addEventListener("click", () => setView("browse"));
  $("tabChat").addEventListener("click", () => setView("chat"));
  $("browseAskBtn").addEventListener("click", () => setView("chat"));
  $("browseSearchForm").addEventListener("submit", (event) => {
    event.preventDefault();
    runBrowseSearch($("browseSearch").value);
  });
  $("browseSearch").addEventListener("input", () => {
    $("browseSearchClear").hidden = !$("browseSearch").value;
  });
  $("browseSearchClear").addEventListener("click", () => {
    $("browseSearch").value = "";
    $("browseSearchClear").hidden = true;
    document.querySelectorAll("#categoryRail .choice").forEach((choice) => choice.classList.remove("is-active"));
    loadBrowseRestaurants();
    $("browseSearch").focus();
  });
  const rail = $("categoryRail");
  if (rail) {
    rail.addEventListener("click", (event) => {
      const choice = event.target.closest(".choice");
      if (!choice || !choice.dataset.query) return;
      rail.querySelectorAll(".choice").forEach((other) => other.classList.toggle("is-active", other === choice));
      setView("browse");
      runBrowseSearch(choice.dataset.query);
      const card = $("browseView");
      if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }
  const tools = $("browseTools");
  if (tools) {
    tools.addEventListener("click", (event) => {
      const sortBtn = event.target.closest("[data-sort]");
      if (sortBtn) {
        browseSort = sortBtn.dataset.sort || "recommended";
        tools.querySelectorAll("[data-sort]").forEach((btn) => {
          const on = btn === sortBtn;
          btn.classList.toggle("is-active", on);
          btn.setAttribute("aria-pressed", String(on));
        });
        if (browseRestaurantsCache) renderBrowseRestaurantList();
        return;
      }
      const filterBtn = event.target.closest("[data-filter]");
      if (filterBtn) {
        browseTopOnly = !browseTopOnly;
        filterBtn.classList.toggle("is-active", browseTopOnly);
        filterBtn.setAttribute("aria-pressed", String(browseTopOnly));
        if (browseRestaurantsCache) renderBrowseRestaurantList();
      }
    });
  }
}

function bindStoreNav() {
  const on = (id, handler) => { const node = $(id); if (node) node.addEventListener("click", handler); };
  const openMenu = (id) => {
    setView("browse");
    openSidebarMenu(id);
    const menu = $(id);
    if (menu) menu.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };
  on("navSearch", () => {
    setView("browse");
    window.scrollTo({ top: 0, behavior: "smooth" });
    if ($("browseSearch")) $("browseSearch").focus();
  });
  on("navGroup", () => openMenu("menuGroup"));
  on("navSaved", () => openMenu("menuFavorites"));
  on("navOrders", () => openMenu("menuOrders"));
  on("navCart", () => openMenu("menuCart"));
  on("headerLocation", () => openMenu("menuLocation"));
}

// ---------- cart ----------
function showCart(cart) {
  const body = $("cart");
  body.textContent = "";
  const items = (cart && cart.items) || [];
  const count = items.reduce((sum, i) => sum + i.quantity, 0);
  $("cartCount").hidden = false;
  $("cartCount").textContent = count ? `${count} item${count > 1 ? "s" : ""}` : "0 items";
  updateCartNavCount(count);
  const restaurant = cart && cart.restaurant_name;
  $("cartRestaurant").hidden = !restaurant;
  $("cartRestaurant").textContent = restaurant ? `From ${restaurant}` : "";

  if (!items.length) {
    const empty = el("div", "cart-empty");
    empty.append(el("div", "cart-empty-icon", "🍽️"));
    empty.append(el("p", "", "Your cart is empty"));
    empty.append(el("p", "muted tiny", "Browse restaurants and add a dish, or ask Genie for a suggestion."));
    body.append(empty);
    $("cartFooter").hidden = true;
    return;
  }

  items.forEach((item) => {
    const row = el("div", "cart-item");
    const info = el("div", "ci-info");
    info.append(el("span", "ci-name", item.name));
    info.append(el("span", "ci-price", `₹${item.price} each · line ₹${item.price * item.quantity}`));

    const actions = el("div", "ci-actions");
    const dec = el("button", "qty-btn", "−");
    dec.type = "button"; dec.title = `Decrease ${item.name}`; dec.setAttribute("aria-label", `Decrease ${item.name}`);
    dec.addEventListener("click", () => changeQuantity(item.dish_id, item.quantity - 1));
    const qty = el("span", "qty", String(item.quantity));
    const inc = el("button", "qty-btn", "+");
    inc.type = "button"; inc.title = `Increase ${item.name}`; inc.setAttribute("aria-label", `Increase ${item.name}`);
    inc.addEventListener("click", () => changeQuantity(item.dish_id, item.quantity + 1));
    const remove = el("button", "remove-btn", "✕");
    remove.type = "button"; remove.title = `Remove ${item.name}`; remove.setAttribute("aria-label", `Remove ${item.name}`);
    remove.addEventListener("click", () => changeQuantity(item.dish_id, 0));
    actions.append(dec, qty, inc, remove);

    row.append(info, actions);
    body.append(row);
  });

  $("cartFooter").hidden = false;
  $("cartTotal").textContent = `₹${cart.total}`;
}

async function changeQuantity(dishId, quantity) {
  if (cartBusy) return;
  if (quantity > 50) { toast("Maximum 50 per dish.", "info"); return; }
  cartBusy = true;
  $("cart").classList.add("is-busy");
  try {
    const response = await api("/api/cart/item", { dish_id: dishId, quantity, mode: "set" });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    if (!response.ok) { toast(data.error || "Could not update cart.", "error"); return; }
    showCart(data);
  } catch (_) {
    toast("Network error while updating cart.", "error");
  } finally {
    cartBusy = false;
    $("cart").classList.remove("is-busy");
  }
}

// ---------- orders ----------
function isTerminal(status) {
  return status === "DELIVERED" || status === "CANCELLED";
}

function statusClass(status) {
  return "status-" + String(status || "").toLowerCase();
}

function renderOrders() {
  const wrap = $("orders");
  wrap.textContent = "";
  const list = [...ordersState.values()].sort((a, b) => b.order_id - a.order_id);
  $("ordersCount").hidden = !list.length;
  $("ordersCount").textContent = String(list.length);
  $("reorderBtn").hidden = !list.length;

  if (!list.length) {
    const empty = el("div", "orders-empty");
    empty.append(el("div", "orders-empty-icon", "📦"));
    empty.append(el("p", "", "No orders yet"));
    empty.append(el("p", "muted tiny", "Confirm a cart with Genie and its live status appears here."));
    wrap.append(empty);
    return;
  }
  list.forEach((order) => wrap.append(orderCard(order)));
}

function orderCard(order) {
  const card = el("article", "order-card");
  card.dataset.order = String(order.order_id);

  const top = el("div", "order-top");
  top.append(el("strong", "", `Order #${order.order_id}`));
  top.append(el("span", `status-pill ${statusClass(order.status)}`, STATUS_LABELS[order.status] || order.status));
  card.append(top);

  const items = order.items || [];
  if (order.restaurant_name) card.append(el("p", "order-restaurant muted tiny", order.restaurant_name));
  if (items.length) {
    const summary = items.map((i) => `${i.quantity} × ${i.name}`).join(", ");
    card.append(el("p", "order-items", summary));
  }

  if (order.status !== "CANCELLED") {
    const steps = el("div", "steps");
    const current = STATUS_ORDER.indexOf(order.status);
    STATUS_ORDER.forEach((status, index) => {
      const step = el("div", "step");
      if (current >= 0 && index < current) step.classList.add("done");
      if (current >= 0 && index === current) {
        step.classList.add("active");
        if (status === "DELIVERED") step.classList.add("done");
      }
      const dot = el("span", "step-dot");
      dot.setAttribute("aria-hidden", "true");
      step.append(dot, el("span", "step-label", STATUS_LABELS[status]));
      steps.append(step);
    });
    card.append(steps);
  }

  const bottom = el("div", "order-bottom");
  bottom.append(el("strong", "", order.total != null ? `₹${order.total}` : ""));
  if (order.status === "PLACED" || order.status === "ACCEPTED") {
    const cancel = el("button", "link-btn cancel-btn", "Cancel order");
    cancel.type = "button";
    cancel.dataset.order = String(order.order_id);
    bottom.append(cancel);
  }
  card.append(bottom);

  if (order.status === "DELIVERED") {
    const rating = order.rating;
    const chosen = rating ? rating.stars : 0;
    const rate = el("div", "order-rating");
    rate.dataset.rateOrder = String(order.order_id);
    rate.dataset.stars = String(chosen);
    const stars = el("div", "rating-stars");
    for (let n = 1; n <= 5; n += 1) {
      const star = el("button", "star-btn" + (n <= chosen ? " is-on" : ""), n <= chosen ? "★" : "☆");
      star.type = "button";
      star.dataset.star = String(n);
      star.setAttribute("aria-label", `${n} star${n > 1 ? "s" : ""} for order #${order.order_id}`);
      star.setAttribute("aria-pressed", String(Boolean(rating) && rating.stars === n));
      stars.append(star);
    }
    const note = el("input", "rating-note");
    note.type = "text";
    note.maxLength = 140;
    note.placeholder = "Add a short note (optional)";
    note.value = rating && rating.note ? rating.note : "";
    note.setAttribute("aria-label", `Rating note for order #${order.order_id}`);
    const save = el("button", "btn ghost small rating-save", rating ? "Update rating" : "Save rating");
    save.type = "button";
    rate.append(stars, note, save);
    if (rating) rate.append(el("p", "muted tiny rating-done", `You rated this order ${rating.stars}/5.`));
    card.append(rate);
  }
  return card;
}

function updateOrderStatus(orderId, status) {
  const order = ordersState.get(orderId) || { order_id: orderId, status, total: null, items: [] };
  const previous = order.status;
  order.status = status;
  ordersState.set(orderId, order);
  renderOrders();
  if (previous !== status) {
    if (status === "DELIVERED") toast(`Order #${orderId} delivered — enjoy! 🎉`, "success");
    if (status === "CANCELLED") toast(`Order #${orderId} cancelled.`, "info");
  }
  if (isTerminal(status)) stopTrack(orderId);
}

function stopTrack(orderId) {
  const controller = activeTracks.get(orderId);
  if (controller) {
    activeTracks.delete(orderId);
    controller.abort();
  }
}

async function trackOrder(orderId) {
  if (activeTracks.has(orderId) || !token) return;
  const controller = new AbortController();
  activeTracks.set(orderId, controller);
  try {
    const response = await fetch(`/api/orders/${orderId}/events`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    });
    if (!response.ok || !response.body) return;
    await readEvents(response, (event) => {
      if (event && event.status) updateOrderStatus(event.order_id ?? orderId, event.status);
    });
  } catch (error) {
    if (error && error.name === "AbortError") return;
  } finally {
    activeTracks.delete(orderId);
    const order = ordersState.get(orderId);
    if (!controller.signal.aborted && token && order && !isTerminal(order.status)) {
      setTimeout(() => {
        const latest = ordersState.get(orderId);
        if (token && latest && !isTerminal(latest.status)) trackOrder(orderId);
      }, 5000);
    }
  }
}

async function refreshOrders() {
  try {
    const response = await api("/api/orders");
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    if (!response.ok) return;
    const data = await response.json();
    ordersState.clear();
    (data.orders || []).forEach((order) => ordersState.set(order.order_id, order));
    renderOrders();
    ordersState.forEach((order, id) => { if (!isTerminal(order.status)) trackOrder(id); });
    loadInsights();
  } catch (_) { /* keep current list */ }
}

function bindLocation() {
  $("useLocation").addEventListener("click", () => {
    const button = $("useLocation");
    if (!navigator.geolocation) {
      toast("Location is not available in this browser.", "error");
      return;
    }
    button.disabled = true;
    button.textContent = "📍 Locating…";
    navigator.geolocation.getCurrentPosition(async (position) => {
      try {
        const response = await api("/api/location", {
          lat: position.coords.latitude, lng: position.coords.longitude,
        });
        const data = await response.json().catch(() => ({}));
        if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
        if (!response.ok) {
          toast(data.error || "Could not use that location.", "error");
          return;
        }
        if (data.city_changed) {
          toast(`Location set to ${data.city}. Cart cleared because the city changed.`, "info");
        } else {
          toast(`Location set to ${data.city} (${data.distance_km} km away). ETAs updated.`, "success");
        }
        await show();
      } catch (_) {
        toast("Network error while updating location.", "error");
      } finally {
        button.disabled = false;
        button.textContent = "📍 Use my location";
      }
    }, (error) => {
      button.disabled = false;
      button.textContent = "📍 Use my location";
      const messages = {
        1: "Location permission was blocked.",
        2: "Your location is unavailable.",
        3: "Location request timed out.",
      };
      toast(messages[error.code] || "Could not get your location.", "error");
    }, { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 });
  });
}

function bindOrders() {
  $("orders").addEventListener("click", async (event) => {
    const star = event.target.closest(".star-btn");
    if (star) {
      const box = star.closest(".order-rating");
      if (!box) return;
      const value = Number(star.dataset.star);
      box.dataset.stars = String(value);
      box.querySelectorAll(".star-btn").forEach((button) => {
        const on = Number(button.dataset.star) <= value;
        button.classList.toggle("is-on", on);
        button.textContent = on ? "★" : "☆";
      });
      box.querySelector(".rating-save")?.focus();
      return;
    }
    const saveRating = event.target.closest(".rating-save");
    if (saveRating) {
      const box = saveRating.closest(".order-rating");
      if (!box) return;
      const orderId = Number(box.dataset.rateOrder);
      const stars = Number(box.dataset.stars || 0);
      const note = box.querySelector(".rating-note")?.value.trim() || "";
      if (!stars) { toast("Choose 1 to 5 stars first.", "info"); return; }
      if (saveRating.disabled) return;
      saveRating.disabled = true;
      const label = saveRating.textContent;
      saveRating.textContent = "Saving…";
      try {
        const response = await api(`/api/orders/${orderId}/rating`, { stars, note });
        const data = await response.json().catch(() => ({}));
        if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
        if (!response.ok) { toast(data.error || "Could not save your rating.", "error"); return; }
        const order = ordersState.get(orderId);
        if (order) order.rating = { stars: data.stars, note: data.note };
        renderOrders();
        toast(`Thanks for rating order #${orderId}!`, "success");
      } catch (_) {
        toast("Network error while saving your rating.", "error");
      } finally {
        saveRating.disabled = false;
        saveRating.textContent = label;
      }
      return;
    }
    const button = event.target.closest(".cancel-btn");
    if (!button) return;
    const orderId = Number(button.dataset.order);
    if (!orderId) return;
    const confirmed = await confirmDialog({
      title: `Cancel order #${orderId}?`,
      message: "This cannot be undone. You will need to place a new order if you change your mind.",
      confirmLabel: "Cancel order",
      cancelLabel: "Keep order",
      danger: true,
    });
    if (!confirmed) return;
    button.disabled = true;
    try {
      const response = await api(`/api/orders/${orderId}/cancel`, {});
      const data = await response.json().catch(() => ({}));
      if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
      if (!response.ok) {
        toast(data.error || "Could not cancel this order.", "error");
        button.disabled = false;
        return;
      }
      updateOrderStatus(orderId, data.status || "CANCELLED");
      loadInsights();
    } catch (_) {
      toast("Network error while cancelling the order.", "error");
      button.disabled = false;
    }
  });
}

// ---------- group orders ----------
function groupIdFromPath() {
  const match = /^\/g\/([A-Za-z0-9_-]+)\/?$/.exec(location.pathname);
  return match ? match[1] : null;
}

function resetGroupView() {
  groupState = null;
  groupMenuDishes = [];
  groupDeadline = 0;
  $("groupPanel").hidden = true;
  $("groupPanel").textContent = "";
  $("groupIdle").hidden = false;
  $("groupCreate").hidden = true;
  $("groupStartBtn").hidden = false;
  $("groupBadge").hidden = true;
  if (groupIdFromPath()) history.replaceState({}, "", "/");
}

function formatCountdown(seconds) {
  const safe = Math.max(0, Math.floor(seconds));
  const m = Math.floor(safe / 60);
  const s = safe % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

async function groupRequest(path, body) {
  try {
    const response = body !== undefined ? await api(path, body) : await api(path);
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return null; }
    if (!response.ok) { toast(data.error || "Could not update the group order.", "error"); return null; }
    return data;
  } catch (_) {
    toast("Network error while updating the group order.", "error");
    return null;
  }
}

async function loadGroup(groupId, silent) {
  try {
    const response = await api(`/api/groups/${encodeURIComponent(groupId)}`);
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
    if (!response.ok) {
      if (!silent) toast(data.error || "Group order not found.", "error");
      if (groupIdFromPath()) history.replaceState({}, "", "/");
      resetGroupView();
      return;
    }
    let dishes = [];
    if (data.status === "OPEN" && data.is_member && !data.expired) {
      const menuResponse = await api(`/api/groups/${encodeURIComponent(groupId)}/menu`);
      if (menuResponse.ok) {
        const menu = await menuResponse.json().catch(() => ({}));
        dishes = menu.dishes || [];
      }
    }
    groupMenuDishes = dishes;
    renderGroup(data);
  } catch (_) {
    if (!silent) toast("Network error while loading the group order.", "error");
  }
}

function renderGroup(g) {
  groupState = g;
  groupDeadline = g.status === "OPEN" && g.expires_in_seconds > 0
    ? Date.now() + g.expires_in_seconds * 1000 : 0;
  $("groupIdle").hidden = true;
  const panel = $("groupPanel");
  panel.hidden = false;
  panel.textContent = "";

  const badge = $("groupBadge");
  badge.hidden = false;
  badge.textContent = g.status === "OPEN" ? "LIVE" : g.status;
  $("groupBadge").className = "badge";

  const top = el("div", "group-top");
  top.append(el("strong", "", g.restaurant_name || "Group order"));
  const pillClass = g.status === "OPEN" ? "status-open" : (g.status === "CONFIRMED" ? "status-delivered" : "status-cancelled");
  top.append(el("span", `status-pill ${pillClass}`, g.status === "OPEN" ? "LIVE" : g.status));
  panel.append(top);

  if (g.status === "OPEN") {
    const share = el("div", "group-share");
    const link = `${location.origin}${g.share_path}`;
    const input = el("input");
    input.type = "text";
    input.readOnly = true;
    input.value = link;
    input.setAttribute("aria-label", "Share link");
    const copy = el("button", "btn ghost small", "Copy");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(link);
        toast("Share link copied!", "success");
      } catch (_) {
        input.select();
        try {
          document.execCommand("copy");
          toast("Share link copied!", "success");
        } catch (_) {
          toast(`Copy this link: ${link}`, "info");
        }
      }
    });
    share.append(input, copy);
    panel.append(share);

    const meta = el("p", "group-meta");
    meta.append(document.createTextNode("⏳ Expires in "));
    const timer = el("span", "group-timer", formatCountdown(g.expires_in_seconds));
    timer.id = "groupExpiry";
    meta.append(timer);
    panel.append(meta);
  }

  const members = g.members || [];
  panel.append(el("p", "group-meta",
    `👥 ${members.length} member${members.length === 1 ? "" : "s"}: ${members.map((m) => m.email || `user ${m.user_id}`).join(", ")}`));

  if (g.status === "CONFIRMED") {
    panel.append(el("div", "group-done", `✅ Confirmed as order #${g.order_id}. Track it under Orders.`));
    const done = el("button", "btn ghost small wide", "Done — back to my orders");
    done.type = "button";
    done.addEventListener("click", () => {
      resetGroupView();
    });
    panel.append(done);
    return;
  }

  if (g.status === "EXPIRED") {
    panel.append(el("p", "group-note", "⏰ This share link has expired, so nobody can add dishes or confirm it."));
    const again = el("button", "btn ghost small wide", "Start a new group order");
    again.type = "button";
    again.addEventListener("click", () => {
      resetGroupView();
    });
    panel.append(again);
    return;
  }

  if (!g.is_member) {
    panel.append(el("p", "group-note", "Join to add your dishes. Every dish in this group must fit your diet and allergens too."));
    const join = el("button", "btn primary small wide", "Join group order");
    join.type = "button";
    join.addEventListener("click", async () => {
      join.disabled = true;
      const data = await groupRequest(`/api/groups/${encodeURIComponent(g.group_id)}/join`, {});
      if (data) {
        toast("You joined the group order.", "success");
        await loadGroup(g.group_id, true);
      } else {
        join.disabled = false;
      }
    });
    panel.append(join);
  }

  const items = g.items || [];
  if (items.length) {
    const list = el("div", "group-items");
    items.forEach((item) => {
      const row = el("div", "group-item");
      const main = el("div", "gi-main");
      main.append(el("span", "gi-name", `${item.quantity} × ${item.name}`));
      main.append(el("span", "gi-sub", `₹${item.line_total} · added by ${item.added_by}`));
      const controls = el("div", "gi-controls");
      const isMine = item.member_id === profile.user_id;
      if (g.is_member && isMine) {
        const dec = el("button", "qty-btn", "−");
        dec.type = "button";
        dec.setAttribute("aria-label", `Decrease ${item.name}`);
        dec.addEventListener("click", async () => {
          dec.disabled = true;
          const data = await groupRequest(`/api/groups/${encodeURIComponent(g.group_id)}/items`,
            { dish_id: item.dish_id, quantity: item.quantity - 1, mode: "set" });
          if (data) await loadGroup(g.group_id, true); else dec.disabled = false;
        });
        const inc = el("button", "qty-btn", "+");
        inc.type = "button";
        inc.setAttribute("aria-label", `Increase ${item.name}`);
        inc.addEventListener("click", async () => {
          inc.disabled = true;
          const data = await groupRequest(`/api/groups/${encodeURIComponent(g.group_id)}/items`,
            { dish_id: item.dish_id, quantity: item.quantity + 1, mode: "set" });
          if (data) await loadGroup(g.group_id, true); else inc.disabled = false;
        });
        controls.append(dec, inc);
      }
      if (g.is_owner || isMine) {
        const remove = el("button", "remove-btn", "✕");
        remove.type = "button";
        remove.setAttribute("aria-label", `Remove ${item.name}`);
        remove.addEventListener("click", async () => {
          remove.disabled = true;
          const data = await groupRequest(`/api/groups/${encodeURIComponent(g.group_id)}/items/remove`,
            { dish_id: item.dish_id, member_id: item.member_id });
          if (data) await loadGroup(g.group_id, true); else remove.disabled = false;
        });
        controls.append(remove);
      }
      row.append(main, controls);
      list.append(row);
    });
    panel.append(list);
    const total = el("div", "group-total");
    total.append(el("span", "", "Group total"));
    total.append(el("strong", "", `₹${g.total}`));
    panel.append(total);
    const shares = (g.shares || []).filter((s) => s.subtotal > 0);
    if (shares.length) {
      const split = el("div", "group-split");
      split.append(el("span", "group-split-title", "🧾 Bill split (each member's dishes)"));
      shares.forEach((s) => {
        const row = el("div", "split-row");
        row.append(el("span", "split-who", s.email || `user ${s.user_id}`));
        row.append(el("span", "split-amount", `₹${s.subtotal}`));
        split.append(row);
      });
      panel.append(split);
    }
  } else {
    panel.append(el("p", "group-meta", "No dishes yet. Add something from the menu."));
  }

  if ((g.issues || []).length) {
    const issues = el("div", "group-issues");
    issues.append(el("strong", "", "Blocked until fixed:"));
    g.issues.forEach((issue) => issues.append(el("span", "", `${issue.name}: ${issue.reason}`)));
    panel.append(issues);
  }
  if (g.restaurant_closed) {
    panel.append(el("p", "group-issues", "The restaurant is closed right now."));
  }

  if (g.is_member) {
    if (groupMenuDishes.length) {
      const addRow = el("div", "group-add-row");
      const select = el("select");
      select.setAttribute("aria-label", "Choose a dish safe for everyone");
      groupMenuDishes.forEach((dish) => {
        const option = el("option", "", `${dish.name} · ₹${dish.price}`);
        option.value = dish.dish_id;
        select.append(option);
      });
      const add = el("button", "btn primary small", "Add");
      add.type = "button";
      add.addEventListener("click", async () => {
        if (!select.value) return;
        add.disabled = true;
        const data = await groupRequest(`/api/groups/${encodeURIComponent(g.group_id)}/items`,
          { dish_id: select.value, quantity: 1, mode: "add" });
        if (data) {
          toast("Dish added to the group order.", "success");
          await loadGroup(g.group_id, true);
        } else {
          add.disabled = false;
        }
      });
      addRow.append(select, add);
      panel.append(addRow);
    } else {
      panel.append(el("p", "group-meta", "No dishes at this restaurant are safe for everyone in the group right now."));
    }
  }

  if (g.is_owner) {
    const confirm = el("button", "btn primary small wide",
      `✅ Confirm group order (₹${g.total})`);
    confirm.type = "button";
    confirm.disabled = !items.length || (g.issues || []).length > 0 || g.restaurant_closed;
    confirm.addEventListener("click", async () => {
      const highValue = g.total > 2000;
      const place = await confirmDialog({
        title: "Place this group order?",
        message: `Place this group order for ₹${g.total}? Every member's dishes will be ordered together.`,
        confirmLabel: `Place order (₹${g.total})`,
      });
      if (!place) return;
      if (highValue) {
        const second = await confirmDialog({
          title: "Confirm high-value group order",
          message: "This group order is above ₹2,000. Confirm a second time to place it?",
          confirmLabel: "Yes, place it",
          cancelLabel: "Go back",
          danger: true,
        });
        if (!second) return;
      }
      confirm.disabled = true;
      const data = await groupRequest(`/api/groups/${encodeURIComponent(g.group_id)}/confirm`,
        { confirm_high_value: highValue });
      if (data) {
        toast(`Group order #${data.order_id} placed! 🎉`, "success");
        refreshOrders();
        await loadGroup(g.group_id, true);
      } else {
        confirm.disabled = false;
      }
    });
    panel.append(confirm);
    panel.append(el("p", "muted tiny center", "Only you, the owner, can confirm. Friends can only add or remove dishes."));
  }
}

async function initGroupView() {
  const id = (groupState && groupState.group_id) || groupIdFromPath();
  if (id) {
    openSidebarMenu("menuGroup");
    await loadGroup(id, true);
  } else resetGroupView();
}

function tickGroupTimer() {
  if (!groupState || groupState.status !== "OPEN" || !groupDeadline) return;
  const left = Math.ceil((groupDeadline - Date.now()) / 1000);
  const timer = $("groupExpiry");
  if (timer) timer.textContent = formatCountdown(left);
  if (left <= 0) {
    groupDeadline = 0;
    const id = groupState.group_id;
    loadGroup(id, true);
  }
}

function bindGroup() {
  $("groupStartBtn").addEventListener("click", async () => {
    $("groupStartBtn").disabled = true;
    try {
      const response = await api("/api/restaurants");
      const data = await response.json().catch(() => ({}));
      if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
      if (!response.ok) { toast(data.error || "Could not load restaurants.", "error"); return; }
      const select = $("groupRestaurant");
      select.textContent = "";
      (data.restaurants || []).forEach((r) => {
        const option = el("option", "", `${r.name} · ${r.cuisine} · ⭐ ${r.rating}`);
        option.value = r.restaurant_id;
        select.append(option);
      });
      if (!select.options.length) { toast("No open restaurants in your city right now.", "info"); return; }
      $("groupStartBtn").hidden = true;
      $("groupCreate").hidden = false;
    } catch (_) {
      toast("Network error while loading restaurants.", "error");
    } finally {
      $("groupStartBtn").disabled = false;
    }
  });

  $("groupCancelBtn").addEventListener("click", () => {
    $("groupCreate").hidden = true;
    $("groupStartBtn").hidden = false;
  });

  $("groupCreateBtn").addEventListener("click", async () => {
    const button = $("groupCreateBtn");
    const restaurantId = $("groupRestaurant").value;
    if (!restaurantId) return;
    button.disabled = true;
    try {
      const data = await groupRequest("/api/groups", { restaurant_id: restaurantId });
      if (!data) return;
      toast("Group link created — share it with friends!", "success");
      history.replaceState({}, "", data.share_path);
      groupState = data;
      await loadGroup(data.group_id, true);
    } finally {
      button.disabled = false;
    }
  });

  setInterval(tickGroupTimer, 1000);
  setInterval(() => {
    if (token && groupState && groupState.status === "OPEN" && !document.hidden) {
      loadGroup(groupState.group_id, true);
    }
  }, 12000);
}

// ---------- chat ----------
let traceEl = null;
let traceTitle = null;
let traceBody = null;
let traceCount = 0;

function resetTrace() {
  traceEl = null;
  traceTitle = null;
  traceBody = null;
  traceCount = 0;
}

function scrollChat() {
  const chat = $("chat");
  chat.scrollTop = chat.scrollHeight;
}

function inlineText(parent, text) {
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) parent.append(document.createTextNode(text.slice(last, match.index)));
    const tokenText = match[0];
    if (tokenText.startsWith("**")) {
      parent.append(el("strong", "", tokenText.slice(2, -2)));
    } else {
      parent.append(el("code", "", tokenText.slice(1, -1)));
    }
    last = match.index + tokenText.length;
  }
  if (last < text.length) parent.append(document.createTextNode(text.slice(last)));
}

function splitTableRow(line) {
  let text = line.trim();
  if (text.startsWith("|")) text = text.slice(1);
  if (text.endsWith("|")) text = text.slice(0, -1);
  return text.split("|").map((cell) => cell.trim());
}

function isTableSeparator(line) {
  const trimmed = line.trim();
  if (!trimmed.includes("|") || !trimmed.includes("-")) return false;
  const cells = splitTableRow(trimmed);
  return cells.length > 0 && cells.every((cell) => /^:?-{2,}:?$/.test(cell));
}

function appendTable(container, lines, start) {
  const head = splitTableRow(lines[start]);
  const wrap = el("div", "md-table-wrap");
  const table = document.createElement("table");
  table.className = "md-table";
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  head.forEach((cell) => {
    const th = document.createElement("th");
    inlineText(th, cell);
    headRow.append(th);
  });
  thead.append(headRow);
  table.append(thead);
  const tbody = document.createElement("tbody");
  let cursor = start + 2;
  while (cursor < lines.length) {
    const rowText = lines[cursor].trim();
    if (!rowText || !rowText.includes("|") || isTableSeparator(rowText)) break;
    const cells = splitTableRow(rowText);
    const row = document.createElement("tr");
    head.forEach((_, column) => {
      const cell = document.createElement("td");
      inlineText(cell, cells[column] || "");
      row.append(cell);
    });
    tbody.append(row);
    cursor += 1;
  }
  if (tbody.children.length) table.append(tbody);
  wrap.append(table);
  container.append(wrap);
  return cursor;
}

function renderRich(container, text) {
  container.textContent = "";
  const lines = String(text).replace(/\r/g, "").split("\n");
  let lastWasGap = false;
  for (let index = 0; index < lines.length; index += 1) {
    const raw = lines[index];
    const trimmed = raw.trim();
    if (!trimmed) {
      if (!lastWasGap && index > 0 && index < lines.length - 1) {
        container.append(el("div", "md-gap"));
        lastWasGap = true;
      }
      continue;
    }
    // Models occasionally answer with a Markdown table; render it as a compact,
    // scrollable table instead of showing raw pipe characters in the bubble.
    if (index + 1 < lines.length && raw.includes("|") && isTableSeparator(lines[index + 1])) {
      const head = splitTableRow(raw);
      if (head.length >= 2) {
        lastWasGap = false;
        index = appendTable(container, lines, index) - 1;
        continue;
      }
    }
    lastWasGap = false;
    const heading = /^#{1,6}\s+/.exec(trimmed);
    if (heading) {
      const row = el("div", "md-heading");
      inlineText(row, trimmed.slice(heading[0].length));
      container.append(row);
      continue;
    }
    const bullet = /^[•\-*]\s+/.exec(trimmed);
    if (bullet) {
      const row = el("div", "md-bullet");
      row.append(el("span", "md-dot", "•"));
      const body = el("span");
      inlineText(body, trimmed.slice(bullet[0].length));
      row.append(body);
      container.append(row);
    } else {
      const row = el("div", "md-line");
      inlineText(row, raw);
      container.append(row);
    }
  }
}

function addUserMessage(text) {
  const msg = el("div", "msg user");
  msg.append(el("div", "bubble", text));
  $("chat").append(msg);
  scrollChat();
}

function addBotBubble() {
  const msg = el("div", "msg bot");
  const avatar = el("div", "avatar", "🧞");
  avatar.setAttribute("aria-hidden", "true");
  const bubble = el("div", "bubble");
  msg.append(avatar, bubble);
  $("chat").append(msg);
  scrollChat();
  return bubble;
}

function addBotMessage(text) {
  const bubble = addBotBubble();
  renderRich(bubble, text);
  return bubble;
}

function addTyping() {
  const msg = el("div", "msg bot");
  const avatar = el("div", "avatar", "🧞");
  avatar.setAttribute("aria-hidden", "true");
  const bubble = el("div", "bubble typing-bubble");
  bubble.setAttribute("aria-label", "Genie is typing");
  for (let i = 0; i < 3; i += 1) bubble.append(el("span"));
  msg.append(avatar, bubble);
  $("chat").append(msg);
  scrollChat();
  return msg;
}

function formatArgs(args) {
  if (!args || typeof args !== "object") return "";
  const parts = [];
  for (const [key, value] of Object.entries(args)) {
    if (value === null || value === undefined || value === "" || value === false) continue;
    if (Array.isArray(value) && !value.length) continue;
    let text = Array.isArray(value) ? value.join("/") : (typeof value === "object" ? JSON.stringify(value) : String(value));
    if (text === "{}") continue;
    parts.push(`${key}=${text}`);
    if (parts.join(", ").length > 72) break;
  }
  let out = parts.join(", ");
  if (out.length > 88) out = out.slice(0, 85) + "…";
  return out;
}

function addTraceRow(name, args, ok, detail) {
  const chat = $("chat");
  if (!traceEl) {
    traceEl = document.createElement("details");
    traceEl.className = "trace";
    traceEl.open = true;
    const summary = document.createElement("summary");
    summary.append(el("span", "trace-spark", "✨"));
    traceTitle = el("span", "trace-title", "Genie is working…");
    summary.append(traceTitle);
    traceBody = el("div", "trace-body");
    traceEl.append(summary, traceBody);
    chat.append(traceEl);
  }
  traceCount += 1;
  traceTitle.textContent = `Genie took ${traceCount} step${traceCount > 1 ? "s" : ""}`;

  const row = el("div", "trace-row" + (ok ? "" : " err"));
  row.append(el("span", "trace-status", ok ? "✓" : "✗"));
  const [emoji, label] = TOOL_LABELS[name] || ["🔧", name];
  row.append(el("span", "trace-name", `${emoji} ${label}`));
  const argsText = formatArgs(args);
  if (argsText) row.append(el("code", "trace-args", argsText));
  if (!ok && detail) row.append(el("div", "trace-detail", String(detail).slice(0, 280)));
  traceBody.append(row);
  scrollChat();
}

function setSending(sending) {
  const button = $("sendBtn");
  button.disabled = sending;
  button.textContent = sending ? "…" : "Send";
  $("suggestions").classList.toggle("is-disabled", sending);
}

function startChat() {
  const chat = $("chat");
  chat.textContent = "";
  chat.dataset.started = "1";
  resetTrace();
  const p = profile || {};
  const name = p.email ? p.email.split("@")[0] : "there";
  const diet = (DIET_LABELS[p.diet] || p.diet || "veg").replace(/^\S+\s/, "");
  const sample = p.diet === "veg" ? "spicy veg dinner under ₹350"
    : p.diet === "jain" ? "light jain dinner under ₹350" : "spicy dinner under ₹350";
  const allergenNote = p.allergens && p.allergens.length
    ? ` (skipping ${p.allergens.map((a) => String(a).replace(/_/g, " ")).join(", ")})`
    : "";
  addBotMessage(
    `Hi ${name}! 👋 I'm Genie, your food concierge.\n\n` +
    `Tell me what you're craving — a dish, cuisine, budget or mood — and I'll find safe picks for your ${diet} profile${allergenNote}. ` +
    `Try a suggested pick or quick filter in the sidebar, or ask something like **"${sample}"**. I'll always show a preview before placing an order.`
  );
}

async function sendMessage(rawText) {
  const fromInput = rawText === undefined || rawText === null;
  const text = String(fromInput ? $("message").value : rawText).trim();
  if (!text) return;
  if (busy) { toast("Genie is still replying — give it a moment.", "info"); return; }
  busy = true;
  setSending(true);
  if (fromInput) $("message").value = "";
  addUserMessage(text);
  resetTrace();
  const typing = addTyping();
  let bubble = null;
  let reply = "";
  let spoken = "";

  try {
    const response = await api("/api/chat", { message: text });
    if (response.status === 401) { typing.remove(); forceLogout("Session expired. Please log in again."); return; }
    if (!response.ok || !response.body) {
      let message = "Something went wrong. Please try again.";
      try { message = (await response.json()).error || message; } catch (_) { /* not json */ }
      typing.remove();
      addBotMessage(message);
      return;
    }
    await readEvents(response, (event) => {
      if (!event || !event.type) return;
      if (event.type === "text") {
        if (typing.isConnected) typing.remove();
        if (!bubble) bubble = addBotBubble();
        reply += event.text;
        spoken += event.text;
        renderRich(bubble, reply);
      } else if (event.type === "tool") {
        if (typing.isConnected) typing.remove();
        bubble = null;
        reply = "";
        addTraceRow(event.name, event.args, event.ok, event.detail);
      } else if (event.type === "cards") {
        if (typing.isConnected) typing.remove();
        bubble = null;
        reply = "";
        renderCardsMessage(event);
      } else if (event.type === "restaurants") {
        if (typing.isConnected) typing.remove();
        bubble = null;
        reply = "";
        renderRestaurantsMessage(event);
      } else if (event.type === "cart_swap") {
        const from = event.from_restaurant || "your previous restaurant";
        const to = event.to_restaurant || "the new restaurant";
        toast(`Cart replaced: ${from} → ${to}.`, "info");
      } else if (event.type === "cart") {
        showCart(event.cart || { items: [] });
      } else if (event.type === "order") {
        showCart({ items: [] });
        refreshOrders();
        toast(`Order #${event.order_id} placed! 🎉`, "success");
      }
      scrollChat();
    });
  } catch (_) {
    if (typing.isConnected) typing.remove();
    if (!bubble && !reply) addBotMessage("Network hiccup — please try sending that again.");
  } finally {
    if (typing.isConnected) typing.remove();
    if (traceEl) traceEl.open = false;
    busy = false;
    setSending(false);
    if ($("speak").checked && spoken.trim()) {
      try {
        speechSynthesis.cancel();
        speechSynthesis.speak(new SpeechSynthesisUtterance(spoken));
      } catch (_) { /* speech not available */ }
    }
    scrollChat();
  }
}

function bindChat() {
  $("send").addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage();
  });

  $("suggestions").addEventListener("click", (event) => {
    const button = event.target.closest("[data-prompt]");
    if (!button) return;
    setView("chat");
    sendMessage(button.dataset.prompt || button.textContent);
  });

  $("reviewBtn").addEventListener("click", () => {
    setView("chat");
    sendMessage("Review my cart and show the order preview.");
    $("message").focus();
  });

  $("reorderBtn").addEventListener("click", async () => {
    const button = $("reorderBtn");
    if (button.disabled) return;
    button.disabled = true;
    button.textContent = "Rebuilding your usual…";
    try {
      const response = await api("/api/reorder", {});
      const data = await response.json().catch(() => ({}));
      if (response.status === 401) { forceLogout("Session expired. Please log in again."); return; }
      if (!response.ok) { toast(data.error || "Could not reorder.", "error"); return; }
      showCart(data);
      const skipped = (data.skipped || []).length;
      toast(`Cart rebuilt from order #${data.from_order}.` +
        (skipped ? ` Skipped ${skipped} item${skipped > 1 ? "s" : ""} that no longer fit.` : ""),
        "success");
    } catch (_) {
      toast("Network error while reordering.", "error");
    } finally {
      button.disabled = false;
      button.textContent = "🔁 My usual — reorder my last meal";
    }
  });

  $("logout").addEventListener("click", () => {
    activeTracks.forEach((controller) => controller.abort());
    activeTracks.clear();
    sessionStorage.clear();
    location.reload();
  });
}

function bindSpeech() {
  const mic = $("mic");
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) { mic.hidden = true; return; }
  let recognizing = false;
  mic.addEventListener("click", () => {
    if (recognizing) return;
    let listener;
    try { listener = new Recognition(); } catch (_) { toast("Voice input is not available here.", "error"); return; }
    listener.lang = "en-IN";
    listener.interimResults = false;
    recognizing = true;
    mic.classList.add("listening");
    listener.onresult = (event) => {
      const transcript = event.results && event.results[0] && event.results[0][0] ? event.results[0][0].transcript : "";
      if (transcript) { $("message").value = transcript; $("message").focus(); }
    };
    listener.onerror = (event) => {
      const code = event && event.error;
      if (code === "not-allowed" || code === "service-not-allowed") toast("Microphone permission was blocked.", "error");
      else if (code && code !== "aborted" && code !== "no-speech") toast("Couldn't hear that — please try again.", "error");
    };
    listener.onend = () => { recognizing = false; mic.classList.remove("listening"); };
    try { listener.start(); } catch (_) { recognizing = false; mic.classList.remove("listening"); }
  });
}

// ---------- boot ----------
function init() {
  updateThemeButton();
  injectStructuredData();
  $("themeToggle").addEventListener("click", toggleTheme);
  setAuthMode("login");
  syncAllergenChips();
  bindAuth();
  bindBrowse();
  bindStoreNav();
  bindChat();
  bindOrders();
  bindLocation();
  bindProfile();
  bindSidebarMenus();
  bindFilters();
  bindGroup();
  bindSpeech();
  if (token) show(); else showAuth();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
else init();

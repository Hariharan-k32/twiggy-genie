// All text is inserted with textContent, never innerHTML, so menu data cannot run scripts.
const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("token");

function add(parent, cls, text) {
  const el = document.createElement("div");
  el.className = cls;
  el.textContent = text;
  parent.append(el);
  parent.scrollTop = parent.scrollHeight;
  return el;
}

async function api(path, body) {
  return fetch(path, {
    method: body ? "POST" : "GET",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: body ? JSON.stringify(body) : undefined,
  });
}

// EventSource cannot send an Authorization header, so read the stream with fetch.
async function events(response, onEvent) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const parts = buffer.split("\n\n");
    buffer = parts.pop();
    parts.forEach((p) => onEvent(JSON.parse(p.slice(6))));
  }
}

function showCart(cart) {
  $("cart").textContent = "";
  cart.items.forEach((i) => add($("cart"), "", `${i.quantity} × ${i.name} ₹${i.price * i.quantity}`));
  add($("cart"), "", cart.items.length ? `Total ₹${cart.total}` : "Empty");
}

async function show() {
  const response = await api("/api/cart");
  const ok = response.ok;
  $("auth").hidden = ok;
  $("app").hidden = !ok;
  if (ok) showCart(await response.json());
}

async function track(orderId) {
  const row = add($("orders"), "", `#${orderId}`);
  const response = await api(`/api/orders/${orderId}/events`);
  await events(response, (e) => {
    row.textContent = `#${orderId}: ${e.status}`;
    add($("chat"), "tool", `Order #${orderId} is ${e.status}`);
  });
}

$("auth").onsubmit = async (e) => {
  e.preventDefault();
  const mode = e.submitter.value;
  const body = { email: $("email").value, password: $("password").value };
  if (mode === "signup") {
    Object.assign(body, {
      city: $("city").value, diet: $("diet").value, address: $("address").value,
      budget: Number($("budget").value),
      allergens: $("allergens").value.split(",").map((a) => a.trim()).filter(Boolean),
    });
  }
  const response = await api(`/api/${mode}`, body);
  const data = await response.json();
  $("error").textContent = data.error || "";
  if (response.ok) {
    token = data.token;
    sessionStorage.setItem("token", token);
    show();
  }
};

$("send").onsubmit = async (e) => {
  e.preventDefault();
  const message = $("message").value.trim();
  if (!message) return;
  $("message").value = "";
  add($("chat"), "user", message);
  let bubble = null;
  let reply = "";
  const response = await api("/api/chat", { message });
  if (!response.ok) return add($("chat"), "bot", (await response.json()).error);
  await events(response, (event) => {
    if (event.type === "text") {
      bubble = bubble || add($("chat"), "bot", "");
      bubble.textContent += event.text;
      reply += event.text;
    } else if (event.type === "tool") {
      bubble = null;
      add($("chat"), "tool",
        `${event.ok ? "✓" : "✗"} ${event.name} ${JSON.stringify(event.args)} ${event.detail}`);
    } else if (event.type === "cart") showCart(event.cart);
    else if (event.type === "order") {
      showCart({ items: [] });
      track(event.order_id);
    }
    $("chat").scrollTop = $("chat").scrollHeight;
  });
  if ($("speak").checked) speechSynthesis.speak(new SpeechSynthesisUtterance(reply));
};

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
$("mic").hidden = !Recognition;
$("mic").onclick = () => {
  const listener = new Recognition();
  listener.lang = "en-IN";
  listener.onresult = (e) => { $("message").value = e.results[0][0].transcript; };
  listener.start();
};

$("logout").onclick = () => {
  sessionStorage.clear();
  location.reload();
};
show();

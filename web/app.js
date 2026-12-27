// The page: a chat with Genie on the left, the live ticket on the right. No framework, no build step.
// Everything from the server goes in through textContent, so a dish name can never become HTML.

const $ = (id) => document.getElementById(id);
const rupees = (n) => "₹" + Number(n).toLocaleString("en-IN");
const words = (list) => list.map((a) => a.replaceAll("_", " ")).join(", ");

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

// --- Talking to the server ---------------------------------------------------------------------

// Accounts use a cookie that scripts can't read. A guest has only a test token, kept for this tab.
const store = {
  get guest() { try { return sessionStorage.getItem("guest") || ""; } catch { return ""; } },
  set guest(token) { try { token ? sessionStorage.setItem("guest", token) : sessionStorage.removeItem("guest"); } catch { /* private mode */ } },
};
let guestToken = store.guest;

function request(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  if (guestToken) headers.Authorization = `Bearer ${guestToken}`;
  return fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
}

async function api(method, path, body) {
  let response;
  try {
    response = await request(method, path, body);
  } catch {
    throw new Error("Can't reach Twiggy. Check your connection and try again.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join(". ") : null;
    throw Object.assign(new Error(data.message || detail || "Something went wrong. Try again."), { status: response.status });
  }
  return data;
}

// Server-Sent Events over fetch, because EventSource can't POST or send a header.
async function listenTo(method, path, body, onEvent) {
  const response = await request(method, path, body);
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).message || "Something went wrong. Try again.");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const events = buffer.split("\n\n");
    buffer = events.pop();
    for (const event of events) if (event.startsWith("data: ")) onEvent(JSON.parse(event.slice(6)));
  }
}

// --- The fields that start a ticket: used on the first page and in the profile ------------------

let options = null;

function profileFields(holder, prefix, profile = {}) {
  const known = options.allergens;
  const mine = profile.allergens || [];
  const choice = (type, name, value, label, checked) =>
    el("label", { className: "choice" }, el("input", { type, name, value, checked }), el("span", { textContent: label }));
  const diets = Object.entries(options.diets).map(([value, label]) =>
    choice("radio", `${prefix}-diet`, value, label[0].toUpperCase() + label.slice(1), value === (profile.diet || "veg")));
  const never = known.map((a) => choice("checkbox", `${prefix}-never`, a, a.replace("_", " "), mine.includes(a)));
  const city = el("select", { id: `${prefix}-city` }, ...options.cities.map((c) => el("option", { textContent: c, selected: c === profile.city })));
  const input = (id, value, extra = {}) => el("input", { id: `${prefix}-${id}`, value: value ?? "", ...extra });

  holder.replaceChildren(el("div", { className: "fields" },
    el("div", { className: "pair" },
      el("label", { className: "field" }, "Name", input("name", profile.name, { autocomplete: "given-name", maxLength: 80 })),
      el("label", { className: "field" }, "City", city)),
    el("fieldset", {}, el("legend", { textContent: "Eats" }), el("div", { className: "choices" }, ...diets)),
    el("fieldset", { className: "never" }, el("legend", { textContent: "Never, because of an allergy" }), el("div", { className: "choices" }, ...never)),
    el("label", { className: "field" }, "Any other allergy", input("other", mine.filter((a) => !known.includes(a)).join(", "), { placeholder: "Such as fish, mushroom" })),
    prefix === "profile" && el("label", { className: "field" }, "Address", input("address", profile.address, { autocomplete: "street-address", maxLength: 200 })),
    prefix === "profile" && el("button", { type: "button", className: "second", textContent: "Use my location for delivery times", onclick: useLocation }),
    prefix === "profile" && el("label", { className: "field" }, "Budget for one order, in rupees", input("budget", profile.budget, { type: "number", min: 0, max: 100000, inputMode: "numeric", placeholder: "No limit" })),
  ));
}

function readFields(prefix) {
  const checked = (name) => [...document.querySelectorAll(`input[name="${prefix}-${name}"]:checked`)].map((i) => i.value);
  const other = $(`${prefix}-other`).value.split(",").map((a) => a.trim()).filter(Boolean);
  const body = { name: $(`${prefix}-name`).value, diet: checked("diet")[0], allergens: [...checked("never"), ...other], city: $(`${prefix}-city`).value };
  if (prefix === "profile") {
    body.address = $("profile-address").value || null;
    body.budget = $("profile-budget").value ? Number($("profile-budget").value) : null;
  }
  return body;
}

function showError(id, message) {
  $(id).textContent = message || "";
  $(id).hidden = !message;
}

// --- First page ----------------------------------------------------------------------------------

function showStart() {
  $("room").hidden = $("open-profile").hidden = $("read-aloud").hidden = true;
  $("start").hidden = false;
  profileFields($("start-fields"), "start");
}

function setMode(logIn) {
  $("start-form").classList.toggle("log-in-only", logIn);
  $("account-line").textContent = logIn ? "Log in to pick up where you left off." : "Or make an account, so Genie remembers your usual.";
  $("submit-start").textContent = logIn ? "Log in" : "Create account";
  $("switch-mode").textContent = logIn ? "I'm new here" : "I already have an account";
  $("password").autocomplete = logIn ? "current-password" : "new-password";
  showError("start-error");
}
$("switch-mode").onclick = () => setMode(!$("start-form").classList.contains("log-in-only"));

$("start-form").onsubmit = async (event) => {
  event.preventDefault();
  const logIn = $("start-form").classList.contains("log-in-only");
  const account = { email: $("email").value.trim(), password: $("password").value };
  if (!account.email || account.password.length < 8) return showError("start-error", "Enter an email, and a password of 8 characters or more.");
  try {
    guestToken = store.guest = "";
    enter(await api("POST", logIn ? "/api/login" : "/api/signup", logIn ? account : { ...account, ...readFields("start") }));
  } catch (e) {
    showError("start-error", e.message);
  }
};

$("guest").onclick = async () => {
  try {
    const made = await api("POST", "/api/eval/token", readFields("start"));
    guestToken = store.guest = made.token;
    enter(made.profile);
  } catch (e) {
    showError("start-error", e.message);
  }
};

// --- The ticket ----------------------------------------------------------------------------------

let profile = null;
let cart = { items: [], total: 0, warnings: [] };

const mark = (type) => {
  const label = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" }[type];
  const node = el("span", { className: `mark mark-${type}`, title: label });
  node.setAttribute("role", "img");
  node.setAttribute("aria-label", label);
  return node;
};

function ticketLine(item, changeable) {
  const line = el("li", { className: "ticket-line" },
    mark(item.veg_type),
    el("span", { className: "ticket-name", textContent: `${item.quantity} × ${item.name}` }),
    el("span", { className: "ticket-price", textContent: rupees(item.line_total) }));
  if (changeable) {
    const step = (amount, text, label) => {
      const button = el("button", { type: "button", textContent: text, onclick: () => setQuantity(item, item.quantity + amount) });
      button.setAttribute("aria-label", label);
      return button;
    };
    line.append(el("div", { className: "stepper" },
      step(-1, "−", `One less ${item.name}`), el("output", { textContent: item.quantity }), step(1, "+", `One more ${item.name}`)));
  }
  return line;
}

const neverLine = () => {
  const diet = options.diets[profile.diet];
  return `${diet[0].toUpperCase()}${diet.slice(1)}${profile.allergens.length ? `. No ${words(profile.allergens).replaceAll(", ", ", no ")}` : ""}`;
};

function showTicket(next) {
  const before = new Set(cart.items.map((i) => `${i.dish_id} ${i.quantity}`));
  cart = next;
  const open = $("ticket").classList.contains("open");
  const count = cart.items.reduce((sum, i) => sum + i.quantity, 0);
  const parts = [
    el("h2", { className: "ticket-place", textContent: cart.restaurant_name || "Your ticket" }),
    el("p", { className: "ticket-never", textContent: neverLine() }),
  ];
  if (cart.items.length) {
    const lines = cart.items.map((i) => {
      const line = ticketLine(i, true);
      if (!before.has(`${i.dish_id} ${i.quantity}`)) line.classList.add("fresh");
      return line;
    });
    parts.push(
      el("ul", { className: "ticket-lines" }, ...lines),
      el("p", { className: "ticket-total" }, el("span", { textContent: `Total, ${count} item${count > 1 ? "s" : ""}` }), el("span", { textContent: rupees(cart.total) })),
      el("p", { className: "ticket-note", textContent: `About ${cart.eta_minutes} minutes to ${profile.address}` }),
      ...cart.warnings.map((w) => el("p", { className: "ticket-warning", textContent: w })));
  } else {
    parts.push(el("p", { className: "ticket-empty", textContent: "Nothing written yet. Ask Genie for a dish, a price or a mood." }));
  }
  if (count) parts.push(el("button", { type: "button", className: "plain ticket-toggle", textContent: open ? "Close the ticket" : "Open the ticket",
    onclick: () => { $("ticket").classList.toggle("open"); showTicket(cart); } }));
  $("ticket").replaceChildren(...parts);
}

async function setQuantity(item, quantity) {
  try {
    showTicket(await api("PUT", `/api/cart/items/${item.dish_id}`, { quantity }));
  } catch (e) {
    addGenie().say(e.message);
  }
}

// --- The chat ------------------------------------------------------------------------------------

const TOOLS = {
  search_restaurants: "Searched the menus", get_menu: "Read a menu", add_to_cart: "Wrote it on the ticket",
  update_cart_item: "Changed the ticket", view_cart: "Read the ticket", preview_order: "Worked out the total",
  place_order: "Sent the ticket", track_order: "Checked the order", cancel_order: "Cancelled the order",
};
const RUNNING = {
  search_restaurants: "Searching the menus", get_menu: "Reading a menu", add_to_cart: "Writing it on the ticket",
  update_cart_item: "Changing the ticket", view_cart: "Reading the ticket", preview_order: "Working out the total",
  place_order: "Sending the ticket", track_order: "Checking the order", cancel_order: "Cancelling the order",
};

const toEnd = () => { $("log").scrollTop = $("log").scrollHeight; };

function addMine(text) {
  $("log").querySelectorAll(".offer").forEach((n) => n.remove()); // old buttons no longer apply
  $("log").append(el("p", { className: "mine", textContent: text }));
  toEnd();
}

// One reply from Genie. Steps go at the top, and text and slips follow in the order they arrive.
function addGenie() {
  const box = el("div", { className: "genie" });
  const steps = el("div", { className: "steps", hidden: true });
  const open = new Map();
  let text = null;
  box.append(steps);
  $("log").append(box);
  return {
    said: "",
    say(piece) {
      this.said += piece;
      if (!text) box.append((text = el("p", { className: "genie-text" })));
      text.textContent += piece;
      toEnd();
    },
    add(node) {
      text = null;
      box.append(node);
      toEnd();
    },
    step(event) {
      steps.hidden = false;
      const running = event.state === "running";
      const raw = Object.entries(event.args).map(([name, value]) => `${name}: ${JSON.stringify(value)}`).join(", ");
      const held = event.name === "place_order" && event.summary?.startsWith("Needs");
      const done = !event.ok ? "Not allowed" : held ? "Held the ticket" : TOOLS[event.name] || event.name;
      const node = el("details", { className: `step ${running ? "step-running" : event.ok ? "" : "step-refused"}` },
        el("summary", {}, el("span", {}, el("b", { textContent: running ? RUNNING[event.name] || event.name : done }),
          running ? "" : `: ${event.summary}`)),
        el("pre", { textContent: `${event.name}(${raw})${running ? "" : `, ${event.ms} ms`}` }));
      open.has(event.id) ? open.get(event.id).replaceWith(node) : steps.append(node);
      open.set(event.id, node);
      toEnd();
    },
    finish(event) {
      if (!event.tools) return;
      const cost = event.cost_usd ? `, $${event.cost_usd.toFixed(4)}` : "";
      const by = event.model ? `${event.model}` : "no model needed";
      steps.hidden = false;
      steps.append(el("p", { className: "meta", textContent: `${(event.ms / 1000).toFixed(1)} s, ${by}${cost}` }));
      toEnd();
    },
  };
}

const offer = (...buttons) => el("div", { className: "actions offer" }, ...buttons);
const reply = (label, text, className = "second") => el("button", { type: "button", className, textContent: label, onclick: () => send(text) });
const yesButtons = () => offer(reply("Yes, place it", "yes", "primary"), reply("Not yet", "no"));

function previewSlip(preview) {
  const { cart: view, address, reasons } = preview;
  return el("div", { className: "ticket slip" },
    el("h3", { className: "ticket-place", textContent: view.restaurant_name }),
    el("ul", { className: "ticket-lines" }, ...view.items.map((i) => ticketLine(i, false))),
    el("p", { className: "ticket-total" }, el("span", { textContent: "Total" }), el("span", { textContent: rupees(view.total) })),
    el("p", { className: "ticket-note", textContent: `About ${view.eta_minutes} minutes to ${address}` }),
    ...reasons.map((r) => el("p", { className: "ticket-warning", textContent: `${r} Genie will ask twice.` })),
    yesButtons());
}

// --- A placed order, updated live as the server pushes each status --------------------------------

const STEPS = [["PLACED", "Placed"], ["ACCEPTED", "Accepted"], ["PREPARING", "Cooking"], ["OUT_FOR_DELIVERY", "On the way"], ["DELIVERED", "Delivered"]];
const NEWS = {
  ACCEPTED: (o) => `${o.restaurant_name} accepted your order.`, PREPARING: (o) => `${o.restaurant_name} is cooking.`,
  OUT_FOR_DELIVERY: () => "Your food is on the way.", DELIVERED: () => "Delivered. Enjoy your food.",
  CANCELLED: () => "That order is cancelled.",
};

function orderSlip(order) {
  const slip = el("div", { className: "ticket slip" });
  let shown = null;
  const draw = (o) => {
    const at = STEPS.findIndex(([status]) => status === o.status);
    slip.replaceChildren(
      el("h3", { className: "ticket-place", textContent: o.restaurant_name }),
      el("p", { className: `stamp ${o.status === "CANCELLED" ? "stamp-off" : ""}`, textContent: at < 0 ? "Cancelled" : STEPS[at][1] }),
      el("ul", { className: "ticket-lines" }, ...o.items.map((i) => ticketLine(i, false))),
      el("p", { className: "ticket-total" }, el("span", { textContent: "Total" }), el("span", { textContent: rupees(o.total) })));
    if (at >= 0) {
      slip.append(el("ol", { className: "track" }, ...STEPS.map(([, label], i) =>
        el("li", { className: i < at ? "past" : i === at ? (at === 4 ? "now end" : "now") : "", textContent: label }))));
      if (at < 4) slip.append(el("p", { className: "ticket-note", textContent: "Demo clock: the whole trip takes five minutes." }));
    }
    if (o.can_cancel) {
      slip.append(el("div", { className: "actions" }, el("button", { type: "button", className: "second", textContent: "Cancel order",
        onclick: async (e) => { e.target.disabled = true; try { update(await api("POST", `/api/orders/${o.order_id}/cancel`)); } catch (x) { addGenie().say(x.message); } } })));
    }
  };
  const update = (o) => {
    if (o.status === shown) return;
    if (shown && NEWS[o.status]) addGenie().say(NEWS[o.status](o));
    shown = o.status;
    draw(o);
    toEnd();
  };
  update(order);
  if (!["DELIVERED", "CANCELLED"].includes(order.status)) follow(order.order_id, update);
  return slip;
}

async function follow(orderId, update) {
  for (let tries = 0; tries < 20; tries++) {
    let last = null;
    try {
      await listenTo("GET", `/api/orders/${orderId}/stream`, undefined, (e) => { if (e.type === "status") update((last = e.order)); });
      if (last && ["DELIVERED", "CANCELLED"].includes(last.status)) return;
    } catch { /* the connection dropped, so join again below */ }
    await new Promise((done) => setTimeout(done, 3000));
  }
}

// --- Sending a message ---------------------------------------------------------------------------

let busy = false;

async function send(text) {
  text = text.trim();
  if (!text || busy) return;
  busy = true;
  $("send").disabled = true;
  stopSpeaking();
  addMine(text);
  const genie = addGenie();
  let finished = false;
  try {
    await listenTo("POST", "/api/chat", { message: text }, (event) => {
      if (event.type === "text") genie.say(event.text);
      else if (event.type === "tool") genie.step(event);
      else if (event.type === "cart") showTicket(event.cart);
      else if (event.type === "preview") genie.add(previewSlip(event.preview));
      else if (event.type === "second_approval") genie.add(offer(reply("Yes, order it anyway", "yes", "primary"), reply("No, change it", "no")));
      else if (event.type === "choices" && event.options.length) genie.add(offer(...event.options.map((o) => reply(o, o))));
      else if (event.type === "order") genie.add(orderSlip(event.order));
      else if (event.type === "profile") refreshProfile();
      else if (event.type === "done") { finished = true; genie.finish(event); }
    });
    if (!finished) genie.say(" The connection dropped. Look at your ticket, then try again.");
    if (spokenLast || $("read-aloud").getAttribute("aria-pressed") === "true") speak(genie.said);
  } catch (e) {
    genie.say(e.message);
  }
  spokenLast = busy = false;
  $("send").disabled = false;
}

$("composer").onsubmit = (event) => {
  event.preventDefault();
  const text = $("message").value;
  if (busy || !text.trim()) return;
  $("message").value = "";
  grow();
  send(text);
};
const grow = () => { $("message").style.height = "auto"; $("message").style.height = `${$("message").scrollHeight}px`; };
$("message").oninput = grow;
$("message").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("composer").requestSubmit(); }
};

// --- Voice: the browser turns speech into text and text into speech -------------------------------

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let spokenLast = false;
let voiceLanguage = "en-IN";
let recognition = null;

const canRecord = !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);

if (Recognition || canRecord) {
  $("mic").hidden = $("mic-hint").hidden = false;

  const sheet = (on) => { $("listening").hidden = !on; $("listening").setAttribute("aria-hidden", String(!on)); };
  const step = (picking) => { $("voice-pick").hidden = !picking; $("voice-hold").hidden = picking; };
  // whisper-large-v3 works the language out from the audio, so nobody is asked. The browser's own
  // recogniser has to be told, so when there is no provider the sheet asks first.
  const whisper = () => canRecord && options.voice === "whisper";

  $("mic").onclick = () => {
    if (whisper()) { $("listening-text").textContent = "Hold the mic to speak"; step(false); }
    else step(true);
    sheet(true);
  };
  $("voice-close").onclick = () => stop();
  for (const button of document.querySelectorAll("#voice-pick [data-lang]")) {
    button.onclick = () => {
      voiceLanguage = button.dataset.lang;
      $("listening-text").textContent = "Hold the mic to speak";
      step(false);
    };
  }

  // --- Recording here, and whisper-large-v3 writes it down ---
  let stream = null;
  let recorder = null;

  const upload = async (blob) => {
    $("listening-text").textContent = "Writing it down\u2026";
    const headers = { "Content-Type": blob.type || "audio/webm" };
    if (guestToken) headers.Authorization = `Bearer ${guestToken}`;
    try {
      const response = await fetch("/api/transcribe", { method: "POST", headers, body: blob });
      const data = await response.json().catch(() => ({}));
      sheet(false);
      const said = (data.text || "").trim();
      if (!response.ok || !said) {
        addGenie().say(data.detail || data.message || "I couldn't make that out. Say it again, or type it.");
        return;
      }
      spokenLast = true;
      send(said);
    } catch {
      sheet(false);
      addGenie().say("I couldn't reach the speech service. Type it instead.");
    }
  };

  const record = async () => {
    if (recorder) return;
    try {
      stream = stream || (await navigator.mediaDevices.getUserMedia({ audio: true }));
    } catch {
      sheet(false);
      addGenie().say("The microphone is blocked. Allow it in your browser's site settings, or type instead.");
      return;
    }
    const pieces = [];
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (e) => { if (e.data.size) pieces.push(e.data); };
    recorder.onstop = () => {
      const type = recorder.mimeType || "audio/webm";
      recorder = null;
      const blob = new Blob(pieces, { type });
      if (blob.size < 1200) { sheet(false); return; } // a tap, not a sentence
      upload(blob);
    };
    recorder.start();
    $("listening-text").textContent = "Listening\u2026";
  };

  // --- Or the browser's own recogniser, when no provider is set ---
  // continuous:true keeps a pause in the middle of a sentence from ending the turn, which is what
  // cut "hey so... order a dosa" down to "Hey so".
  const listen = () => {
    if (recognition) return;
    stopSpeaking();
    recognition = Object.assign(new Recognition(), { lang: voiceLanguage, interimResults: true, continuous: true });
    let heard = "";
    recognition.onresult = (e) => {
      heard = [...e.results].map((r) => r[0].transcript).join("");
      $("message").value = heard;
      $("listening-text").textContent = heard || "Listening\u2026";
      grow();
    };
    recognition.onerror = (e) => {
      sheet(false);
      if (e.error === "not-allowed") addGenie().say("The microphone is blocked. Allow it in your browser's site settings, or type instead.");
    };
    recognition.onend = () => {
      recognition = null;
      $("hold-mic").setAttribute("aria-pressed", "false");
      sheet(false);
      if (heard.trim()) { $("message").value = ""; grow(); spokenLast = true; send(heard); }
    };
    $("hold-mic").setAttribute("aria-pressed", "true");
    try { recognition.start(); $("listening-text").textContent = "Listening\u2026"; }
    catch { recognition = null; sheet(false); }
  };

  const hold = () => { stopSpeaking(); whisper() ? record() : listen(); };
  const stop = () => {
    if (recorder && recorder.state !== "inactive") return recorder.stop();
    if (recognition) return recognition.stop();
    sheet(false);
  };

  $("hold-mic").onpointerdown = (e) => { e.preventDefault(); hold(); };
  $("hold-mic").onpointercancel = stop;
  // On the window, not the button: a finger lifted anywhere, or the tab losing focus, must still
  // end the turn. A sheet left open would cover the whole page.
  addEventListener("pointerup", () => { if (!$("listening").hidden) stop(); });
  addEventListener("blur", () => { if (!$("listening").hidden) stop(); });
  // Reachable by keyboard: hold the key, let go to send. Escape closes the sheet.
  $("hold-mic").onkeydown = (e) => { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); hold(); } };
  $("hold-mic").onkeyup = (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); stop(); } };
  addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("listening").hidden) stop(); });
}

function speak(text) {
  if (!window.speechSynthesis || !text.trim()) return;
  const clean = text.replace(/₹\s?([\d,]+)/g, "$1 rupees").replace(/×/g, "");
  speechSynthesis.speak(Object.assign(new SpeechSynthesisUtterance(clean), { lang: /[\u0900-\u097f]/.test(text) ? "hi-IN" : "en-IN" }));
}
const stopSpeaking = () => window.speechSynthesis?.cancel();
$("read-aloud").onclick = () => {
  const on = $("read-aloud").getAttribute("aria-pressed") !== "true";
  $("read-aloud").setAttribute("aria-pressed", String(on));
  if (!on) stopSpeaking();
};

// --- Profile ---------------------------------------------------------------------------------------

async function refreshProfile() {
  profile = await api("GET", "/api/me");
  showTicket(cart);
}

let place = null;
function useLocation(event) {
  const button = event.target;
  navigator.geolocation?.getCurrentPosition(
    ({ coords }) => { place = { lat: coords.latitude, lng: coords.longitude }; button.textContent = "Location added. Save to use it."; },
    () => { button.textContent = "Location is blocked in this browser"; });
}

$("open-profile").onclick = () => {
  place = null;
  profileFields($("profile-fields"), "profile", profile);
  showError("profile-error");
  $("token-line").hidden = true;
  $("mcp-url").textContent = `${location.origin}/mcp`;
  $("profile").showModal();
};
$("close-profile").onclick = () => $("profile").close();
$("profile-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    profile = await api("PATCH", "/api/me", { ...readFields("profile"), ...place });
    showTicket(await api("GET", "/api/cart"));
    $("profile").close();
  } catch (e) {
    showError("profile-error", e.message);
  }
};
$("make-token").onclick = async () => {
  try {
    $("token").textContent = (await api("POST", "/api/mcp-token")).token;
    $("token-line").hidden = false;
  } catch (e) {
    showError("profile-error", e.message);
  }
};
$("log-out").onclick = async () => {
  await api("POST", "/api/logout").catch(() => {});
  guestToken = store.guest = "";
  location.reload();
};

// --- Opening the room ------------------------------------------------------------------------------

async function enter(who) {
  profile = who;
  $("start").hidden = true;
  $("room").hidden = $("open-profile").hidden = false;
  $("read-aloud").hidden = !window.speechSynthesis;
  $("log").replaceChildren();
  const [view, past, orders] = await Promise.all([api("GET", "/api/cart"), api("GET", "/api/chat"), api("GET", "/api/orders")]);
  showTicket(view);
  for (const m of past) m.role === "user" ? addMine(m.content) : addGenie().say(m.content);
  const live = orders.find((o) => !["DELIVERED", "CANCELLED"].includes(o.status));
  if (live) addGenie().add(orderSlip(live));
  if (past.at(-1)?.kind === "preview" && view.items.length) addGenie().add(yesButtons());
  if (!past.length) {
    const hello = addGenie();
    hello.add(el("p", { className: "welcome", textContent: profile.name ? `${profile.name}, what do you feel like eating?` : "What do you feel like eating?" }));
    api("GET", "/api/ideas").then((ideas) => ideas.length && !$("log").querySelector(".mine") && hello.add(offer(...ideas.map((i) => reply(i.label, i.text))))).catch(() => {});
  }
  $("message").focus();
}

(async function open() {
  try {
    options = await api("GET", "/api/options");
    const who = await api("GET", "/api/me").catch((e) => { if (e.status === 401) return null; throw e; });
    who ? enter(who) : showStart();
  } catch (e) {
    document.body.append(el("p", { className: "form-error", textContent: e.message, style: "padding: 2rem" }));
  }
})();

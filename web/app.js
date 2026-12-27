"use strict";
const $ = (s) => document.querySelector(s);
const node = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "/static/icons.svg#" + name);
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}
document
  .querySelectorAll("[data-i]")
  .forEach((el) => el.append(icon(el.dataset.i)));
const action = (label, fn, cls) => {
  const btn = node("button", label, cls);
  btn.type = "button";
  btn.onclick = fn;
  return btn;
};
let token = sessionStorage.getItem("token"),
  profile,
  busy = false,
  voice = false,
  signup = false,
  toastTimer;
const guest = {
  city: "Bengaluru",
  diet: "veg",
  allergens: [],
  budget: 500,
  address: "City centre",
};
const diets = {
  veg: "Vegetarian",
  nonveg: "Non-veg",
  jain: "Jain",
  eggetarian: "Eggetarian",
};
const allergens = {
  dairy: "Dairy",
  egg: "Egg",
  gluten: "Gluten",
  peanut: "Peanut",
  shellfish: "Shellfish",
  soy: "Soy",
  tree_nut: "Tree nuts",
};
const modal = $("#modal"),
  thread = $("#thread"),
  input = $("#input");
function notify(msg) {
  clearTimeout(toastTimer);
  $("#toast").textContent = msg;
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 4500);
}
async function api(path, body, method, stream = false, signal) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = "Bearer " + token;
  const resp = await fetch("/api/" + path, {
    headers,
    method: method || (body ? "POST" : "GET"),
    body: body ? JSON.stringify(body) : undefined,
    signal,
  });
  if (!resp.ok) {
    const msg = await resp.json().catch(() => ({}));
    const err = new Error(msg.detail || "Request failed. Try again.");
    err.status = resp.status;
    throw err;
  }
  return stream ? resp : resp.json();
}
async function events(resp, callback) {
  const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += value;
    const parts = buffer.split("\n\n");
    buffer = parts.pop();
    for (const item of parts) {
      const [event, data] = item.split("\n");
      callback(event.slice(7), JSON.parse(data.slice(6)));
    }
  }
}
function drawProfile() {
  $("#city").textContent = profile.city;
  $("#diet").textContent = diets[profile.diet];
  $("#avoid").textContent =
    profile.allergens.map((a) => allergens[a]).join(", ") || "None selected";
  $("#budget").textContent = "₹" + profile.budget;
  $("#account span").textContent = sessionStorage.member
    ? "Sign out"
    : "Sign in";
  $("#account").setAttribute("aria-label", $("#account span").textContent);
}
function drawCart(cart) {
  const lines = $("#lines");
  lines.replaceChildren();
  const n = cart.items.reduce((s, i) => s + i.quantity, 0);
  $("#count").textContent = n + (n === 1 ? " item" : " items");
  $("#badge").textContent = n;
  $("#empty").hidden = !!n;
  if (!n) return;
  const r = node("div");
  r.append(
    node("strong", cart.restaurant.name),
    node("p", cart.eta_minutes + " min · " + profile.city),
  );
  lines.append(r);
  for (const item of cart.items) {
    const line = node("div");
    line.append(
      node("b", item.name),
      node(
        "small",
        [
          item.id,
          diets[item.veg_type] || "Egg",
          "Spice " + item.spice_level + "/5",
          ...item.allergens.map((a) => allergens[a]),
        ].join(" · "),
      ),
    );
    const row = node("section", undefined, "row"),
      quantity = node("div", undefined, "change");
    for (const i of [-1, 1]) {
      const next = item.quantity + i;
      const btn = action("", () =>
        ask(next ? "Make it " + next + " " + item.id : "Remove " + item.id),
      );
      btn.setAttribute(
        "aria-label",
        (i < 0 ? "Decrease " : "Increase ") + item.name,
      );
      btn.append(icon(i > 0 ? "plus" : next ? "minus" : "trash-2"));
      quantity.append(btn);
      if (i < 0) quantity.append(node("b", item.quantity));
    }
    row.append(quantity, node("strong", "₹" + item.subtotal));
    line.append(row);
    lines.append(line);
  }
  const total = node("div", undefined, "row");
  total.append(node("strong", "Total"), node("strong", "₹" + cart.total));
  lines.append(
    total,
    action("Review order", () => ask("Review cart"), "primary"),
    action("Share group order", shareCart, "share"),
  );
}
function bottom() {
  $("#scroll").scrollTop = $("#scroll").scrollHeight;
}
function offer(choices = []) {
  const el = $("#follow");
  el.replaceChildren();
  for (const [label, message, cls] of choices)
    el.append(action(label, () => ask(message), cls));
}
function finish(data, reply) {
  if (data.cart) drawCart(data.cart);
  if (data.order) track(data.order);
  if (data.kind === "preview" || data.kind === "reconfirm") {
    offer([
      [
        data.kind === "reconfirm" ? "Yes, confirm again" : "Yes, place order",
        "yes",
        "primary",
      ],
      ["Not yet", "no"],
    ]);
  } else if (data.kind === "ordered") {
    offer([
      ["Track order", "Track order"],
      ["Cancel order", "Cancel my order"],
    ]);
  } else if (data.kind === "blocked" || data.kind === "stop")
    offer([
      ["Review cart", "Review cart"],
      ["Clear cart", "Clear cart"],
    ]);
  if (data.suggestions) {
    const box = node("div", undefined, "suggestions");
    data.suggestions.forEach((d) =>
      box.append(
        action(d.name + " · ₹" + d.price + " · " + d.eta_minutes + " min", () =>
          ask("Add " + d.id),
        ),
      ),
    );
    reply.append(box);
  }
  if (voice && window.speechSynthesis) {
    const speech = new SpeechSynthesisUtterance(data.text);
    speech.lang = "en-IN";
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(speech);
  }
}
async function ask(message) {
  message = message.trim();
  if (!message || busy || !profile) return;
  document.body.classList.remove("show");
  modal.close();
  busy = true;
  $("#send").disabled = true;
  const controls = document.querySelectorAll(
    "#lines button, .suggestions button, #orders, [data-profile]",
  );
  controls.forEach((button) => (button.disabled = true));
  input.value = "";
  offer();
  $("#welcome").hidden = true;
  const reply = node("div", undefined, "reply");
  const mark = node("img");
  mark.src = "/static/genie.svg";
  mark.alt = "";
  const content = node("div"),
    trace = node("div", undefined, "trace"),
    text = node("p", "Checking…");
  content.append(node("strong", "Genie"), trace, text);
  reply.append(mark, content);
  thread.append(node("div", message, "user"), reply);
  bottom();
  let full = "",
    done = null;
  try {
    const response = await api("chat", { message }, "POST", true);
    await events(response, (event, data) => {
      if (event === "tool") {
        const pill = node(
          "span",
          data.name.replaceAll("_", " ") + " · " + data.detail,
          data.ok ? "" : "block",
        );
        pill.title = data.name + " · " + data.ms + " ms";
        trace.append(pill);
      } else if (event === "planner") {
        const label =
          data.source === "gemini"
            ? "Gemini"
            : data.source === "cache"
              ? "Gemini · cached"
              : data.reason === "limit"
                ? "Local search · AI limit"
                : "Local search";
        const pill = node("span", label);
        pill.title = data.tool
          ? "Selected " + data.tool
          : "Using local filters";
        trace.append(pill);
      } else if (event === "delta") {
        full += data;
        text.textContent = full;
      } else if (event === "done") {
        done = data;
        text.textContent = data.text;
      } else if (event === "error") throw new Error(data);
      bottom();
    });
    if (!done)
      throw new Error("Chat interrupted. Check your orders before retrying.");
  } catch (err) {
    text.textContent = err.message;
  } finally {
    try {
      // A preview already contains the authoritative cart. Refresh other turns
      // before publishing the next actions so a quick tap cannot be lost.
      if (!done?.cart) drawCart(await api("view_cart", {}));
    } catch (e) {
      notify(e.message);
    }
    busy = false;
    controls.forEach((button) => (button.disabled = false));
    $("#send").disabled = false;
    if (done) finish(done, content);
    bottom();
    if (innerWidth > 800) input.focus();
  }
}
$("#composer").onsubmit = (e) => {
  e.preventDefault();
  ask(input.value);
};
document
  .querySelectorAll("[data-ask]")
  .forEach((b) => (b.onclick = () => ask(b.dataset.ask)));
$("#mobileCart").onclick = () => document.body.classList.toggle("show");
$("#hideCart").onclick = () => document.body.classList.remove("show");
const trackers = new Map();
async function track(order) {
  if (trackers.has(order.order_id)) return;
  const status = node("div", undefined, "progress"),
    line = node("span");
  status.append(icon("bike"), line);
  thread.append(status);
  trackers.set(order.order_id, status);
  const paint = (o) => {
    line.textContent =
      o.restaurant.name +
      " · " +
      o.status.replaceAll("_", " ").toLowerCase() +
      " · ₹" +
      o.total;
  };
  paint(order);
  bottom();
  if (["CANCELLED", "DELIVERED"].includes(order.status)) return;
  try {
    const response = await api(
      "orders/" + order.order_id + "/events",
      null,
      "GET",
      true,
    );
    await events(response, (_, o) => paint(o));
  } catch {
    line.textContent = "Tracking paused. Open Orders for the current status.";
    trackers.delete(order.order_id);
  }
}
function openPanel(id, title) {
  for (const key of ["profileForm", "auth", "history", "group"])
    $("#" + key).hidden = id !== key;
  $("#title").textContent = title;
  $("#error").textContent = "";
  if (!modal.open) modal.showModal();
}
$("#close").onclick = () => modal.close();
for (const [value, label] of Object.entries(allergens)) {
  const control = node("input");
  control.type = "checkbox";
  control.name = "allergens";
  control.value = value;
  const wrap = node("label");
  wrap.append(control, label);
  $("#allergies").append(wrap);
}
document.querySelectorAll("[data-profile]").forEach(
  (btn) =>
    (btn.onclick = () => {
      if (!profile || busy) return;
      const form = $("#profileForm");
      for (const name of ["city", "address", "lat", "lng", "diet", "budget"])
        form.elements[name].value = profile[name] ?? "";
      form
        .querySelectorAll("[name=allergens]")
        .forEach((c) => (c.checked = profile.allergens.includes(c.value)));
      openPanel("profileForm", "Delivery & preferences");
    }),
);
$("#profileForm").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const data = Object.fromEntries(f);
  data.allergens = f.getAll("allergens");
  data.budget = Number(data.budget);
  for (const k of ["lat", "lng"]) data[k] = data[k] ? Number(data[k]) : null;
  try {
    await api("profile", data, "PUT");
    location.reload();
  } catch (e) {
    $("#error").textContent = e.message;
  }
};
function authPanel() {
  openPanel("auth", signup ? "Create an account" : "Welcome back");
  $("#authSubmit").textContent = signup ? "Create account" : "Sign in";
  $("#toggleAuth").textContent = signup
    ? "I already have an account"
    : "Create an account";
  $("#authNote").textContent = signup
    ? "Start with your current preferences and an empty cart."
    : "Sign in to access saved preferences and orders. Guest carts stay separate.";
  $("#auth input[type=password]").autocomplete = signup
    ? "new-password"
    : "current-password";
}
$("#toggleAuth").onclick = () => {
  signup = !signup;
  authPanel();
};
$("#account").onclick = async () => {
  if (busy) return;
  if (sessionStorage.member) {
    try {
      await api("logout", {});
    } catch (e) {
      notify(e.message);
    }
    sessionStorage.removeItem("token");
    sessionStorage.removeItem("member");
    location.reload();
  } else {
    signup = false;
    authPanel();
  }
};
$("#auth").onsubmit = async (e) => {
  e.preventDefault();
  const data = Object.fromEntries(new FormData(e.target));
  if (signup) data.profile = profile;
  try {
    const result = await api(signup ? "signup" : "login", data);
    sessionStorage.token = result.token;
    sessionStorage.member = "1";
    location.reload();
  } catch (err) {
    $("#error").textContent = err.message;
  }
};
$("#orders").onclick = async () => {
  if (busy) return;
  const history = $("#history");
  history.replaceChildren();
  openPanel("history", "Your orders");
  try {
    const orders = await api("orders");
    if (!orders.length)
      history.append(node("p", "You haven’t placed any orders yet."));
    orders.forEach((o, i) => {
      const row = node("div");
      row.append(
        node("strong", o.restaurant.name + " · ₹" + o.total),
        node("p", o.items.map((x) => x.quantity + " × " + x.name).join(", ")),
        node("small", o.status.replaceAll("_", " ") + " · " + o.order_id),
      );
      row.append(node("br"));
      if (!["DELIVERED", "CANCELLED"].includes(o.status))
        row.append(action("Track", () => ask("Track " + o.order_id)));
      if (["PLACED", "ACCEPTED"].includes(o.status))
        row.append(action("Cancel", () => ask("Cancel " + o.order_id)));
      if (i === 0 && o.status !== "CANCELLED" && o.city === profile.city)
        row.append(action("Order again", () => ask("Reorder")));
      history.append(row);
    });
  } catch (e) {
    $("#error").textContent = e.message;
  }
};
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Recognition) {
  const mic = $("#mic");
  mic.hidden = false;
  mic.onclick = () => {
    const recognition = new Recognition();
    recognition.lang = "en-IN";
    recognition.onresult = (e) => {
      input.value = e.results[0][0].transcript;
      input.focus();
    };
    recognition.onerror = () =>
      notify("Dictation unavailable. Please type your request.");
    recognition.onend = () => mic.classList.remove("on");
    recognition.start();
    mic.classList.add("on");
  };
}
$("#read").hidden = !window.speechSynthesis;
$("#read").onclick = () => {
  voice = !voice;
  $("#read span").textContent = voice ? "On" : "Off";
  if (!voice) window.speechSynthesis.cancel();
};
// A URL fragment keeps the invitation out of HTTP request URLs and access logs.
let groupPoll;
async function shareCart() {
  if (busy) return;
  openPanel("group", "Share group order");
  const box = $("#group");
  box.replaceChildren(node("p", "Creating a link…"));
  try {
    const link = await api("group", {});
    const field = node("input");
    field.readOnly = true;
    field.setAttribute("aria-label", "Group order link");
    field.value = location.origin + "/#group=" + link.invite;
    const copy = action(
      "Copy link",
      async () => {
        field.select();
        try {
          await navigator.clipboard.writeText(field.value);
          copy.textContent = "Copied";
        } catch {
          copy.textContent = "Select and copy the link above";
        }
      },
      "primary",
    );
    const stop = action("Stop sharing", async () => {
      try {
        await api("group", null, "DELETE");
        clearInterval(groupPoll);
        modal.close();
        notify("Sharing stopped.");
      } catch (e) {
        $("#error").textContent = e.message;
      }
    });
    const info = node(
      "p",
      "Anyone with this link can add dishes for 15 minutes. Only you can confirm. Editing your cart or creating a new link ends this invitation.",
    );
    box.replaceChildren(info, field, copy, stop);
    const until = Date.now() + 900000;
    clearInterval(groupPoll);
    const timer = setInterval(async () => {
      if (Date.now() > until) return clearInterval(timer);
      if (busy || document.hidden) return;
      try {
        const cart = await api("view_cart", {});
        if (busy || groupPoll !== timer || cart.version === link.version)
          return;
        link.version = cart.version;
        drawCart(cart);
        if (!cart.items.length) return clearInterval(timer);
        offer([["Review cart", "Review cart"]]);
        info.textContent =
          "Cart updated. Review the new total before confirming.";
        notify(info.textContent);
      } catch {
        clearInterval(timer);
      }
    }, 4000);
    groupPoll = timer;
  } catch (e) {
    box.replaceChildren();
    $("#error").textContent = e.message;
  }
}

async function openInvite(invite) {
  openPanel("group", "Join group order");
  const box = $("#group");
  box.replaceChildren(node("p", "Fetching the shared menu…"));
  function renderMenu(menu, notice) {
    box.replaceChildren(node("strong", menu.restaurant), node("p", notice));
    if (!menu.dishes.length)
      box.append(
        node("p", "No more dishes fit the host’s budget and preferences."),
      );
    for (const dish of menu.dishes) {
      const button = action("Add · ₹" + dish.price, async () => {
        button.disabled = true;
        $("#error").textContent = "";
        try {
          const next = await api("group/add", {
            invite,
            version: menu.version,
            dish_id: dish.id,
          });
          renderMenu(
            next,
            "Added " + dish.name + ". The host will review and confirm.",
          );
          box.parentElement.scrollTop = 0;
        } catch (e) {
          $("#error").textContent = e.message;
          button.disabled = false;
          if (e.status === 409) await openInvite(invite);
        }
      });
      const row = node("div", undefined, "row");
      const description = node("div");
      description.append(
        node("b", dish.name),
        node(
          "small",
          [
            diets[dish.veg_type] || "Egg",
            ...dish.allergens.map((a) => allergens[a]),
          ].join(" · "),
        ),
      );
      row.append(description, button);
      box.append(row);
    }
  }
  try {
    renderMenu(
      await api("group/menu", { invite }),
      "Choose for the host’s cart. Check dish labels yourself. Your own profile filters do not apply.",
    );
  } catch (e) {
    box.replaceChildren(node("p", e.message));
  }
}

// All supported cities follow India Standard Time.
const hour = Number(
  new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    hourCycle: "h23",
  }).format(new Date()),
);
const meal =
  hour >= 5 && hour < 11
    ? "breakfast"
    : hour >= 11 && hour < 16
      ? "lunch"
      : "dinner";
$("#mealIdea span").firstChild.textContent = "A light " + meal;
$("#mealIdea").dataset.ask = "Find me a light " + meal + ", fastest first";

async function start() {
  try {
    if (token) profile = await api("profile");
    else {
      token = (await api("eval/token", guest)).token;
      sessionStorage.token = token;
      profile = await api("profile");
    }
    drawProfile();
    const match = location.hash.match(/^#group=([a-zA-Z0-9_-]{43})$/);
    if (match) {
      history.replaceState(null, "", location.pathname);
      await openInvite(match[1]);
    }
    const cart = await api("view_cart", {});
    drawCart(cart);
    if (cart.items.length)
      offer([
        ["Review cart", "Review cart"],
        ["Clear cart", "Clear cart"],
      ]);
  } catch (e) {
    if (token && e.status === 401) {
      sessionStorage.removeItem("token");
      sessionStorage.removeItem("member");
      token = null;
      return start();
    }
    notify(e.message);
  }
}
start();

function fitInput() {
  input.placeholder =
    innerWidth < 650
      ? "Ask Genie for a dish…"
      : "Ask Genie for a dish, a budget or a craving…";
}
fitInput();
window.addEventListener("resize", fitInput);

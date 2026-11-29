// Shell wiring: theme, login gate, nav, router, status chip.

import { $, el, fill, icon } from "./core/dom.js";
import { api, getKey, setKey, probe, on as onApi } from "./core/api.js";
import { toast } from "./core/toast.js";
import * as router from "./core/router.js";
import * as theme from "./core/theme.js";
import * as i18n from "./core/i18n.js";
import * as caps from "./core/caps.js";
import * as updates from "./core/updates.js";
import * as notifications from "./core/notifications.js";
import { ICONS } from "./core/icons.js";
const t = i18n.t;

let gatewayReachable = false;

// True once a key has been accepted. Guards the auth handler so the probe at
// startup cannot report a rejection for a key the user never entered.
let signedIn = false;

// Order here is the order in the sidebar. group/title are i18n keys: the
// router titles are looked up per route as "topbar.title.<name>", the group
// label as "nav.group.<group>".
const SECTIONS = [
  { group: "operate", items: [
    { name: "accounts", icon: "accounts", poll: 6000,
      load: () => import("./views/accounts.js") },
    { name: "models", icon: "models", poll: 8000,
      load: () => import("./views/models.js") },
    { name: "credits", icon: "bolt", poll: 0,
      load: () => import("./views/credits.js") },
    { title: "Generator", navKey: "nav.item.generator", icon: "bolt", children: [
      { name: "generator", title: "Manual signup", navKey: "nav.item.manual_signup", poll: 3000, load: () => import("./views/generator.js") },
      { name: "generator/auto", title: "Auto Generate", navKey: "nav.item.auto_generate", poll: 3000, load: () => import("./views/auto-generate.js") },
      { name: "generator/mail", title: "Email setup", navKey: "nav.item.email_setup", load: () => import("./views/generator/mail.js") },
    ] },
    { title: "IP Routes", navKey: "nav.item.ip_routes", icon: "swap", children: [
      { name: "proxy", title: "Proxy pool", navKey: "nav.item.proxy_pool", poll: 3000, load: () => import("./views/proxy.js") },
      ...[["psiphon", "Psiphon"], ["surfshark", "Surfshark"]].map(([provider, title]) => ({
        name: "ip-routes/" + provider, title, navKey: "nav.item." + provider, poll: 3000,
        load: async () => {
          const { mountProvider } = await import("./views/generator/vpn.js");
          return { mount: (ctx) => mountProvider(ctx, provider) };
        },
      })),
    ] },
    { name: "server", title: "Server", icon: "server", poll: 0,
      load: () => import("./views/server.js") },
  ]},
  { group: "insight", items: [
    { name: "analytics", icon: "chart", poll: 15000,
      load: () => import("./views/analytics.js") },
    { name: "logs", icon: "logs", poll: 4000,
      load: () => import("./views/logs.js") },
  ]},
  { group: "configure", items: [
    { name: "settings", icon: "settings", poll: 0,
      load: () => import("./views/settings.js") },
    { name: "guide", icon: "help", poll: 0,
      load: () => import("./views/guide.js") },
  ]},
];

const titleKey = (name) => "topbar.title." + name;

/* ---------------------------------------------------------------- nav ---- */

function buildNav() {
  const nav = $("#nav");
  nav.setAttribute("aria-label", t("nav.aria"));
  const link = (item) => el("a", {
    class: "nav-item", href: "#/" + item.name, data: { route: item.name },
    on: { click: closeNav },
  }, [item.icon ? icon(ICONS[item.icon] || ICONS.dot) : null, el("span", { text: t(item.navKey || ("nav.item." + item.name.replaceAll("/", "."))) })]);
  fill(nav, SECTIONS.map((group) => el("div", { class: "nav__group" }, [
    el("div", { class: "nav__label", text: t("nav.group." + group.group) }),
    ...group.items.map((item) => item.children ? el("details", { class: "nav-branch" }, [
      el("summary", { class: "nav-item nav-branch__toggle" }, [
        icon(ICONS[item.icon]), el("span", { text: t(item.navKey) }),
      ]),
      el("div", { class: "nav-branch__children" }, item.children.map(link)),
    ]) : link(item)),
  ])));
}

function markActive(name) {
  for (const btn of document.querySelectorAll(".nav-item[data-route]")) {
    const active = btn.dataset.route === name;
    btn.classList.toggle("is-active", active);
    if (active) {
      btn.setAttribute("aria-current", "page");
      const parent = btn.closest("details");
      if (parent) parent.open = true;
    }
    else btn.removeAttribute("aria-current");
  }
}

const closeNav = () => {
  $("#app").classList.remove("is-nav-open");
  $("#nav-toggle").setAttribute("aria-expanded", "false");
};

/* ------------------------------------------------------------- status ---- */

function paintStatus(up) {
  gatewayReachable = !!up;
  $("#chip-gateway").title = t("chip.gateway.title");
  $("#dot-gateway").className = "dot " + (up ? "dot--ok dot--live" : "dot--err");
  $("#chip-gateway-text").textContent = up ? t("chip.online") : t("chip.offline");
}

/** Pool readiness and the Zcode app chip, polled independently of the view. */
async function paintChips() {
  try {
    const pool = await api.get("/admin/pool/state");
    const total = Object.values(pool.by_state || {}).reduce((a, b) => a + b, 0);
    const chip = $("#chip-pool");
    chip.textContent = t("chip.ready", { n: pool.ready, total: total });
    chip.title = t("chip.pool.title");
    chip.hidden = total === 0;
  } catch (_) { $("#chip-pool").hidden = true; }

  try {
    const cs = await api.get("/admin/dash/zcode-status");
    const tone = { running: "ok", logged_in: "ok", installed: "warn", off: "" }[cs.chip_kind] || "";
    $("#dot-zcode").className = "dot" + (tone ? " dot--" + tone : "");
    $("#chip-zcode-text").textContent = cs.detail || "";
    // Only meaningful where the desktop app could exist.
    $("#chip-zcode").hidden = !cs.detail || cs.chip_kind === "off";
  } catch (_) { $("#chip-zcode").hidden = true; }
}

async function paintVersion() {
  try {
    const s = await api.get("/admin/dash/server");
    const os = caps.platform();
    const label = os === "linux" ? (caps.isHeadless() ? "Linux · headless" : "Linux")
                : os === "windows" ? "Windows" : "";
    $("#foot-version").textContent = "v" + s.version + (label ? " · " + label : "");
    $("#foot-version").title = s.host + ":" + s.port;
  } catch (_) { /* the view will report it */ }
}

/* -------------------------------------------------------------- login ---- */

function showLogin(message) {
  window.__veyraStartup?.ready();
  $("#app").hidden = true;
  $("#login-overlay").hidden = false;
  const err = $("#login-error");
  // No message means "we simply need a key" — a stale rejection must not sit
  // above an untouched field.
  err.textContent = message || "";
  err.hidden = !message;
  $("#login-key").focus();
}

function hideLogin() {
  window.__veyraStartup?.ready();
  $("#login-overlay").hidden = true;
  $("#app").hidden = false;
}

function paintLogin() {
  const sub = $("#login-overlay .login__sub");
  if (sub) sub.textContent = t("login.sub");
  const label = $("#login-overlay .field__label");
  if (label) label.textContent = t("login.label");
  const help = $("#login-overlay .login__help");
  if (help) help.textContent = t("login.help");
  const btn = $("#login-submit");
  if (btn && !btn.disabled) btn.textContent = t("login.continue");
}

function wireLogin(onSuccess) {
  $("#login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = $("#login-submit");
    const input = $("#login-key");
    const previous = getKey();
    setKey(input.value);
    btn.disabled = true;
    btn.textContent = t("login.checking");
    if (await probe()) {
      input.value = "";
      $("#login-error").hidden = true;
      hideLogin();
      onSuccess();
    } else {
      setKey(previous);
      const err = $("#login-error");
      err.textContent = t("login.rejected.short");
      err.hidden = false;
      input.select();
    }
    btn.disabled = false;
    btn.textContent = t("login.continue");
  });
}

/* --------------------------------------------------------------- boot ---- */

function wireChrome() {
  const themeBtn = $("#theme-toggle");
  const paintTheme = () => {
    fill(themeBtn, icon(theme.current() === "dark" ? ICONS.sun : ICONS.moon));
    themeBtn.title = t("theme.toggle");
    themeBtn.setAttribute("aria-label", t("theme.toggle"));
  };
  themeBtn.addEventListener("click", () => { theme.toggle(); paintTheme(); });
  paintTheme();

  // Language toggle: the button shows the language you are switching TO.
  const langBtn = $("#lang-toggle");
  const paintLang = () => {
    const next = i18n.lang() === "fa" ? "EN" : "FA";
    fill(langBtn, [el("span", { class: "lang-badge", text: next })]);
    langBtn.title = t("lang.toggle");
    langBtn.setAttribute("aria-label", t("lang.toggle"));
  };
  const paintChromeLabels = () => {
    paintTheme();
    $("#nav").setAttribute("aria-label", t("nav.aria"));
    $("#nav-toggle").title = t("nav.toggle");
    $("#nav-toggle").setAttribute("aria-label", t("nav.toggle"));
    $("#btn-notify").title = t("notifications.title");
    $("#btn-notify").setAttribute("aria-label", t("notifications.title"));
    $("#btn-update").title = t("updates.title");
    $("#btn-update").setAttribute("aria-label", t("updates.title"));
    $("#btn-refresh").title = t("common.refresh");
    $("#btn-refresh").setAttribute("aria-label", t("common.refresh"));
    $("#chip-gateway").title = t("chip.gateway.title");
  };
  langBtn.addEventListener("click", () => {
    i18n.toggle();
    paintLang();
    buildNav();
    paintLogin();
    paintChromeLabels();
    paintStatus(gatewayReachable);
    paintChips();
    if (router.currentRoute()) router.navigate(router.currentRoute());
  });
  paintLang();

  fill($("#btn-refresh"), icon(ICONS.refresh));
  $("#btn-refresh").title = t("common.refresh");
  $("#btn-refresh").setAttribute("aria-label", t("common.refresh"));
  $("#btn-refresh").addEventListener("click", () => router.refresh());

  fill($("#nav-toggle"), icon(ICONS.menu));
  $("#nav-toggle").title = t("nav.toggle");
  $("#nav-toggle").setAttribute("aria-label", t("nav.toggle"));
  $("#nav-toggle").addEventListener("click", () => {
    const open = $("#app").classList.toggle("is-nav-open");
    $("#nav-toggle").setAttribute("aria-expanded", String(open));
  });

  document.addEventListener("keydown", (e) => {
    // "r" reloads the section, Escape closes the mobile drawer. Never while
    // typing: a search box must keep its own keys.
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
    if (e.key === "Escape") closeNav();
    if (e.key === "r" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) router.refresh();
  });
}

let appStarted = false;

async function startApp() {
  paintStatus(true);
  if (appStarted) {
    paintChips();
    notifications.poll();
    router.refresh();
    return;
  }
  appStarted = true;
  // Capabilities first: views ask what this host can do while they build.
  await caps.load();
  paintVersion();

  fill($("#btn-notify"), [icon(ICONS.bell), $("#notify-dot")]);
  $("#btn-notify").title = t("notifications.title");
  $("#btn-notify").setAttribute("aria-label", t("notifications.title"));
  fill($("#btn-update"), [icon(ICONS.download), $("#btn-update").firstElementChild]);
  $("#btn-update").title = t("updates.title");
  $("#btn-update").setAttribute("aria-label", t("updates.title"));
  notifications.init($("#btn-notify"), $("#notify-dot"));
  updates.init($("#btn-update"));

  paintChips();
  setInterval(paintChips, 10000);

  router.init({
    root: $("#view-inner"),
    fallback: SECTIONS[0].items[0].name,
    onNavigate: (route) => {
      const title = t(titleKey(route.name));
      $("#view-title").textContent = title;
      $("#view-description").textContent = t("topbar.description." + route.name);
      document.title = title + " · " + t("brand.name");
      markActive(route.name);
    },
  });
}

async function main() {
  theme.init();
  i18n.init();
  buildNav();
  wireChrome();

  for (const group of SECTIONS) {
    for (const item of group.items.flatMap(item => item.children || [item])) {
      router.register(item.name, { title: item.title, poll: item.poll, load: item.load });
    }
  }

  onApi("reach", paintStatus);
  wireLogin(() => { signedIn = true; startApp(); });

  // No key configured at all is a valid local setup, so probe before asking.
  // This first probe may legitimately 401, which is not a "rejected key" —
  // the auth handler is only armed once we are actually signed in.
  const ok = await probe();
  onApi("auth", () => {
    if (!signedIn) return;
    signedIn = false;
    showLogin(t("login.rejected"));
  });

  if (ok) {
    signedIn = true;
    hideLogin();
    startApp();
  } else {
    showLogin();
  }
}

main().catch((err) => {
  console.error(err);
  window.__veyraStartup?.fail(
    "The dashboard could not start",
    String(err?.message || err || "Unknown startup error").slice(0, 400)
  );
  toast("dashboard failed to start: " + (err?.message || err), "err", 10000);
});

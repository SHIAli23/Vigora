/* Vigora — shared helpers for the citizen, operator and team apps.
 *
 * Also the light/dark theme: any <button data-theme-toggle> switches it; maps follow it
 * through vigora.css.
 *
 * Every page sets <body data-app="citizen|operator|team">. The login result is kept in
 * sessionStorage, so each browser tab has its own login and several accounts can be
 * tested side by side in different tabs.
 */
(function () {
  "use strict";

  // Texts in the current language (shared/i18n.js, loaded before this file).
  var I18N = window.VigoraI18n;
  function t(key, params) {
    return I18N ? I18N.t(key, params) : key;
  }
  var SOFIA = [42.6977, 23.3219];
  // Report type colors for each theme. The backend sends its own colors in /api/meta; for
  // these keys the frontend uses its palette instead. Each one is set as --type-<key> on <html>
  // for the current theme, so everything drawn with it follows a theme switch at once.
  var TYPE_COLORS = {
    medical: { dark: "#e8e4df", light: "#45403c" },
    fire: { dark: "#e5533d", light: "#c8341f" },
    violence: { dark: "#a8481a", light: "#a8481a" },
    accident: { dark: "#d4621a", light: "#d4621a" },
    suspicious: { dark: "#f4ae52", light: "#b86e0a" },
    other: { dark: "#6f6a66", light: "#8e8984" },
  };

  // The color to draw a type with: the frontend palette for known keys, otherwise the backend's.
  function typeColor(key, backendColor) {
    if (TYPE_COLORS[key]) return "var(--type-" + key + ")";
    return backendColor || "var(--type-other)";
  }

  function applyTypeColors(theme) {
    var style = document.documentElement.style;
    Object.keys(TYPE_COLORS).forEach(function (key) {
      style.setProperty("--type-" + key, TYPE_COLORS[key][theme]);
    });
  }

  function appName() {
    return (document.body && document.body.dataset.app) || "app";
  }

  function storageKey() {
    return "vigora." + appName() + ".session";
  }

  // ---------- Session ----------

  var current; // undefined until first read, so it works even if the script is in <head>

  function getSession() {
    try {
      var raw = sessionStorage.getItem(storageKey());
      return raw ? JSON.parse(raw) : null;
    } catch (e) {
      return null;
    }
  }

  function setSession(session) {
    try {
      if (session) sessionStorage.setItem(storageKey(), JSON.stringify(session));
      else sessionStorage.removeItem(storageKey());
    } catch (e) {
      /* Storage can be blocked; the app then works until the tab is reloaded. */
    }
    current = session;
  }

  // ---------- HTTP ----------

  function detailText(detail) {
    if (!detail) return null;
    if (typeof detail === "string") return detail;
    // FastAPI validation errors are a list of {msg, loc}.
    if (Array.isArray(detail) && detail.length) {
      return t("err.invalid", { details: detail.map(function (d) { return d.msg; }).join("; ") });
    }
    return null;
  }

  async function request(path, options) {
    options = options || {};
    var headers = {};
    var body;
    var session = Vigora.session;
    if (session && session.access_token) {
      headers["Authorization"] = "Bearer " + session.access_token;
    }
    if (options.json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.json);
    } else if (options.form !== undefined) {
      body = options.form; // FormData; the browser sets the multipart boundary.
    }

    var response;
    try {
      response = await fetch(path, {
        method: options.method || (body !== undefined ? "POST" : "GET"),
        headers: headers,
        body: body,
      });
    } catch (e) {
      throw new Error(t("err.offline"));
    }

    var data = null;
    var text = await response.text();
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (e) {
        data = null;
      }
    }

    if (!response.ok) {
      // An expired or invalid token: start over. A wrong password at login has no token.
      if (response.status === 401 && headers["Authorization"]) {
        setSession(null);
        location.reload();
      }
      var message = detailText(data && data.detail) || t("err.server", { status: String(response.status) });
      var error = new Error(message);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  async function login(username, password) {
    var result = await request("/api/auth/login", {
      method: "POST",
      json: { username: username, password: password },
    });
    setSession(result);
    return result;
  }

  function logout() {
    setSession(null);
    if (Vigora._socket) Vigora._socket.close();
  }

  var metaPromise = null;

  function loadMeta() {
    if (!metaPromise) {
      metaPromise = request("/api/meta")
        .then(function (meta) {
          meta.byKey = {};
          meta.types.forEach(function (t) {
            t.color = typeColor(t.key, t.color);
            meta.byKey[t.key] = t;
          });
          meta.teamKindByKey = {};
          meta.team_kinds.forEach(function (k) { meta.teamKindByKey[k.key] = k; });
          meta.statusByKey = {};
          meta.statuses.forEach(function (s) { meta.statusByKey[s.key] = s; });
          Vigora.meta = meta;
          return meta;
        })
        .catch(function (e) {
          metaPromise = null; // allow a retry later
          throw e;
        });
    }
    return metaPromise;
  }

  // ---------- WebSocket ----------

  function connect(handlers) {
    handlers = handlers || {};
    var socket = null;
    var pingTimer = null;
    var retryTimer = null;
    var delay = 1000;
    var stopped = false;

    function status(online) {
      if (handlers.onStatus) handlers.onStatus(online);
    }

    function open() {
      var session = Vigora.session;
      if (!session || stopped) return;
      var scheme = location.protocol === "https:" ? "wss:" : "ws:";
      var url = scheme + "//" + location.host + "/ws?token=" + encodeURIComponent(session.access_token);
      socket = new WebSocket(url);
      Vigora._socket = { close: stop };

      socket.onopen = function () {
        delay = 1000;
        status(true);
        clearInterval(pingTimer);
        pingTimer = setInterval(function () { send({ type: "ping" }); }, 25000);
        if (handlers.onOpen) handlers.onOpen();
      };

      socket.onmessage = function (message) {
        var parsed;
        try {
          parsed = JSON.parse(message.data);
        } catch (e) {
          return;
        }
        if (parsed.event === "pong") return;
        if (handlers.onEvent) handlers.onEvent(parsed.event, parsed.data || {});
      };

      socket.onclose = function () {
        clearInterval(pingTimer);
        status(false);
        if (stopped) return;
        clearTimeout(retryTimer);
        retryTimer = setTimeout(open, delay);
        delay = Math.min(delay * 2, 15000);
      };

      socket.onerror = function () {
        /* onclose follows and schedules the reconnect. */
      };
    }

    function send(payload) {
      if (socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify(payload));
        return true;
      }
      return false;
    }

    function stop() {
      stopped = true;
      clearInterval(pingTimer);
      clearTimeout(retryTimer);
      if (socket) socket.close();
    }

    open();
    return { send: send, close: stop };
  }

  // ---------- Login form ----------

  function setupLogin(config) {
    config = config || {};
    var form = document.getElementById("login-form");
    var errorBox = document.getElementById("login-error");
    if (!form) return;

    function showError(text) {
      if (!errorBox) return;
      errorBox.textContent = text || "";
      errorBox.classList.toggle("hidden", !text);
    }

    async function attempt(username, password) {
      showError("");
      var submit = form.querySelector('[type="submit"]');
      if (submit) submit.disabled = true;
      try {
        var result = await login(username, password);
        if (config.role && result.user.role !== config.role) {
          setSession(null);
          showError(t("login.otherApp"));
          return;
        }
        if (config.onSuccess) config.onSuccess(result);
      } catch (e) {
        // The server's message is in Bulgarian; a wrong password is known by its status.
        showError(e.status === 401 ? t("login.wrong") : e.message);
      } finally {
        if (submit) submit.disabled = false;
      }
    }

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var username = (form.elements.username && form.elements.username.value || "").trim();
      var password = form.elements.password ? form.elements.password.value : "";
      if (!username || !password) {
        showError(t("login.missing"));
        return;
      }
      attempt(username, password);
    });

    document.querySelectorAll("[data-demo-user]").forEach(function (button) {
      button.addEventListener("click", function () {
        var username = button.dataset.demoUser;
        var password = button.dataset.demoPass || "";
        if (form.elements.username) form.elements.username.value = username;
        if (form.elements.password) form.elements.password.value = password;
        attempt(username, password);
      });
    });
  }

  // ---------- Small helpers ----------

  var toastTimer = null;

  function toast(text, options) {
    options = options || {};
    var old = document.querySelector(".toast");
    if (old) old.remove();
    clearTimeout(toastTimer);
    var el = document.createElement("div");
    el.className = "toast" + (options.error ? " error" : "");
    el.setAttribute("role", options.error ? "alert" : "status");
    el.textContent = text;
    document.body.appendChild(el);
    toastTimer = setTimeout(function () { el.remove(); }, options.ms || (options.error ? 5000 : 3000));
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toDate(value) {
    if (value instanceof Date) return value;
    // The server sends UTC times; add "Z" when the zone is missing.
    if (typeof value === "string" && !/[zZ]|[+-]\d\d:?\d\d$/.test(value)) value += "Z";
    return new Date(value);
  }

  function timeAgo(value) {
    var seconds = Math.max(0, Math.round((Date.now() - toDate(value).getTime()) / 1000));
    if (seconds < 45) return t("time.justNow");
    var minutes = Math.round(seconds / 60);
    if (minutes < 60) return t("time.minAgo", { count: minutes });
    var hours = Math.floor(minutes / 60);
    if (hours < 24) return t("time.hoursAgo", { count: hours });
    var days = Math.floor(hours / 24);
    return t("time.daysAgo", { count: days });
  }

  function clock(value) {
    var date = value === undefined ? new Date() : toDate(value);
    var hh = String(date.getHours()).padStart(2, "0");
    var mm = String(date.getMinutes()).padStart(2, "0");
    return hh + ":" + mm;
  }

  function people(n) {
    return t("unit.people", { count: n });
  }

  function formatDistance(meters) {
    if (meters == null || isNaN(meters)) return "";
    if (meters < 1000) return t("unit.m", { value: Math.round(meters / 10) * 10 });
    return t("unit.km", { value: Math.round(meters / 100) / 10 });
  }

  // ---------- Push notifications (citizens: witness questions when the app is closed) ----------

  var SW_URL = "/citizen/sw.js";

  function pushSupported() {
    return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  }

  // The server's public key comes as base64url; the browser wants raw bytes.
  function keyToBytes(base64url) {
    var padded = (base64url + "===".slice((base64url.length + 3) % 4)).replace(/-/g, "+").replace(/_/g, "/");
    var raw = atob(padded);
    var bytes = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return bytes;
  }

  // askPermission is true only right after a click by the person. Otherwise we only renew an
  // existing permission and never show the browser prompt. Returns true when subscribed.
  async function enablePush(askPermission) {
    if (!pushSupported()) return false;
    try {
      var config = await request("/api/push/key");
      if (!config.enabled) return false;

      var permission = Notification.permission;
      if (permission === "default" && askPermission) permission = await Notification.requestPermission();
      if (permission !== "granted") {
        if (askPermission && permission === "denied") {
          toast(t("push.blocked"));
        }
        return false;
      }

      var registration = await navigator.serviceWorker.register(SW_URL);
      await navigator.serviceWorker.ready;
      var subscription = await registration.pushManager.getSubscription();
      if (!subscription) {
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: keyToBytes(config.public_key),
        });
      }
      var data = subscription.toJSON();
      await request("/api/push/subscribe", {
        method: "POST",
        json: { endpoint: data.endpoint, keys: data.keys },
      });
      return true;
    } catch (e) {
      // Notifications are an extra: witness questions still work while the app is open.
      return false;
    }
  }

  async function disablePush() {
    if (!pushSupported()) return;
    try {
      var registration = await navigator.serviceWorker.getRegistration(SW_URL);
      var subscription = registration && (await registration.pushManager.getSubscription());
      if (!subscription) return;
      await request("/api/push/subscribe", { method: "DELETE", json: { endpoint: subscription.endpoint } });
      await subscription.unsubscribe();
    } catch (e) {
      /* nothing to undo */
    }
  }

  // The current state, for the profile: { available, on, hint }.
  async function pushState() {
    if (!pushSupported()) return { available: false, on: false, hint: t("push.unsupported") };
    var config;
    try {
      config = await request("/api/push/key");
    } catch (e) {
      return { available: false, on: false, hint: t("push.checkFailed") };
    }
    if (!config.enabled) return { available: false, on: false, hint: t("push.serverOff") };
    if (Notification.permission === "denied") {
      return { available: false, on: false, hint: t("push.denied") };
    }
    var subscription = null;
    try {
      var registration = await navigator.serviceWorker.getRegistration(SW_URL);
      subscription = registration && (await registration.pushManager.getSubscription());
    } catch (e) {
      subscription = null;
    }
    return {
      available: true,
      on: Boolean(subscription),
      hint: subscription
        ? t("push.on")
        : t("push.off"),
    };
  }

  // ---------- Theme ----------
  //
  // The theme is "light" or "dark" in <html data-theme>. A tiny script in each page's <head>
  // sets it before the first paint (no flash); this code keeps it up to date afterwards.
  // The choice is remembered in localStorage; without one, the device setting is followed.

  var THEME_KEY = "vigora.theme";
  // What the button switches to: in the dark theme it offers the light one.
  var THEME_LABELS = { dark: "theme.toLight", light: "theme.toDark" };
  var systemLight = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;
  var themeListeners = [];

  function storedTheme() {
    try {
      var theme = localStorage.getItem(THEME_KEY);
      return theme === "light" || theme === "dark" ? theme : null;
    } catch (e) {
      return null;
    }
  }

  function systemTheme() {
    return systemLight && systemLight.matches ? "light" : "dark";
  }

  function getTheme() {
    return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    applyTypeColors(theme);
    // The browser bar on phones: each page lists its two colors on the meta tag.
    var meta = document.querySelector('meta[name="theme-color"]');
    var color = meta && meta.getAttribute("data-" + theme);
    if (color) meta.setAttribute("content", color);
    labelThemeButtons(theme);
    themeListeners.forEach(function (listener) { listener(theme); });
  }

  function labelThemeButtons(theme) {
    document.querySelectorAll("[data-theme-toggle]").forEach(function (button) {
      button.setAttribute("aria-label", t(THEME_LABELS[theme]));
      button.setAttribute("title", t(THEME_LABELS[theme]));
    });
  }

  function setTheme(theme) {
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch (e) {
      /* storage blocked: the theme still changes until the page is closed */
    }
    applyTheme(theme);
  }

  function toggleTheme() {
    setTheme(getTheme() === "light" ? "dark" : "light");
  }

  // The choice as the profile shows it: "dark", "light" or "system" (like the device).
  function getThemeChoice() {
    return storedTheme() || "system";
  }

  function setThemeChoice(choice) {
    if (choice === "light" || choice === "dark") {
      setTheme(choice);
      return;
    }
    try {
      localStorage.removeItem(THEME_KEY);
    } catch (e) {
      /* storage blocked */
    }
    applyTheme(systemTheme());
  }

  function onThemeChange(listener) {
    themeListeners.push(listener);
  }

  // Any <button data-theme-toggle>, also ones added later.
  document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("[data-theme-toggle]");
    if (button) toggleTheme();
  });

  // Follow the device while no choice is saved, and keep other open tabs in step.
  if (systemLight && systemLight.addEventListener) {
    systemLight.addEventListener("change", function () {
      if (!storedTheme()) applyTheme(systemTheme());
    });
  }
  window.addEventListener("storage", function (event) {
    if (event.key === THEME_KEY) applyTheme(storedTheme() || systemTheme());
  });

  // ---------- Larger text and less motion ----------
  //
  // Two classes on <html>, remembered in localStorage: "text-large" scales the root font size
  // (all text sizes are in rem) and "less-motion" turns the app's animations off. Less motion
  // follows the device's "reduce motion" setting until the person makes a choice.

  var TEXT_KEY = "vigora.textLarge";
  var MOTION_KEY = "vigora.lessMotion";
  var deviceReducedMotion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;

  function storedFlag(key) {
    try {
      var value = localStorage.getItem(key);
      return value === "on" ? true : value === "off" ? false : null;
    } catch (e) {
      return null;
    }
  }

  function storeFlag(key, on) {
    try {
      localStorage.setItem(key, on ? "on" : "off");
    } catch (e) {
      /* storage blocked: the setting still works until the page is closed */
    }
  }

  function largeText() {
    return storedFlag(TEXT_KEY) === true;
  }

  function lessMotion() {
    var stored = storedFlag(MOTION_KEY);
    if (stored !== null) return stored;
    return Boolean(deviceReducedMotion && deviceReducedMotion.matches);
  }

  function applyDisplay() {
    var root = document.documentElement;
    root.classList.toggle("text-large", largeText());
    root.classList.toggle("less-motion", lessMotion());
  }

  function setLargeText(on) {
    storeFlag(TEXT_KEY, on);
    applyDisplay();
  }

  function setLessMotion(on) {
    storeFlag(MOTION_KEY, on);
    applyDisplay();
  }

  if (deviceReducedMotion && deviceReducedMotion.addEventListener) {
    deviceReducedMotion.addEventListener("change", applyDisplay);
  }
  window.addEventListener("storage", function (event) {
    if (event.key === TEXT_KEY || event.key === MOTION_KEY) applyDisplay();
  });
  applyDisplay();

  // ---------- Reveal ----------
  //
  // Elements with .rise fade and rise in once, when they come into view. Call
  // Vigora.reveal(root) after a render that adds content; elements already seen are skipped.
  // Elements that appear together are staggered by 60 ms each (capped, so long lists stay quick).

  var reducedMotion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  var revealObserver = null;
  var RISE_STEP = 60;
  var RISE_MAX_STEPS = 8;

  function showRise(element, delay) {
    if (delay) {
      element.style.transitionDelay = delay + "ms";
      // Clear the delay afterwards, so later hover transitions on the element are not slowed.
      setTimeout(function () { element.style.transitionDelay = ""; }, delay + 600);
    }
    element.classList.add("is-in");
  }

  function reveal(root) {
    root = root || document;
    if (!root.querySelectorAll) return;
    var items = Array.prototype.slice.call(root.querySelectorAll(".rise:not(.is-in):not([data-rise])"));
    if (root.matches && root.matches(".rise:not(.is-in):not([data-rise])")) items.unshift(root);
    if (!items.length) return;

    if ((reducedMotion && reducedMotion.matches) || lessMotion() || !("IntersectionObserver" in window)) {
      items.forEach(function (element) { element.classList.add("is-in"); });
      return;
    }

    if (!revealObserver) {
      revealObserver = new IntersectionObserver(function (entries) {
        var index = 0;
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          revealObserver.unobserve(entry.target);
          showRise(entry.target, Math.min(index, RISE_MAX_STEPS) * RISE_STEP);
          index++;
        });
      });
    }
    items.forEach(function (element) {
      element.setAttribute("data-rise", "");
      revealObserver.observe(element);
    });
  }

  // ---------- Map ----------

  // OpenStreetMap tiles, as they are in the light theme. In the dark theme vigora.css darkens
  // them with a filter, so every map follows the theme at once, without loading new tiles.
  function makeMap(element, options) {
    options = options || {};
    var map = L.map(element, {
      zoomControl: true,
      zoomAnimation: options.animate !== false,
      fadeAnimation: options.animate !== false,
      markerZoomAnimation: options.animate !== false,
    }).setView(options.center || SOFIA, options.zoom || 13);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);
    return map;
  }

  function incidentIcon(type, options) {
    options = options || {};
    var info = typeof type === "object" && type ? type : (Vigora.meta && Vigora.meta.byKey[type]) || null;
    var key = info ? info.key : type;
    var color = (info && info.color) || typeColor(key);
    var glyph = (info && info.icon) || "";
    var classes = ["marker-incident"];
    if (options.level) classes.push("level-" + options.level);
    if (options.selected) classes.push("selected");
    return L.divIcon({
      className: "vigora-icon",
      html: '<div class="' + classes.join(" ") + '" style="--marker-color:' + escapeHtml(color) + '">' +
        escapeHtml(glyph) + "</div>",
      iconSize: [30, 30],
      iconAnchor: [15, 15],
      popupAnchor: [0, -16],
    });
  }

  function teamIcon(team) {
    var letter = I18N && I18N.has("teamLetter." + team.kind)
      ? t("teamLetter." + team.kind)
      : (team.name || "?").charAt(0).toUpperCase();
    var busy = team.status && team.status !== "available";
    return L.divIcon({
      className: "vigora-icon",
      html: '<div class="marker-team' + (busy ? " busy" : "") + '" title="' + escapeHtml(team.name) + '">' +
        escapeHtml(letter) + "</div>",
      iconSize: [22, 22],
      iconAnchor: [11, 11],
      popupAnchor: [0, -12],
    });
  }

  function meIcon() {
    return L.divIcon({
      className: "vigora-icon",
      html: '<div class="marker-me"></div>',
      iconSize: [16, 16],
      iconAnchor: [8, 8],
    });
  }

  var Vigora = {
    get session() {
      if (current === undefined && document.body) current = getSession();
      return current || null;
    },
    meta: null,
    getSession: getSession,
    setSession: setSession,
    request: request,
    login: login,
    logout: logout,
    loadMeta: loadMeta,
    connect: connect,
    setupLogin: setupLogin,
    toast: toast,
    t: t,
    lang: function () { return I18N ? I18N.lang() : "bg"; },
    label: function (group, key, fallback) { return I18N ? I18N.label(group, key, fallback) : fallback || key; },
    formatDate: function (value, options) { return I18N ? I18N.formatDate(value, options) : String(value); },
    formatNumber: function (value, options) { return I18N ? I18N.formatNumber(value, options) : String(value); },
    setLanguage: function (lang) { if (I18N) I18N.setLanguage(lang); },
    escapeHtml: escapeHtml,
    timeAgo: timeAgo,
    clock: clock,
    people: people,
    formatDistance: formatDistance,
    makeMap: makeMap,
    incidentIcon: incidentIcon,
    teamIcon: teamIcon,
    meIcon: meIcon,
    typeColor: typeColor,
    getTheme: getTheme,
    setTheme: setTheme,
    toggleTheme: toggleTheme,
    onThemeChange: onThemeChange,
    push: { supported: pushSupported, enable: enablePush, disable: disablePush, state: pushState },
    getThemeChoice: getThemeChoice,
    setThemeChoice: setThemeChoice,
    largeText: largeText,
    lessMotion: lessMotion,
    setLargeText: setLargeText,
    setLessMotion: setLessMotion,
    reveal: reveal,
  };

  window.Vigora = Vigora;

  // The theme buttons' labels follow the language.
  document.addEventListener("languagechange", function () { labelThemeButtons(getTheme()); });

  // The <head> script already set the theme; this labels the buttons and sets the bar color.
  // Without that script (an older page), the theme is chosen here instead.
  applyTheme(
    document.documentElement.hasAttribute("data-theme") ? getTheme() : storedTheme() || systemTheme()
  );

  // Whatever is in the page from the start rises in without a call from the app.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { reveal(document); });
  } else {
    reveal(document);
  }
})();

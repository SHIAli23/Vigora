/* The profile and settings, shared by the citizen app, the team app and the operator panel.
 *
 * Each page has an element with data-profile-slot in its top bar; the "Профил" button (the
 * user's initials in a circle) goes there. The profile is a full-height sheet on phones and a
 * tall card on a computer; with { panel: true } (the operator panel) it is a panel on the right
 * that leaves the queue in view.
 *
 * The profile's log-out button has the id "logout", so each app's own log-out code runs.
 *
 * VigoraProfile.setup(options) once, then VigoraProfile.refresh() after every login.
 *   options.panel        true on the operator panel
 *   options.onSettings   called with { witness_questions, language } whenever they change
 */
(function () {
  "use strict";

  var ROLE_LABELS = { citizen: "Гражданин", operator: "Оператор 112", team: "Екип" };
  var PASSWORD_MIN = 8;

  var CLOSE_ICON =
    '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.2" ' +
    'stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';

  function setting(id, title, hint) {
    return (
      '<label class="setting" for="' + id + '" id="' + id + '-row">' +
      '<span class="setting-text"><span class="setting-title">' + title + "</span>" +
      '<span class="setting-hint" id="' + id + '-hint">' + hint + "</span></span>" +
      '<input type="checkbox" role="switch" class="toggle" id="' + id + '" aria-describedby="' + id + '-hint">' +
      "</label>"
    );
  }

  function choice(name, value, label, disabled) {
    return (
      '<label class="choice"><input type="radio" name="' + name + '" value="' + value + '"' +
      (disabled ? " disabled" : "") + "><span>" + label + "</span></label>"
    );
  }

  var HTML =
    '<div class="profile-layout">' +
    '<header class="profile-bar">' +
    '<p class="eyebrow">Профил</p>' +
    '<button type="button" class="profile-close" data-profile-close aria-label="Затвори профила">' + CLOSE_ICON + "</button>" +
    "</header>" +
    '<div class="profile-body">' +
    '<div class="profile-hero">' +
    '<span class="avatar avatar-lg" id="profile-avatar" aria-hidden="true"></span>' +
    '<div class="profile-hero-text"><h2 id="profile-title" class="profile-name display">Профил</h2>' +
    '<p class="hint" id="profile-sub"></p></div>' +
    "</div>" +
    '<p id="profile-error" class="error-text hidden" role="alert"></p>' +

    // 01 Account
    '<section class="profile-section" aria-labelledby="account-title">' +
    '<h3 class="eyebrow profile-step" id="account-title"><span class="profile-num">01</span>Акаунт</h3>' +
    '<dl class="profile-facts">' +
    '<div><dt>Име</dt><dd id="profile-name">—</dd></div>' +
    '<div><dt>Потребителско име</dt><dd id="profile-username">—</dd></div>' +
    '<div><dt>Роля</dt><dd id="profile-role">—</dd></div>' +
    '<div><dt>Член от</dt><dd id="profile-since">—</dd></div>' +
    "</dl></section>" +

    // 02 Activity (citizens)
    '<section class="profile-section hidden" aria-labelledby="activity-title" id="activity-section">' +
    '<h3 class="eyebrow profile-step" id="activity-title"><span class="profile-num">02</span>Активност</h3>' +
    '<div class="activity-grid">' +
    '<div class="activity-stat"><strong class="display" id="act-sent">0</strong><span>изпратени сигнала</span></div>' +
    '<div class="activity-stat"><strong class="display" id="act-confirmed">0</strong><span>потвърдени от други</span></div>' +
    '<div class="activity-stat"><strong class="display" id="act-answers">0</strong><span>отговора като свидетел</span></div>' +
    "</div>" +
    '<p class="last-report" id="act-last">Още нямате сигнали.</p>' +
    "</section>" +

    // 03 Settings
    '<section class="profile-section" aria-labelledby="settings-title">' +
    '<h3 class="eyebrow profile-step" id="settings-title"><span class="profile-num" data-num="settings">03</span>Настройки</h3>' +
    '<fieldset class="choice-group"><legend>Тема</legend><div class="choice-row">' +
    choice("theme-choice", "dark", "Тъмна") +
    choice("theme-choice", "light", "Светла") +
    choice("theme-choice", "system", "Като устройството") +
    "</div></fieldset>" +
    '<div class="setting-list">' +
    setting("set-notify", "Известия", "Проверяваме…") +
    setting(
      "set-witness",
      "Искам да получавам въпроси като свидетел",
      "Да ви питаме дали виждате нещо, когато наблизо има нов сигнал."
    ) +
    setting("set-text", "По-голям текст", "Целият текст става с около 12% по-едър.") +
    setting("set-motion", "По-малко движение", "Без анимации. Включено, ако устройството го иска.") +
    "</div>" +
    '<fieldset class="choice-group" aria-describedby="language-note">' +
    '<legend>Език <span class="soon" id="language-note">скоро</span></legend><div class="choice-row">' +
    choice("language", "bg", "Български", true) +
    choice("language", "en", "English", true) +
    "</div></fieldset>" +
    '<p class="hint settings-status" id="settings-status" role="status" aria-live="polite"></p>' +
    "</section>" +

    // 04 Security
    '<section class="profile-section" aria-labelledby="security-title">' +
    '<h3 class="eyebrow profile-step" id="security-title"><span class="profile-num" data-num="security">04</span>Сигурност</h3>' +
    '<form id="password-form" class="password-form" novalidate>' +
    '<div class="field"><label for="pw-current">Текуща парола</label>' +
    '<input id="pw-current" type="password" autocomplete="current-password" maxlength="100" aria-describedby="pw-current-error">' +
    '<p class="field-error hidden" id="pw-current-error"></p></div>' +
    '<div class="field"><label for="pw-new">Нова парола</label>' +
    '<input id="pw-new" type="password" autocomplete="new-password" maxlength="100" aria-describedby="pw-new-help pw-new-error">' +
    '<span class="hint" id="pw-new-help">Поне 8 знака, различна от текущата.</span>' +
    '<p class="field-error hidden" id="pw-new-error"></p></div>' +
    '<div class="field"><label for="pw-repeat">Повторете новата парола</label>' +
    '<input id="pw-repeat" type="password" autocomplete="new-password" maxlength="100" aria-describedby="pw-repeat-error">' +
    '<p class="field-error hidden" id="pw-repeat-error"></p></div>' +
    '<p class="error-text hidden" id="pw-error" role="alert"></p>' +
    '<p class="pw-done hidden" id="pw-done" role="status">Паролата е сменена.</p>' +
    '<button type="submit" class="btn btn-primary btn-block" id="pw-submit">Смени паролата</button>' +
    "</form>" +
    '<button type="button" class="btn btn-outline btn-block logout-btn" id="logout">Изход от профила</button>' +
    "</section>" +

    // Privacy
    '<section class="privacy-note" aria-labelledby="privacy-title">' +
    '<h3 class="eyebrow" id="privacy-title">Поверителност</h3>' +
    "<p>Местоположението ви се използва само докато приложението е отворено и не се запазва. " +
    "Снимките остават на нашия сървър.</p>" +
    "</section>" +
    "</div></div>";

  var options = {};
  var sheet = null;
  var button = null;
  var profileSettings = null; // { witness_questions, language } from the server
  var profileRequest = 0;
  var statusTimer = null;
  var listeners = [];

  function $(id) {
    return document.getElementById(id);
  }

  function role() {
    var session = Vigora.session;
    return session && session.user ? session.user.role : null;
  }

  function isCitizen() {
    return role() === "citizen";
  }

  function initials(user) {
    var words = (user.full_name || "").replace(/[—–-].*$/, "").trim().split(/\s+/).filter(Boolean);
    var letters = words.slice(0, 2).map(function (w) { return w.charAt(0); }).join("");
    return (letters || (user.username || "?").charAt(0)).toUpperCase();
  }

  function formatDate(value) {
    if (!value) return "—";
    var date = new Date(value);
    if (isNaN(date)) return "—";
    return date.toLocaleDateString("bg-BG", { day: "numeric", month: "long", year: "numeric" });
  }

  function setText(id, value) {
    $(id).textContent = value;
  }

  function showError(text) {
    var box = $("profile-error");
    box.textContent = text;
    box.classList.toggle("hidden", !text);
  }

  // A short "saved" line under the settings, read out by screen readers.
  function showStatus(text) {
    var line = $("settings-status");
    line.textContent = text;
    clearTimeout(statusTimer);
    if (text) statusTimer = setTimeout(function () { line.textContent = ""; }, 3000);
  }

  function emit() {
    var value = getSettings();
    listeners.forEach(function (listener) { listener(value); });
    if (options.onSettings) options.onSettings(value);
  }

  function getSettings() {
    return profileSettings || { witness_questions: true, language: "bg" };
  }

  // ---------- Drawing ----------

  function renderInitials() {
    var session = Vigora.session;
    if (!session || !session.user || !button) return;
    var text = initials(session.user);
    button.querySelector("span").textContent = text;
    $("profile-avatar").textContent = text;
  }

  // What only citizens have: the activity, the witness setting and notifications that work.
  function renderRole() {
    var citizen = isCitizen();
    $("activity-section").classList.toggle("hidden", !citizen);
    $("set-witness-row").classList.toggle("hidden", !citizen);
    // The numbers follow the sections that are shown.
    sheet.querySelector('[data-num="settings"]').textContent = citizen ? "03" : "02";
    sheet.querySelector('[data-num="security"]').textContent = citizen ? "04" : "03";
  }

  function renderSettings() {
    var settings = getSettings();
    $("set-witness").checked = settings.witness_questions;
    sheet.querySelectorAll('input[name="language"]').forEach(function (input) {
      input.checked = input.value === settings.language;
    });
  }

  function renderDisplay() {
    var current = Vigora.getThemeChoice();
    sheet.querySelectorAll('input[name="theme-choice"]').forEach(function (input) {
      input.checked = input.value === current;
    });
    $("set-text").checked = Vigora.largeText();
    $("set-motion").checked = Vigora.lessMotion();
  }

  function roleLabel(profile) {
    if (profile.role === "team" && profile.team_name) return "Екип: " + profile.team_name;
    return ROLE_LABELS[profile.role] || profile.role;
  }

  function renderProfile(profile) {
    setText("profile-title", profile.full_name || profile.username);
    setText("profile-sub", profile.team_kind_label || "@" + profile.username);
    setText("profile-name", profile.full_name || "—");
    setText("profile-username", profile.username);
    setText("profile-role", roleLabel(profile));
    setText("profile-since", formatDate(profile.created_at));

    var activity = profile.activity;
    if (activity) {
      setText("act-sent", String(activity.reports_sent));
      setText("act-confirmed", String(activity.reports_confirmed));
      setText("act-answers", String(activity.witness_answers));
      var last = activity.last_report;
      var line = $("act-last");
      if (last) {
        line.innerHTML =
          '<span class="eyebrow-inline">Последен сигнал</span>' +
          "<b>" + Vigora.escapeHtml(last.type_label) + "</b> · " +
          Vigora.escapeHtml(last.status_label) + " · " +
          Vigora.escapeHtml(Vigora.timeAgo(last.created_at));
      } else {
        line.textContent = "Още нямате сигнали.";
      }
    }
    profileSettings = profile.settings;
    renderSettings();
    emit();
  }

  // ---------- Server ----------

  async function loadProfile() {
    var mine = ++profileRequest;
    try {
      var profile = await Vigora.request("/api/me/profile");
      if (mine !== profileRequest) return null;
      showError("");
      renderProfile(profile);
      return profile;
    } catch (e) {
      if (mine === profileRequest) showError(e.message);
      return null;
    }
  }

  // Saves a change on the server. Returns true when it was saved.
  async function saveSettings(change) {
    try {
      profileSettings = await Vigora.request("/api/me/settings", { method: "PATCH", json: change });
      renderSettings();
      showStatus("Запазено.");
      emit();
      return true;
    } catch (e) {
      renderSettings(); // back to what the server has
      showStatus("");
      Vigora.toast(e.message, { error: true });
      return false;
    }
  }

  // ---------- Notifications ----------

  async function renderNotifications() {
    var toggle = $("set-notify");
    var hint = $("set-notify-hint");
    toggle.disabled = true;
    if (!isCitizen()) {
      // Only citizens get notifications: the witness questions.
      toggle.checked = false;
      hint.textContent = "Известия получават гражданите за въпросите като свидетел.";
      return;
    }
    var state = await Vigora.push.state();
    toggle.checked = state.on;
    toggle.disabled = !state.available;
    hint.textContent = state.hint;
  }

  // ---------- Password ----------

  function field(name) {
    return $("pw-" + name);
  }

  function setFieldError(name, text) {
    var input = field(name);
    var error = $("pw-" + name + "-error");
    error.textContent = text;
    error.classList.toggle("hidden", !text);
    if (text) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  }

  function clearPasswordErrors() {
    ["current", "new", "repeat"].forEach(function (name) { setFieldError(name, ""); });
    $("pw-error").textContent = "";
    $("pw-error").classList.add("hidden");
  }

  function checkPasswordForm() {
    var errors = {};
    var current = field("current").value;
    var next = field("new").value;
    if (!current) errors.current = "Въведете текущата си парола.";
    if (next.length < PASSWORD_MIN) errors.new = "Новата парола трябва да е поне " + PASSWORD_MIN + " знака.";
    else if (current && next === current) errors.new = "Новата парола трябва да е различна от текущата.";
    if (!errors.new && field("repeat").value !== next) errors.repeat = "Паролите не съвпадат.";
    return errors;
  }

  async function submitPassword(event) {
    event.preventDefault();
    clearPasswordErrors();
    $("pw-done").classList.add("hidden");
    var errors = checkPasswordForm();
    var wrong = ["current", "new", "repeat"].filter(function (name) { return errors[name]; });
    if (wrong.length) {
      wrong.forEach(function (name) { setFieldError(name, errors[name]); });
      field(wrong[0]).focus();
      return;
    }
    var submit = $("pw-submit");
    submit.disabled = true;
    submit.textContent = "Смяна…";
    try {
      await Vigora.request("/api/me/password", {
        method: "POST",
        json: { current_password: field("current").value, new_password: field("new").value },
      });
      $("password-form").reset();
      $("pw-done").classList.remove("hidden");
    } catch (e) {
      if (e.status === 400 && /текущата парола/i.test(e.message)) {
        setFieldError("current", e.message + ".");
        field("current").focus();
      } else if (e.status === 400) {
        setFieldError("new", e.message + ".");
        field("new").focus();
      } else {
        $("pw-error").textContent = e.message;
        $("pw-error").classList.remove("hidden");
      }
    } finally {
      submit.disabled = false;
      submit.textContent = "Смени паролата";
    }
  }

  // ---------- Open and close ----------

  function open() {
    clearPasswordErrors();
    $("password-form").reset();
    $("pw-done").classList.add("hidden");
    showStatus("");
    renderInitials();
    renderRole();
    renderSettings();
    renderDisplay();
    if (options.panel) sheet.show();
    else sheet.showModal();
    button.setAttribute("aria-expanded", "true");
    sheet.querySelector(".profile-body").scrollTop = 0;
    sheet.querySelector("[data-profile-close]").focus();
    loadProfile();
    renderNotifications();
  }

  function close() {
    if (sheet && sheet.open) sheet.close();
  }

  // ---------- Setup ----------

  function setup(given) {
    options = given || {};

    var slot = document.querySelector("[data-profile-slot]");
    button = document.createElement("button");
    button.type = "button";
    button.className = "avatar avatar-btn";
    button.id = "profile-open";
    button.setAttribute("aria-label", "Профил");
    button.setAttribute("title", "Профил");
    button.setAttribute("aria-haspopup", "dialog");
    button.setAttribute("aria-expanded", "false");
    button.innerHTML = '<span aria-hidden="true"></span>';
    if (slot) slot.appendChild(button);

    sheet = document.createElement("dialog");
    sheet.id = "profile-sheet";
    sheet.className = "profile-screen" + (options.panel ? " profile-panel" : "");
    sheet.setAttribute("aria-labelledby", "profile-title");
    sheet.innerHTML = HTML;
    document.body.appendChild(sheet);

    button.addEventListener("click", function () {
      if (sheet.open) close();
      else open();
    });

    sheet.addEventListener("click", function (event) {
      if (event.target.closest("[data-profile-close]") || event.target === sheet) close();
    });
    // A panel is not modal, so Escape is handled here.
    sheet.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && options.panel) {
        event.preventDefault();
        close();
      }
    });
    sheet.addEventListener("close", function () {
      $("password-form").reset();
      button.setAttribute("aria-expanded", "false");
      if (!button.closest(".hidden")) button.focus();
    });

    // The app's own log-out code listens to #logout; the profile only closes and forgets.
    $("logout").addEventListener("click", function () {
      close();
      profileSettings = null;
      profileRequest++;
    });

    // Settings
    $("set-notify").addEventListener("change", async function () {
      var toggle = $("set-notify");
      toggle.disabled = true;
      if (toggle.checked) await Vigora.push.enable(true);
      else await Vigora.push.disable();
      await renderNotifications();
      showStatus("Запазено.");
    });

    $("set-witness").addEventListener("change", function () {
      saveSettings({ witness_questions: $("set-witness").checked });
    });

    $("set-text").addEventListener("change", function () {
      Vigora.setLargeText($("set-text").checked);
      showStatus("Запазено.");
    });

    $("set-motion").addEventListener("change", function () {
      Vigora.setLessMotion($("set-motion").checked);
      showStatus("Запазено.");
    });

    sheet.querySelectorAll('input[name="theme-choice"]').forEach(function (input) {
      input.addEventListener("change", function () {
        if (!input.checked) return;
        Vigora.setThemeChoice(input.value);
        showStatus("Запазено.");
      });
    });

    // The English version comes later, so the choice is shown but disabled; the code already
    // saves it, ready for when the buttons are turned on.
    sheet.querySelectorAll('input[name="language"]').forEach(function (input) {
      input.addEventListener("change", function () {
        if (input.checked) saveSettings({ language: input.value });
      });
    });

    // The theme button in the top bar changes the theme too; keep the choice in step.
    Vigora.onThemeChange(function () {
      if (sheet.open) renderDisplay();
    });

    $("password-form").addEventListener("submit", submitPassword);
    ["current", "new", "repeat"].forEach(function (name) {
      field(name).addEventListener("input", function () { setFieldError(name, ""); });
    });
  }

  // After a login: the initials, and the settings so the app knows them before the profile opens.
  function refresh() {
    renderInitials();
    if (Vigora.session) loadProfile();
  }

  window.VigoraProfile = {
    setup: setup,
    refresh: refresh,
    open: open,
    close: close,
    getSettings: getSettings,
    saveSettings: saveSettings,
    onChange: function (listener) { listeners.push(listener); },
  };
})();

/* Citizen app: login, registration, the home screen with the incident types, sending a report and
 * the guide chat (the Vigora assistant) of each report. */
(function () {
  "use strict";

  var loginScreen = document.getElementById("login-screen");
  var appScreen = document.getElementById("app-screen");
  var form = document.getElementById("login-form");
  var errorBox = document.getElementById("login-error");
  var fullNameField = document.getElementById("full-name-field");
  var submitButton = document.getElementById("login-submit");
  var modeToggle = document.getElementById("mode-toggle");
  var demoAccounts = document.getElementById("demo-accounts");
  var loginTitle = document.getElementById("login-title");
  var connLabel = document.getElementById("conn");

  var registering = false;
  var socket = null;
  var online = null; // the connection state shown; null while connecting

  // Every text on screen comes from the dictionaries (shared/i18n.js and texts.js).
  function t(key, params) {
    return Vigora.t(key, params);
  }

  // ---------- 3D tilt ----------

  var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Tilt an element toward the mouse pointer and move its light reflex. Touch is left alone,
  // so scrolling on a phone never makes the cards wobble.
  function addTilt(element, maxDegrees) {
    if (reducedMotion) return;
    element.addEventListener("pointermove", function (event) {
      if (event.pointerType !== "mouse") return;
      var box = element.getBoundingClientRect();
      var x = (event.clientX - box.left) / box.width;
      var y = (event.clientY - box.top) / box.height;
      element.style.setProperty("--ry", ((x - 0.5) * maxDegrees).toFixed(2) + "deg");
      element.style.setProperty("--rx", ((0.5 - y) * maxDegrees).toFixed(2) + "deg");
      element.style.setProperty("--mx", (x * 100).toFixed(1) + "%");
      element.style.setProperty("--my", (y * 100).toFixed(1) + "%");
    });
    element.addEventListener("pointerleave", function () {
      element.style.setProperty("--rx", "0deg");
      element.style.setProperty("--ry", "0deg");
    });
  }

  addTilt(document.querySelector(".login-card"), 8);
  addTilt(document.getElementById("status-card"), 10);

  // ---------- Login and registration ----------

  function showError(text) {
    errorBox.textContent = text || "";
    errorBox.classList.toggle("hidden", !text);
  }

  // The texts of the login or registration mode (drawn again when the language changes).
  function labelMode() {
    submitButton.textContent = t(registering ? "login.register.submit" : "login.submit");
    loginTitle.textContent = t(registering ? "login.register.title" : "login.citizen.title");
    modeToggle.textContent = t(registering ? "login.toLogin" : "login.toRegister");
  }

  function setMode(register) {
    registering = register;
    fullNameField.classList.toggle("hidden", !register);
    demoAccounts.classList.toggle("hidden", register);
    labelMode();
    form.elements.password.autocomplete = register ? "new-password" : "current-password";
    showError("");
    (register ? form.elements.full_name : form.elements.username).focus();
  }
  labelMode();

  modeToggle.addEventListener("click", function () {
    setMode(!registering);
  });

  // In registration mode this runs before the login handler of Vigora.setupLogin and stops it.
  form.addEventListener(
    "submit",
    async function (event) {
      if (!registering) return;
      event.preventDefault();
      event.stopImmediatePropagation();

      var fullName = form.elements.full_name.value.trim();
      var username = form.elements.username.value.trim();
      var password = form.elements.password.value;
      if (fullName.length < 2) return showError(t("login.register.needName"));
      if (username.length < 3) return showError(t("login.register.shortUser"));
      if (password.length < 6) return showError(t("login.register.shortPass"));

      showError("");
      submitButton.disabled = true;
      try {
        var result = await Vigora.request("/api/auth/register", {
          method: "POST",
          json: { full_name: fullName, username: username, password: password },
        });
        Vigora.setSession(result);
        startApp();
      } catch (e) {
        showError(e.status === 409 ? t("login.register.taken") : e.message);
      } finally {
        submitButton.disabled = false;
      }
    },
    true
  );

  Vigora.setupLogin({ role: "citizen", onSuccess: startApp });

  // The profile builds its button and screen; its log-out button is #logout below.
  VigoraProfile.setup();

  document.getElementById("logout").addEventListener("click", async function () {
    // The next person on this browser must not get this citizen's witness questions.
    await disableNotifications();
    Vigora.logout();
    socket = null;
    if (reportSheet.open) reportSheet.close();
    resetWitness();
    resetChat();
    listRequest++; // drop a list that is still loading
    reportList.innerHTML = "";
    shownReports = null;
    reportCount.textContent = "";
    form.reset();
    appScreen.classList.add("hidden");
    loginScreen.classList.remove("hidden");
    Vigora.reveal(loginScreen);
  });

  // ---------- Home ----------

  function setConnection(value) {
    online = value;
    connLabel.classList.toggle("online", online === true);
    connLabel.classList.toggle("offline", online !== true);
    connLabel.textContent = t(online === null ? "conn.connecting" : online ? "conn.online" : "conn.offline");
  }

  function renderGreeting() {
    var name = (Vigora.session.user.full_name || "").trim().split(/\s+/)[0];
    // The name is put in after the text is escaped, so it can carry the <span>.
    document.getElementById("greeting").innerHTML = name
      ? Vigora.escapeHtml(t("c.greetingName", { name: "\u0000" })).replace(
          "\u0000", '<span class="name">' + Vigora.escapeHtml(name) + "</span>"
        )
      : Vigora.escapeHtml(t("c.greetingNoName"));
  }

  // Line icons per incident type. A type without one falls back to the icon from /api/meta.
  var SVG_START =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
  var TYPE_ICONS = {
    // Heart with a pulse line
    medical: '<path d="M19.5 12.6 12 20l-7.5-7.4A4.8 4.8 0 0 1 12 6.3a4.8 4.8 0 0 1 7.5 6.3z"/><path d="M4 12h4l1.5-2.5 3 5L14 12h6"/>',
    // Flame
    fire: '<path d="M12 21c3.9 0 6.5-2.6 6.5-6.2 0-3.6-2.6-5.9-4-8.8-.4 2-1.6 3.4-2.8 3.9C12 7 10.6 4.6 8.6 3c.2 3-3.1 5.6-3.1 10.3C5.5 18.2 8.2 21 12 21z"/><path d="M12 21c-1.7 0-3-1.2-3-3 0-2 1.5-3 2.2-4.8 1.3 1.1 3.8 2.6 3.8 4.8 0 1.8-1.3 3-3 3z"/>',
    // Shield with an exclamation mark
    violence: '<path d="M12 3 5 6v5.5c0 4.3 3 8 7 9.5 4-1.5 7-5.2 7-9.5V6z"/><path d="M12 8v4.5M12 16h.01"/>',
    // Car
    accident: '<path d="M5 16.5V12l1.8-4.6A2 2 0 0 1 8.7 6h6.6a2 2 0 0 1 1.9 1.4L19 12v4.5"/><path d="M4 12h16v4.5H4z"/><circle cx="7.5" cy="18" r="1.5"/><circle cx="16.5" cy="18" r="1.5"/>',
    // Eye
    suspicious: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    // Three dots in a circle
    other: '<circle cx="12" cy="12" r="9"/><path d="M8 12h.01M12 12h.01M16 12h.01" stroke-width="2.6"/>',
  };

  function typeIconHtml(type) {
    var path = TYPE_ICONS[type.key];
    return path ? SVG_START + path + "</svg>" : Vigora.escapeHtml(type.icon);
  }

  function renderTypes(meta) {
    var grid = document.getElementById("type-grid");
    grid.innerHTML = meta.types
      .map(function (type) {
        return (
          '<button type="button" class="type-tile glow-card rise" data-type="' + Vigora.escapeHtml(type.key) +
          '" style="--type-color:' + Vigora.escapeHtml(type.color) + '">' +
          (type.life_threatening ? '<span class="type-urgent">' + Vigora.escapeHtml(t("c.urgent")) + "</span>" : "") +
          '<span class="type-icon" aria-hidden="true">' + typeIconHtml(type) + "</span>" +
          '<span class="type-label">' + Vigora.escapeHtml(Vigora.label("type", type.key, type.label)) + "</span>" +
          "</button>"
        );
      })
      .join("");
    Vigora.reveal(grid); // the tiles rise in one by one
  }

  async function loadTypes() {
    var grid = document.getElementById("type-grid");
    grid.innerHTML = '<p class="hint grid-message">' + Vigora.escapeHtml(t("common.loading")) + "</p>";
    try {
      renderTypes(await Vigora.loadMeta());
    } catch (e) {
      grid.innerHTML =
        '<p class="error-text grid-message">' + Vigora.escapeHtml(e.message) + "</p>";
    }
  }

  // ---------- Report ----------

  var SOFIA = [42.6977, 23.3219];
  var MAX_PEOPLE = 100;

  var reportSheet = document.getElementById("report-sheet");
  var reportForm = document.getElementById("report-form");
  var reportError = document.getElementById("report-error");
  var reportSubmit = document.getElementById("report-submit");
  var description = document.getElementById("report-description");
  var photoInput = document.getElementById("report-photo");
  photoInput.addEventListener("change", function () { showPhotoChosen(photoInput); });
  var peopleValue = document.getElementById("people-value");
  var peopleMinus = document.getElementById("people-minus");
  var peoplePlus = document.getElementById("people-plus");

  var myLocation = null; // [lat, lng] from the GPS, if the citizen allowed it
  var reportMap = null;
  var reportPin = null;
  var currentType = null;
  var people = 0;
  var sending = false;

  var statusCard = document.getElementById("status-card");

  // text and chip are keys; extra is added after the text (the GPS accuracy).
  var locationStatus = null;
  function setLocationStatus(state, text, chip, extra) {
    locationStatus = { state: state, text: text, chip: chip, extra: extra || "" };
    statusCard.dataset.state = state;
    document.getElementById("loc-text").textContent = t(text) + (extra || "");
    document.getElementById("loc-chip").textContent = chip === "GPS" ? "GPS" : t(chip);
  }

  // Ask for the GPS location. Without it the map starts in Sofia.
  // done(ok) is optional and is called once the browser answers.
  function locate(done) {
    if (!navigator.geolocation) {
      setLocationStatus("off", "c.loc.pick", "c.loc.noGps");
      if (done) done(false);
      return;
    }
    if (!myLocation) setLocationStatus("pending", "c.loc.searching", "GPS");
    navigator.geolocation.getCurrentPosition(
      function (position) {
        myLocation = [position.coords.latitude, position.coords.longitude];
        var accuracy = Math.round(position.coords.accuracy || 0);
        setLocationStatus("found", "c.loc.found", "c.loc.gpsOn", accuracy ? " · ±" + Vigora.formatDistance(accuracy) : "");
        locationChanged();
        if (done) done(true);
      },
      function () {
        // Denied or unavailable: the citizen places the pin by hand.
        if (!myLocation) setLocationStatus("off", "c.loc.pick", "c.loc.gpsOff");
        if (done) done(false);
      },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 }
    );
  }

  function pinIcon() {
    return L.divIcon({
      className: "vigora-icon",
      html: '<div class="marker-pin"></div>',
      iconSize: [30, 30],
      iconAnchor: [15, 36],
    });
  }

  function ensureMap() {
    if (reportMap) return;
    reportMap = Vigora.makeMap(document.getElementById("report-map"), { zoom: 16 });
    reportPin = L.marker(SOFIA, { icon: pinIcon(), draggable: true, keyboard: true }).addTo(reportMap);
    reportMap.on("click", function (e) {
      reportPin.setLatLng(e.latlng);
    });
  }

  function setPeople(value) {
    people = Math.max(0, Math.min(MAX_PEOPLE, value));
    peopleValue.textContent = people;
    peopleMinus.disabled = people === 0;
    peoplePlus.disabled = people === MAX_PEOPLE;
  }

  peopleMinus.addEventListener("click", function () { setPeople(people - 1); });
  peoplePlus.addEventListener("click", function () { setPeople(people + 1); });

  description.addEventListener("input", function () {
    document.getElementById("report-count").textContent = description.value.length;
  });

  function showReportError(text) {
    reportError.textContent = text || "";
    reportError.classList.toggle("hidden", !text);
  }

  function setSending(value) {
    sending = value;
    reportSubmit.disabled = value;
    reportSubmit.textContent = t(value ? "c.report.sending" : "c.report.send");
  }

  // The file input is hidden behind the "take a photo" button, so say when a photo is attached.
  function showPhotoChosen(input) {
    var chosen = input.files && input.files.length > 0;
    document.getElementById(input.id + "-chosen").classList.toggle("hidden", !chosen);
  }

  function openReport(typeKey) {
    var type = Vigora.meta && Vigora.meta.byKey[typeKey];
    if (!type) return;
    currentType = type;

    var icon = document.getElementById("report-icon");
    icon.innerHTML = typeIconHtml(type);
    icon.style.setProperty("--type-color", type.color);
    document.getElementById("report-title").textContent = Vigora.label("type", type.key, type.label);
    document.getElementById("report-danger").classList.toggle("hidden", !type.life_threatening);

    reportForm.reset();
    showPhotoChosen(photoInput);
    document.getElementById("report-count").textContent = "0";
    setPeople(0);
    setSending(false);
    showReportError("");

    reportSheet.showModal();
    ensureMap();
    var known = currentLocation();
    var start = known || SOFIA;
    reportPin.setLatLng(start);
    reportMap.setView(start, known ? 17 : 14, { animate: false });
    // The map was measured while hidden; let Leaflet read its real size now.
    requestAnimationFrame(function () {
      reportMap.invalidateSize();
    });
  }

  document.getElementById("type-grid").addEventListener("click", function (event) {
    var tile = event.target.closest(".type-tile");
    if (tile) openReport(tile.dataset.type);
  });

  function sentMessage(result) {
    if (result.merged) return t("c.sent.merged");
    if (result.witnesses_asked > 0) return t("c.sent.asked", { people: Vigora.people(result.witnesses_asked) });
    return t("c.sent.plain");
  }

  reportForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (sending || !currentType) return;

    var point = reportPin.getLatLng();
    var data = new FormData();
    data.append("type", currentType.key);
    data.append("lat", point.lat.toFixed(6));
    data.append("lng", point.lng.toFixed(6));
    data.append("description", description.value.trim());
    data.append("people_affected", String(people));
    if (photoInput.files && photoInput.files[0]) data.append("photo", photoInput.files[0]);

    showReportError("");
    setSending(true);
    try {
      var result = await Vigora.request("/api/reports", { method: "POST", form: data });
      reportSheet.close();
      // The chat opens at once: the steps and the first question are already in it.
      openChat(result.report_id, { sent: result, type: currentType.key });
      loadMyReports();
    } catch (e) {
      showReportError(e.message);
    } finally {
      setSending(false);
    }
  });

  // Close buttons, and a click on the dark area around a sheet. Escape is handled by <dialog>.
  [reportSheet].forEach(function (sheet) {
    sheet.addEventListener("click", function (event) {
      if (event.target.closest("[data-close]") || event.target === sheet) sheet.close();
    });
  });

  // ---------- My reports ----------

  var reportList = document.getElementById("my-reports");
  var reportCount = document.getElementById("my-reports-count");
  var listRequest = 0; // only the newest load may draw the list
  var shownReports = null; // ids already drawn; null until the list is drawn the first time

  function statusPillClass(status) {
    if (status === "resolved") return "pill pill-green";
    if (status === "false_report") return "pill pill-red";
    return "pill pill-blue";
  }

  // The way a report goes from sent to resolved, drawn as a track of five steps.
  var TRACK = ["new", "assigned", "accepted", "on_scene", "resolved"];

  function trackHtml(status) {
    var stopped = status === "false_report";
    var reached = stopped ? 0 : TRACK.indexOf(status);
    var steps = TRACK.map(function (key, i) {
      var state = i < reached ? "done" : i === reached ? "current" : "";
      if (status === "resolved" && i === reached) state = "done";
      return '<i class="' + state + '"></i>';
    }).join("");
    var progress = Math.max(0, reached) / (TRACK.length - 1); // how far the orange line reaches
    return '<div class="report-track' + (stopped ? " stopped" : "") + '" style="--progress:' + progress +
      '" aria-hidden="true">' + steps + "</div>";
  }

  // Motion of a card: the first list rises in; later, a new report drops in and a card whose
  // status just changed slides in again. The other cards stay still when the list is redrawn.
  function reportMotion(report, highlightId) {
    if (!shownReports) return " rise";
    if (report.incident_id === highlightId) return " changed";
    if (!shownReports[report.id]) return " is-new";
    return "";
  }

  function reportHtml(report, highlightId) {
    var type = Vigora.meta && Vigora.meta.byKey[report.type];
    var meta = Vigora.timeAgo(report.created_at);
    if (report.confirmations > 0) meta += ", " + t("c.confirmedBy", { people: Vigora.people(report.confirmations) });
    return (
      '<article class="report-item' + reportMotion(report, highlightId) + '"' +
      (type ? ' style="--type-color:' + Vigora.escapeHtml(type.color) + '"' : "") + ">" +
      '<div class="report-top">' +
      '<span class="report-type">' + Vigora.escapeHtml(Vigora.label("type", report.type, report.type_label)) + "</span>" +
      '<span class="' + statusPillClass(report.status) + '">' +
      Vigora.escapeHtml(Vigora.label("status", report.status, report.status_label)) + "</span>" +
      "</div>" +
      (report.description ? '<p class="report-desc">' + Vigora.escapeHtml(report.description) + "</p>" : "") +
      trackHtml(report.status) +
      '<p class="report-meta">' + Vigora.escapeHtml(meta) + "</p>" +
      chatButtonHtml(report) +
      "</article>"
    );
  }

  // The loaded list, drawn without loading it again (also when the language changes).
  function drawReports(highlightId) {
    reportList.innerHTML = myReports.length
      ? myReports.map(function (r) { return reportHtml(r, highlightId); }).join("")
      : '<p class="report-empty">' + Vigora.escapeHtml(t("c.noReports")) + "</p>";
  }

  // highlightId: the incident whose status just changed, so its card flashes once.
  async function loadMyReports(highlightId) {
    var request = ++listRequest;
    if (!reportList.children.length) {
      reportList.innerHTML = '<p class="hint">' + Vigora.escapeHtml(t("common.loading")) + "</p>";
    }
    try {
      var reports = await Vigora.request("/api/reports/mine");
      try {
        await Vigora.loadMeta(); // for the type colors; the list also works without them
      } catch (e) {
        /* ignore */
      }
      if (request !== listRequest) return;
      myReports = reports;
      reportCount.textContent = reports.length ? String(reports.length) : "";
      drawReports(highlightId);
      shownReports = {};
      reports.forEach(function (r) { shownReports[r.id] = true; });
      Vigora.reveal(reportList);
      if (chat) {
        var shown = findReport(chat.reportId);
        if (shown) setChatClosed(OPEN_STATUSES.indexOf(shown.status) === -1);
      }
      loadUnread(reports);
    } catch (e) {
      if (request !== listRequest) return;
      reportList.innerHTML = '<p class="error-text">' + Vigora.escapeHtml(e.message) + "</p>";
    }
  }

  // ---------- Witness mode: location ----------

  var WITNESS_KEY = "vigora.citizen.witness";
  var SHARE_EVERY_MS = 60000;

  var witnessCard = document.querySelector(".witness-card");
  var witnessSwitch = document.getElementById("witness-switch");
  var witnessLoc = document.getElementById("witness-loc");
  var locationSheet = document.getElementById("location-sheet");
  var locationError = document.getElementById("location-error");

  var witnessOn = false;
  var manualLocation = null; // [lat, lng] chosen on the map; kept in memory only
  var locationMap = null;
  var locationMarker = null;

  // A point picked by hand wins over the GPS, because the citizen chose it on purpose.
  function currentLocation() {
    return manualLocation || myLocation;
  }

  function renderWitnessLocation() {
    witnessLoc.textContent = t(manualLocation ? "c.witness.manual" : myLocation ? "c.witness.gps" : "c.witness.unknown");
    witnessLoc.classList.toggle("set", Boolean(currentLocation()));
  }

  // Send the location to the server while witness mode is on. Called right away, after every
  // (re)connect and every minute, so the server never holds a stale point.
  function shareLocation() {
    var point = currentLocation();
    if (!witnessOn || !socket || !point) return;
    socket.send({ type: "location", lat: point[0], lng: point[1] });
  }

  function locationChanged() {
    renderWitnessLocation();
    shareLocation();
  }

  function setWitness(on, remember) {
    witnessOn = on;
    witnessSwitch.setAttribute("aria-checked", on ? "true" : "false");
    witnessCard.classList.toggle("on", on);
    if (remember) {
      try {
        sessionStorage.setItem(WITNESS_KEY, on ? "on" : "off");
      } catch (e) {
        /* storage blocked: the switch still works until the tab closes */
      }
    }
    if (on) {
      shareLocation();
      // Only when the citizen just switched it on, not when the choice is restored on load.
      if (remember && !currentLocation()) Vigora.toast(t("c.witness.pickToast"));
      // Asking for notification permission must come from a click, so only then may we ask.
      enableNotifications(remember);
    } else {
      if (socket) socket.send({ type: "location_off" });
      // Only when the citizen turns it off. A new tab starts with the switch off (for example
      // when opened from a notification), and that must not cancel the notifications.
      if (remember) disableNotifications();
    }
  }

  // ---------- Witness mode: notifications when the app is closed ----------
  // The push code is shared with the profile (Vigora.push in vigora.js).

  function enableNotifications(askPermission) {
    return Vigora.push.enable(askPermission);
  }

  function disableNotifications() {
    return Vigora.push.disable();
  }

  function storedWitnessChoice() {
    try {
      return sessionStorage.getItem(WITNESS_KEY) === "on";
    } catch (e) {
      return false;
    }
  }

  witnessSwitch.addEventListener("click", function () {
    var on = !witnessOn;
    setWitness(on, true);
    // Turned off in the profile: switching witness mode on here means the citizen wants the
    // questions again, so the setting follows.
    if (on && VigoraProfile.getSettings().witness_questions === false) {
      VigoraProfile.saveSettings({ witness_questions: true }).then(function (ok) {
        if (ok) Vigora.toast(t("c.witness.backOn"));
      });
    }
  });

  setInterval(shareLocation, SHARE_EVERY_MS);

  function placeLocationMarker(point) {
    if (locationMarker) locationMarker.setLatLng(point);
    else locationMarker = L.marker(point, { icon: Vigora.meIcon(), keyboard: false }).addTo(locationMap);
  }

  function showLocationError(text) {
    locationError.textContent = text || "";
    locationError.classList.toggle("hidden", !text);
  }

  document.getElementById("pick-location").addEventListener("click", function () {
    showLocationError("");
    locationSheet.showModal();
    if (!locationMap) {
      locationMap = Vigora.makeMap(document.getElementById("location-map"), { zoom: 14 });
      // A tap sets the location; this is the way to do it on a computer without GPS.
      locationMap.on("click", function (e) {
        manualLocation = [e.latlng.lat, e.latlng.lng];
        placeLocationMarker(manualLocation);
        showLocationError("");
        locationChanged();
      });
    }
    var point = currentLocation();
    if (point) placeLocationMarker(point);
    locationMap.setView(point || SOFIA, point ? 16 : 13, { animate: false });
    requestAnimationFrame(function () {
      locationMap.invalidateSize();
    });
  });

  document.getElementById("use-gps").addEventListener("click", function () {
    var button = this;
    button.disabled = true;
    showLocationError("");
    locate(function (ok) {
      button.disabled = false;
      if (!ok) {
        showLocationError(t("c.loc.noAccess"));
        return;
      }
      manualLocation = null;
      locationChanged();
      placeLocationMarker(myLocation);
      locationMap.setView(myLocation, 16);
    });
  });

  locationSheet.addEventListener("click", function (event) {
    if (event.target.closest("[data-close]") || event.target === locationSheet) locationSheet.close();
  });

  // ---------- Witness mode: questions ----------

  var questionSheet = document.getElementById("question-sheet");
  var questionError = document.getElementById("question-error");
  var questionTimer = document.getElementById("question-timer");
  var questionPhoto = document.getElementById("question-photo");
  questionPhoto.addEventListener("change", function () { showPhotoChosen(questionPhoto); });
  var answerButtons = questionSheet.querySelectorAll("[data-answer]");

  var queue = []; // questions waiting to be shown, oldest first
  var seenIds = {}; // every request_id ever queued, so a question never shows twice
  var currentQuestion = null;
  var answering = false;
  var timerId = null;
  var questionMap = null;
  var questionLayers = null;

  function deadlineOf(question) {
    var asked = question.asked_at;
    // The server sends UTC; add the zone if it is missing.
    if (!/[zZ]|[+-]\d\d:?\d\d$/.test(asked)) asked += "Z";
    return new Date(asked).getTime() + (question.expires_in_min || 10) * 60000;
  }

  function enqueue(question, isNew) {
    if (!question || seenIds[question.request_id]) return;
    seenIds[question.request_id] = true;
    question.deadline = deadlineOf(question);
    if (question.deadline <= Date.now()) return;
    queue.push(question);
    if (isNew && navigator.vibrate) navigator.vibrate([200, 100, 200]);
    if (!currentQuestion) showNextQuestion();
  }

  async function loadPendingQuestions() {
    try {
      var pending = await Vigora.request("/api/witness/pending");
      // The server sends the newest first; the oldest expires first, so it goes first.
      pending.reverse().forEach(function (q) {
        enqueue(q, false);
      });
    } catch (e) {
      /* the next connect tries again */
    }
  }

  function formatLeft(ms) {
    var seconds = Math.max(0, Math.ceil(ms / 1000));
    var minutes = Math.floor(seconds / 60);
    return minutes + ":" + String(seconds % 60).padStart(2, "0");
  }

  function tick() {
    if (!currentQuestion) return;
    var left = currentQuestion.deadline - Date.now();
    if (left <= 0) {
      finishQuestion(); // time is up: hide it and go on
      return;
    }
    questionTimer.textContent = t("c.q.timer", { time: formatLeft(left) });
    questionTimer.classList.toggle("soon", left < 60000);
  }

  function setAnswering(value) {
    answering = value;
    answerButtons.forEach(function (button) {
      button.disabled = value;
    });
  }

  function showQuestionError(text) {
    questionError.textContent = text || "";
    questionError.classList.toggle("hidden", !text);
  }

  function drawQuestionMap(question) {
    if (!questionMap) {
      questionMap = Vigora.makeMap(document.getElementById("question-map"), { zoom: 16 });
      questionLayers = L.layerGroup().addTo(questionMap);
    }
    questionLayers.clearLayers();
    var incident = [question.lat, question.lng];
    L.marker(incident, { icon: Vigora.incidentIcon(question.type), keyboard: false }).addTo(questionLayers);
    var me = currentLocation();
    if (me) {
      L.marker(me, { icon: Vigora.meIcon(), keyboard: false }).addTo(questionLayers);
      questionMap.fitBounds([incident, me], { padding: [30, 30], maxZoom: 17, animate: false });
    } else {
      questionMap.setView(incident, 16, { animate: false });
    }
    requestAnimationFrame(function () {
      questionMap.invalidateSize();
    });
  }

  function showNextQuestion() {
    clearInterval(timerId);
    currentQuestion = null;
    while (queue.length && queue[0].deadline <= Date.now()) queue.shift();
    if (!queue.length) {
      if (questionSheet.open) questionSheet.close();
      return;
    }
    var question = queue.shift();
    currentQuestion = question;

    var type = Vigora.meta && Vigora.meta.byKey[question.type];
    var icon = document.getElementById("question-icon");
    icon.innerHTML = type ? typeIconHtml(type) : "";
    icon.style.setProperty("--type-color", type ? type.color : Vigora.typeColor("other"));
    labelQuestion(question);
    questionPhoto.value = "";
    showPhotoChosen(questionPhoto);
    showQuestionError("");
    setAnswering(false);

    if (!questionSheet.open) questionSheet.showModal();
    drawQuestionMap(question);
    tick();
    timerId = setInterval(tick, 1000);
  }

  // The question's texts, built from its type in the current language (drawn again when the
  // language changes). The server's own text is the fallback for a type we don't know.
  function labelQuestion(question) {
    var typeLabel = Vigora.label("type", question.type, question.type_label);
    document.getElementById("question-where").textContent =
      t("c.q.where", { type: typeLabel, distance: Vigora.formatDistance(question.distance_m) });
    document.getElementById("question-text").textContent = VigoraI18n.has("c.q." + question.type)
      ? (question.violent ? t("c.q.warn") : "") +
        t("c.q.text", { type: typeLabel.toLowerCase(), question: t("c.q." + question.type) })
      : question.question;
  }

  // Leave the current question (answered, expired or closed) and show the next one.
  function finishQuestion() {
    currentQuestion = null;
    showNextQuestion();
  }

  async function answer(value) {
    if (!currentQuestion || answering) return;
    var question = currentQuestion;
    var data = new FormData();
    data.append("answer", value);
    if (value === "yes" && questionPhoto.files && questionPhoto.files[0]) {
      data.append("photo", questionPhoto.files[0]);
    }
    showQuestionError("");
    setAnswering(true);
    try {
      await Vigora.request("/api/witness/" + question.request_id, { method: "POST", form: data });
      Vigora.toast(t(value === "yes" ? "c.answer.thanksYes" : "c.answer.thanks"));
      finishQuestion();
    } catch (e) {
      setAnswering(false);
      if (e.status) {
        // The server refused it (for example the time ran out): say why and go on.
        Vigora.toast(e.message, { error: true });
        finishQuestion();
      } else {
        // No connection: keep the question so the citizen can try again.
        showQuestionError(e.message);
      }
    }
  }

  answerButtons.forEach(function (button) {
    button.addEventListener("click", function () {
      answer(button.dataset.answer);
    });
  });

  questionSheet.addEventListener("click", function (event) {
    if (event.target.closest("[data-close]") || event.target === questionSheet) questionSheet.close();
  });

  // Closed with the button or Escape without answering: skip to the next question.
  questionSheet.addEventListener("close", function () {
    if (currentQuestion) finishQuestion();
  });

  function resetWitness() {
    clearInterval(timerId);
    queue = [];
    seenIds = {};
    currentQuestion = null;
    manualLocation = null;
    if (questionSheet.open) questionSheet.close();
    if (locationSheet.open) locationSheet.close();
    try {
      sessionStorage.removeItem(WITNESS_KEY); // the next person in this tab decides for themselves
    } catch (e) {
      /* ignore */
    }
    setWitness(false, false);
    renderWitnessLocation();
  }

  // ---------- Guide chat: the citizen, the Vigora assistant and the 112 operator ----------

  var chatSheet = document.getElementById("chat-sheet");
  var chatList = document.getElementById("chat-list");
  var chatForm = document.getElementById("chat-form");
  var chatInput = document.getElementById("chat-input");
  var chatSend = document.getElementById("chat-send");
  var chatCount = document.querySelector("#chat-count span");
  var chatTyping = document.getElementById("chat-typing");
  var chatError = document.getElementById("chat-error");
  var chatClosedNote = document.getElementById("chat-closed");

  var CHAT_MAX = 500;
  var OPEN_STATUSES = ["new", "assigned", "accepted", "on_scene"];
  var UNREAD_CHECK_MAX = 5; // open reports whose chat is checked for new messages
  var LOCAL_ID_BASE = 1e12; // ids of messages still being sent: after every real id

  var chat = null; // the open chat: {reportId, messages, closed, sending}
  var chatRequest = 0;
  var localId = 0;
  var myReports = []; // the last loaded list of my reports
  var unread = {}; // report id -> messages from 112 not seen yet

  // The newest message id seen per report, kept in this browser per account.
  function seenKey() {
    return "vigora.citizen.chatSeen." + (Vigora.session && Vigora.session.user ? Vigora.session.user.id : "");
  }

  function seenMap() {
    try {
      return JSON.parse(localStorage.getItem(seenKey()) || "{}") || {};
    } catch (e) {
      return {};
    }
  }

  function markSeen(reportId, messages) {
    var last = 0;
    messages.forEach(function (m) { if (!m.local && m.id > last) last = m.id; });
    unread[reportId] = 0;
    var seen = seenMap();
    if ((seen[reportId] || 0) >= last) return;
    seen[reportId] = last;
    try {
      localStorage.setItem(seenKey(), JSON.stringify(seen));
    } catch (e) {
      /* only the badge depends on it */
    }
  }

  function countUnread(reportId, messages) {
    var seen = seenMap()[reportId] || 0;
    return messages.filter(function (m) { return m.role !== "citizen" && m.id > seen; }).length;
  }

  function findReport(reportId) {
    return myReports.filter(function (r) { return r.id === reportId; })[0] || null;
  }

  // ----- My reports: a chat button with the unread badge under each report -----

  var CHAT_ICON =
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 12a8 8 0 0 1-11.6 7.1L4 20l1-4.1A8 8 0 1 1 20 12z"/></svg>';

  function chatButtonHtml(report) {
    var count = unread[report.id] || 0;
    var name = t("chat.assistant");
    var label = count ? t("c.chat.unread", { name: name, count: count }) : name;
    return (
      '<button type="button" class="btn report-chat" data-chat-report="' + report.id + '" aria-label="' +
      Vigora.escapeHtml(label) + '">' +
      CHAT_ICON + "<span>" + Vigora.escapeHtml(name) + "</span>" +
      (count ? '<span class="chat-badge" aria-hidden="true">' + count + "</span>" : "") +
      "</button>"
    );
  }

  function updateBadges() {
    reportList.querySelectorAll("[data-chat-report]").forEach(function (button) {
      var report = findReport(Number(button.dataset.chatReport));
      if (report) button.outerHTML = chatButtonHtml(report);
    });
  }

  // Unread messages of the newest open reports (a closed case gets no new questions).
  async function loadUnread(reports) {
    var open = reports.filter(function (r) { return OPEN_STATUSES.indexOf(r.status) !== -1; }).slice(0, UNREAD_CHECK_MAX);
    await Promise.all(open.map(async function (r) {
      try {
        var data = await Vigora.request("/api/reports/" + r.id + "/chat");
        unread[r.id] = chat && chat.reportId === r.id ? 0 : countUnread(r.id, data.messages);
      } catch (e) {
        /* the badge is an extra */
      }
    }));
    updateBadges();
  }

  reportList.addEventListener("click", function (event) {
    var button = event.target.closest("[data-chat-report]");
    if (button) openChat(Number(button.dataset.chatReport));
  });

  // ----- The chat screen -----

  function showChatError(text) {
    chatError.textContent = text || "";
    chatError.classList.toggle("hidden", !text);
  }

  function setTyping(on) {
    chatTyping.classList.toggle("hidden", !on);
    if (on) VigoraChat.scrollToEnd(chatList);
  }

  function updateCount() {
    var length = chatInput.value.length;
    chatCount.textContent = length;
    chatCount.parentNode.classList.toggle("near", length > CHAT_MAX - 50);
  }

  function updateSendState() {
    var empty = !chatInput.value.trim();
    chatSend.disabled = !chat || chat.sending || chat.closed || empty;
  }

  // Let the field grow with the text, up to its max-height.
  function fitInput() {
    chatInput.style.height = "auto";
    chatInput.style.height = chatInput.scrollHeight + 2 + "px";
  }

  function setChatClosed(closed) {
    chat.closed = closed;
    chatForm.classList.toggle("hidden", closed);
    chatClosedNote.classList.toggle("hidden", !closed);
  }

  function messageNode(m, waiting, isNew) {
    var holder = document.createElement("div");
    holder.innerHTML = VigoraChat.messageHtml(m, {
      viewer: "citizen",
      waiting: Boolean(waiting[m.id]),
      canAnswer: !chat.closed && !chat.sending,
      isNew: isNew,
    });
    return holder.firstChild;
  }

  // Draw the whole list (when it opens, or after a failed send).
  function renderChat() {
    var intro = chatList.querySelector(".chat-intro");
    var waiting = VigoraChat.waitingIds(chat.messages);
    chatList.innerHTML = "";
    if (intro) chatList.appendChild(intro);
    chat.messages.forEach(function (m) { chatList.appendChild(messageNode(m, waiting, false)); });
    chatList.scrollTop = chatList.scrollHeight;
  }

  // Add new messages at the bottom; the list is a live region, so only additions are announced.
  function addMessages(incoming) {
    if (!chat) return;
    var known = {};
    chat.messages.forEach(function (m) { known[m.id] = true; });
    var fresh = (incoming || []).filter(function (m) { return m && m.report_id === chat.reportId && !known[m.id]; });
    // My message from the server replaces the oldest one still being sent.
    fresh.forEach(function (m) {
      if (m.role !== "citizen") return;
      var local = chat.messages.filter(function (x) { return x.local; })[0];
      if (!local) return;
      chat.messages.splice(chat.messages.indexOf(local), 1);
      var node = chatList.querySelector('.chat-msg[data-id="' + local.id + '"]');
      if (node) node.remove();
    });
    var added = VigoraChat.merge(chat.messages, fresh);
    if (!added.length) return;

    var waiting = VigoraChat.waitingIds(chat.messages);
    added.forEach(function (m) {
      var before = m.local ? null : chatList.querySelector(".chat-msg.is-sending");
      chatList.insertBefore(messageNode(m, waiting, true), before);
    });
    // Answered questions lose their buttons.
    chatList.querySelectorAll(".chat-replies").forEach(function (group) {
      if (!waiting[Number(group.closest(".chat-msg").dataset.id)]) group.remove();
    });
    if (document.visibilityState === "visible") markSeen(chat.reportId, chat.messages);
    VigoraChat.scrollToEnd(chatList);
  }

  async function loadChat() {
    var request = ++chatRequest;
    var id = chat.reportId;
    try {
      var data = await Vigora.request("/api/reports/" + id + "/chat");
      if (request !== chatRequest || !chat || chat.reportId !== id) return;
      var locals = chat.messages.filter(function (m) { return m.local; });
      chat.messages = [];
      VigoraChat.merge(chat.messages, data.messages.concat(locals));
      renderChat();
      markSeen(id, chat.messages);
      updateBadges();
    } catch (e) {
      if (request === chatRequest) showChatError(e.message);
    }
  }

  // The line under the title and the line about a report that was just sent (above the
  // messages); drawn again when the language changes.
  function labelChat() {
    var report = findReport(chat.reportId);
    var type = chat.type || (report ? report.type : null);
    var typeLabel = type ? Vigora.label("type", type, report ? report.type_label : type) : "";
    document.getElementById("chat-sub").textContent = typeLabel
      ? t("c.chat.sub", { type: typeLabel })
      : t("c.chat.yourReport");
    var intro = chatList.querySelector(".chat-intro");
    if (intro && chat.sent) intro.textContent = sentMessage(chat.sent);
  }

  // options.sent: the answer to a report that was just sent (a line about it goes above the
  // messages); options.type: its type key.
  function openChat(reportId, options) {
    options = options || {};
    var report = findReport(reportId);
    chat = { reportId: reportId, messages: [], closed: false, sending: false, sent: options.sent || null, type: options.type || null };
    chatRequest++;
    chatList.innerHTML = chat.sent ? '<p class="chat-intro"></p>' : "";
    labelChat();
    setChatClosed(Boolean(report) && OPEN_STATUSES.indexOf(report.status) === -1);
    showChatError("");
    setTyping(false);
    chatInput.value = "";
    updateCount();
    fitInput();
    updateSendState();
    if (!chatSheet.open) chatSheet.showModal();
    loadChat();
  }

  async function sendChat(body, shownText) {
    if (!chat || chat.sending || chat.closed) return;
    var id = chat.reportId;
    var local = {
      id: LOCAL_ID_BASE + ++localId,
      local: true,
      report_id: id,
      role: "citizen",
      kind: body.text ? "text" : "answer",
      text: shownText,
      question_key: body.question_key || null,
    };
    chat.sending = true;
    showChatError("");
    if (body.text) {
      chatInput.value = "";
      updateCount();
      fitInput();
    }
    updateSendState();
    addMessages([local]);
    setTyping(true);
    try {
      var result = await Vigora.request("/api/reports/" + id + "/chat", { method: "POST", json: body });
      if (chat && chat.reportId === id) addMessages(result.messages);
    } catch (e) {
      if (!chat || chat.reportId !== id) return;
      chat.messages = chat.messages.filter(function (m) { return m.id !== local.id; });
      if (body.text && !chatInput.value) {
        chatInput.value = body.text; // nothing typed is lost
        updateCount();
        fitInput();
      }
      showChatError(e.message);
      if (e.status === 409) loadMyReports(); // the case may have closed
      renderChat();
    } finally {
      if (chat && chat.reportId === id) {
        chat.sending = false;
        setTyping(false);
        updateSendState();
      }
    }
  }

  chatList.addEventListener("click", function (event) {
    var button = event.target.closest("[data-reply-key]");
    if (!button || !chat || chat.sending) return;
    button.closest(".chat-replies").querySelectorAll("button").forEach(function (b) { b.disabled = true; });
    sendChat({ question_key: button.dataset.replyKey, option: button.dataset.replyOption }, button.textContent);
  });

  chatForm.addEventListener("submit", function (event) {
    event.preventDefault();
    var text = chatInput.value.trim().slice(0, CHAT_MAX);
    if (text) sendChat({ text: text }, text);
  });

  // Enter sends; Shift+Enter makes a new line. Not while a word is being composed (IME).
  chatInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!chatSend.disabled) chatForm.requestSubmit();
    }
  });

  chatInput.addEventListener("input", function () {
    updateCount();
    fitInput();
    updateSendState();
  });

  chatSheet.addEventListener("click", function (event) {
    if (event.target.closest("[data-close]")) chatSheet.close();
  });

  chatSheet.addEventListener("close", function () {
    chat = null;
    chatRequest++;
    updateBadges();
  });

  // Back to the app after a while: what came in meanwhile counts as seen now.
  document.addEventListener("visibilitychange", function () {
    if (chat && document.visibilityState === "visible") {
      markSeen(chat.reportId, chat.messages);
      updateBadges();
    }
  });

  function onChatMessage(m) {
    if (chat && m.report_id === chat.reportId) {
      addMessages([m]);
      if (m.role === "operator" && navigator.vibrate) navigator.vibrate(150);
      return;
    }
    if (m.role === "citizen") return;
    unread[m.report_id] = (unread[m.report_id] || 0) + 1;
    if (!findReport(m.report_id)) loadMyReports();
    else updateBadges();
    if (m.kind === "notice") {
      Vigora.toast(t("c.chat.noticeToast"), { error: true });
    } else if (m.role === "operator") {
      Vigora.toast(t("c.chat.operatorToast"));
      if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
    }
  }

  function resetChat() {
    unread = {};
    myReports = [];
    if (chatSheet.open) chatSheet.close();
    chat = null;
  }

  // ---------- Profile (shared/profile.js) ----------

  // Witness questions turned off in the profile: stop sharing the location too, so nothing is
  // sent that would not be used.
  VigoraProfile.onChange(function (settings) {
    if (!settings.witness_questions && witnessOn) setWitness(false, true);
  });

  // ---------- Live events ----------

  function onEvent(event, data) {
    if (event === "report.status") {
      Vigora.toast(t("c.statusToast", { status: Vigora.label("status", data.status, data.status_label) }));
      loadMyReports(data.incident_id);
    } else if (event === "witness.question") {
      enqueue(data, true);
    } else if (event === "chat_message") {
      onChatMessage(data);
    }
  }

  // After every (re)connect: send the location again and pick up questions missed while offline.
  function onOpen() {
    shareLocation();
    loadPendingQuestions();
    if (chat) loadChat(); // messages that came while offline
  }

  function startApp() {
    loginScreen.classList.add("hidden");
    appScreen.classList.remove("hidden");
    renderGreeting();
    VigoraProfile.refresh();
    Vigora.reveal(appScreen);
    loadTypes();
    setConnection(null);
    loadMyReports();
    setWitness(storedWitnessChoice(), false);
    renderWitnessLocation();
    socket = Vigora.connect({ onStatus: setConnection, onEvent: onEvent, onOpen: onOpen });
    locate();
  }

  // ---------- Language ----------

  // A new language: everything drawn by this file is drawn again, without loading it again and
  // without losing what was typed or which sheet is open.
  document.addEventListener("languagechange", function () {
    labelMode();
    if (!Vigora.session) return;
    setConnection(online);
    renderGreeting();
    if (Vigora.meta) renderTypes(Vigora.meta);
    if (locationStatus) {
      setLocationStatus(locationStatus.state, locationStatus.text, locationStatus.chip, locationStatus.extra);
    }
    renderWitnessLocation();
    if (shownReports) drawReports(null);
    if (reportSheet.open && currentType) {
      document.getElementById("report-title").textContent = Vigora.label("type", currentType.key, currentType.label);
      setSending(sending);
    }
    if (currentQuestion) {
      labelQuestion(currentQuestion);
      tick();
    }
    if (chat) labelChat();
  });

  // The chat's messages are written by the server: loaded again once it knows the new language.
  document.addEventListener("languagesaved", function () {
    if (chat) loadChat();
  });

  // A login from earlier in this tab is reused; an account of another role is dropped.
  var session = Vigora.session;
  if (session && session.user && session.user.role === "citizen") {
    startApp();
  } else {
    if (session) Vigora.setSession(null);
    loginScreen.classList.remove("hidden");
    Vigora.reveal(loginScreen);
  }
})();

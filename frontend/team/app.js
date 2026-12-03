/* Team app: the team's current task from 112 and one button for the next step. */
(function () {
  "use strict";

  // The one next step for each status: the status it sends (the button text is tm.next.<status>).
  var NEXT_STEP = {
    assigned: "accepted",
    accepted: "on_scene",
    on_scene: "resolved",
  };
  var STEPS = ["accepted", "on_scene", "resolved"]; // their names are tm.step.<status>
  var STEPS_DONE = { assigned: 0, accepted: 1, on_scene: 2, resolved: 3 };

  function t(key, params) {
    return Vigora.t(key, params);
  }

  var loginScreen = document.getElementById("login-screen");
  var appScreen = document.getElementById("app");
  var connLabel = document.getElementById("conn");
  var loadingBox = document.getElementById("loading");
  var idleBox = document.getElementById("idle");
  var taskBox = document.getElementById("task");

  var socket = null;
  var map = null;
  var loadRequest = 0; // only the newest answer may draw the screen
  var lastTaskId; // undefined until the first load, so the first load does not vibrate
  var drawnTaskId = null; // the task on screen, so only a new one drops in
  var busy = false;
  var online = null; // the connection state shown; null while connecting
  var shown = null; // {task, team} on screen, drawn again when the language changes

  // ---------- Login ----------

  Vigora.setupLogin({ role: "team", onSuccess: start });

  // The profile builds its button and its screen; its log-out button is #logout below.
  VigoraProfile.setup();

  document.getElementById("logout").addEventListener("click", function () {
    stop();
    Vigora.logout();
    document.getElementById("login-form").reset();
    appScreen.classList.add("hidden");
    loginScreen.classList.remove("hidden");
    Vigora.reveal(loginScreen);
  });

  function setConnection(value) {
    online = value;
    connLabel.classList.toggle("online", online === true);
    connLabel.classList.toggle("offline", online !== true);
    connLabel.textContent = t(online === null ? "conn.connecting" : online ? "conn.online" : "conn.offline");
  }

  // ---------- Loading ----------

  async function load() {
    var request = ++loadRequest;
    try {
      var data = await Vigora.request("/api/teams/me");
      if (request !== loadRequest) return;
      render(data);
    } catch (e) {
      if (request !== loadRequest) return;
      loadingBox.classList.add("hidden");
      Vigora.toast(e.message, { error: true });
    }
  }

  var shownTeam = null;

  function labelTeam(team) {
    shownTeam = team;
    document.getElementById("team-name").textContent =
      team.name + ", " + Vigora.label("teamKind", team.kind, team.kind_label);
  }

  function render(data) {
    var team = data.team;
    labelTeam(team);
    loadingBox.classList.add("hidden");

    var task = data.task;
    var taskId = task ? task.id : null;
    if (lastTaskId !== undefined && taskId !== null && taskId !== lastTaskId) {
      // A new task while the app is open: a short buzz, on phones that support it.
      if (navigator.vibrate) navigator.vibrate([300, 150, 300]);
    }
    lastTaskId = taskId;

    if (!task) {
      removeMap();
      drawnTaskId = null;
      taskBox.classList.add("hidden");
      taskBox.innerHTML = "";
      idleBox.classList.remove("hidden");
      return;
    }
    idleBox.classList.add("hidden");
    taskBox.classList.remove("hidden");
    renderTask(task, team);
  }

  // ---------- Task card ----------

  function renderTask(task, team) {
    var esc = Vigora.escapeHtml;
    var type = (Vigora.meta && Vigora.meta.byKey[task.type]) || null;
    var next = NEXT_STEP[task.status];
    shown = { task: task, team: team };
    var confirmations = (task.reports_count - 1) + task.witness_yes;
    var descriptions = task.reports
      .map(function (r) { return (r.description || "").trim(); })
      .filter(Boolean);

    // A task that was not on screen before drops in with a short orange glow; a redraw of the
    // same task (a new status) stays still.
    var fresh = task.id !== drawnTaskId;
    drawnTaskId = task.id;

    var html = "";
    if (task.status === "assigned") {
      html += '<div class="task-banner" role="alert">' + esc(t("tm.banner")) + "</div>";
    }

    html +=
      '<article class="task-card' + (fresh ? " is-new" : "") + '">' +
        '<div class="task-map" id="task-map" aria-label="' + esc(t("tm.mapLabel")) + '"></div>' +
        '<div class="task-body">' +
          '<div class="task-head">' +
            "<div>" +
              '<h1 class="task-type display">' +
                (type && type.icon ? '<span class="icon" aria-hidden="true">' + esc(type.icon) + "</span>" : "") +
                esc(Vigora.label("type", task.type, task.type_label)) +
              "</h1>" +
              '<p class="task-meta">' + esc(t("tm.received", {
                status: Vigora.label("status", task.status, task.status_label),
                time: Vigora.clock(task.created_at),
              })) + "</p>" +
            "</div>" +
            '<div class="task-urgency level-' + esc(task.level) + '" title="' + esc(t("tm.urgency")) + '">' +
              "<strong>" + esc(task.urgency) + "</strong>" +
              "<small>" + esc(Vigora.label("level", task.level, task.level)) + "</small>" +
            "</div>" +
          "</div>" +
          progressHtml(task.status) +
          '<dl class="facts">' +
            "<div><dt>" + esc(t("tm.affected")) + "</dt><dd>" + esc(task.people_affected) + "</dd></div>" +
            "<div><dt>" + esc(t("tm.confirmations")) + "</dt><dd>" + esc(confirmations) + "</dd></div>" +
            "<div><dt>" + esc(t("tm.photos")) + "</dt><dd>" + esc(t(task.has_photo ? "tm.yes" : "tm.no")) + "</dd></div>" +
          "</dl>" +
          '<section class="descriptions">' +
            '<h2 class="eyebrow">' + esc(t("tm.descriptions")) + "</h2>" +
            (descriptions.length
              ? "<ul>" + descriptions.map(function (d) { return "<li>" + esc(d) + "</li>"; }).join("") + "</ul>"
              : '<p class="hint">' + esc(t("tm.noDescription")) + "</p>") +
          "</section>" +
          '<div class="task-actions">' +
            (next
              ? '<button type="button" class="btn btn-next" id="next-step" data-status="' + esc(next) + '"' +
                  (busy ? " disabled" : "") + ">" + esc(t("tm.next." + task.status)) +
                "</button>"
              : "") +
            '<a class="nav-link" target="_blank" rel="noopener" href="' + esc(directionsUrl(task)) + '">' +
              esc(t("tm.navigate")) +
            "</a>" +
          "</div>" +
        "</div>" +
      "</article>";

    removeMap();
    taskBox.innerHTML = html;

    var button = document.getElementById("next-step");
    if (button) button.addEventListener("click", function () { sendStatus(button); });

    drawMap(task, team);
  }

  function progressHtml(status) {
    var done = STEPS_DONE[status] || 0;
    return (
      '<ol class="progress" aria-label="' + Vigora.escapeHtml(t("tm.progress")) + '">' +
      STEPS.map(function (step, index) {
        var state = index < done ? "done" : index === done ? "next" : "";
        return '<li class="' + state + '">' + Vigora.escapeHtml(t("tm.step." + step)) + "</li>";
      }).join("") +
      "</ol>"
    );
  }

  function directionsUrl(task) {
    return "https://www.google.com/maps/dir/?api=1&destination=" + task.lat + "," + task.lng;
  }

  // ---------- Map ----------

  // The card is drawn again on every change, so the map is made again too, without animations.
  function drawMap(task, team) {
    var element = document.getElementById("task-map");
    if (!element || typeof L === "undefined") return;
    map = Vigora.makeMap(element, { center: [task.lat, task.lng], zoom: 15, animate: false });
    var incidentMarker = L.marker([task.lat, task.lng], {
      icon: Vigora.incidentIcon(task.type, { level: task.level }),
      keyboard: false,
    }).addTo(map);
    var teamMarker = L.marker([team.lat, team.lng], {
      icon: Vigora.teamIcon(team),
      keyboard: false,
    }).addTo(map);
    var bounds = L.latLngBounds([incidentMarker.getLatLng(), teamMarker.getLatLng()]);
    map.invalidateSize({ animate: false }); // the card was just drawn; measure it first
    map.fitBounds(bounds, { padding: [48, 48], maxZoom: 16, animate: false });
  }

  function removeMap() {
    if (map) map.remove();
    map = null;
  }

  // ---------- Next step ----------

  async function sendStatus(button) {
    if (busy) return;
    busy = true;
    button.disabled = true;
    try {
      await Vigora.request("/api/teams/me/status", {
        method: "POST",
        json: { status: button.dataset.status },
      });
      if (button.dataset.status === "resolved") Vigora.toast(t("tm.done"));
    } catch (e) {
      Vigora.toast(e.message, { error: true });
    } finally {
      busy = false;
      button.disabled = false;
      load();
    }
  }

  // ---------- Start and stop ----------

  function onEvent(event) {
    if (event === "team.task") load();
  }

  function start() {
    VigoraProfile.refresh();
    loginScreen.classList.add("hidden");
    appScreen.classList.remove("hidden");
    loadingBox.classList.remove("hidden");
    setConnection(null);

    Vigora.loadMeta()
      .then(function () { if (lastTaskId) load(); }) // the type icon needs the meta data
      .catch(function () { /* the card works without the icons */ });
    load();
    // onOpen also runs after every reconnect, so a task sent while offline is not missed.
    socket = Vigora.connect({ onStatus: setConnection, onEvent: onEvent, onOpen: load });
  }

  function stop() {
    loadRequest++;
    if (socket) socket.close();
    socket = null;
    removeMap();
    lastTaskId = undefined;
    drawnTaskId = null;
    shown = null;
    shownTeam = null;
    taskBox.innerHTML = "";
    taskBox.classList.add("hidden");
    idleBox.classList.add("hidden");
    document.getElementById("team-name").textContent = "";
  }

  // ---------- Language ----------

  // A new language: the task card is drawn again from what is loaded (the same task, so it
  // does not drop in again).
  document.addEventListener("languagechange", function () {
    if (!Vigora.session) return;
    setConnection(online);
    if (shownTeam) labelTeam(shownTeam);
    if (shown && !taskBox.classList.contains("hidden")) renderTask(shown.task, shown.team);
  });

  // A login from earlier in this tab is reused; an account of another role is dropped.
  var session = Vigora.session;
  if (session && session.user && session.user.role === "team") {
    start();
  } else {
    if (session) Vigora.setSession(null);
    loginScreen.classList.remove("hidden");
    Vigora.reveal(loginScreen);
  }
})();

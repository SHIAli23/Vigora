/* Operator 112 panel: live stats, the incident queue by urgency, and the map with
   incidents and teams. */
(function () {
  "use strict";

  var STATS_EVERY_MS = 15000;
  var INCIDENTS_EVERY_MS = 30000; // waiting time raises the urgency, so reload now and then
  var OPEN_STATUSES = ["new", "assigned", "accepted", "on_scene"];
  var LEVEL_WORDS = { critical: "критичен", high: "висок", medium: "среден", low: "нисък" };
  var LEVEL_ORDER = { low: 0, medium: 1, high: 2, critical: 3 };

  var loginScreen = document.getElementById("login-screen");
  var panel = document.getElementById("panel");
  var connLabel = document.getElementById("conn");
  var resetDialog = document.getElementById("reset-dialog");
  var queueList = document.getElementById("queue-list");
  var queueCount = document.getElementById("queue-count");

  var socket = null;
  var statsTimer = null;
  var incidentsTimer = null;
  var statsRequest = 0; // only the newest answer may draw the stats
  var incidentsRequest = 0; // the same for the incident list
  var map = null;
  var teamLayer = null;
  var incidentLayer = null;
  var teamMarkers = {}; // team id -> marker

  var incidents = new Map(); // incident id -> summary from the server
  var incidentMarkers = new Map(); // incident id -> marker
  var selectedId = null;
  var changedIds = new Set(); // tickets to highlight once on the next draw
  var newIds = new Set(); // new incidents: they drop in with a short orange glow on the next draw

  // ---------- Login ----------

  Vigora.setupLogin({ role: "operator", onSuccess: startPanel });

  // The profile builds its button and its panel; its "Изход" button is #logout below.
  VigoraProfile.setup({ panel: true });

  document.getElementById("logout").addEventListener("click", function () {
    stopPanel();
    Vigora.logout();
    document.getElementById("login-form").reset();
    panel.classList.add("hidden");
    loginScreen.classList.remove("hidden");
    Vigora.reveal(loginScreen);
  });

  function setConnection(online) {
    connLabel.classList.toggle("online", online);
    connLabel.classList.toggle("offline", !online);
    connLabel.textContent = online ? "На линия" : "Няма връзка";
  }

  // ---------- Stats ----------

  // Seconds as "45 с" or "3 мин"; "—" when there is nothing to measure yet.
  function formatWait(seconds) {
    if (seconds == null) return "—";
    if (seconds < 60) return seconds + " с";
    return Math.round(seconds / 60) + " мин";
  }

  function setStat(id, value) {
    var el = document.getElementById(id);
    var text = String(value);
    if (el.textContent !== text) {
      var first = el.textContent === "—";
      el.textContent = text;
      if (first) return;
      // A short flash, so a change is noticed without staring at the numbers.
      el.classList.remove("changed");
      void el.offsetWidth;
      el.classList.add("changed");
    }
  }

  async function loadStats() {
    var request = ++statsRequest;
    try {
      var stats = await Vigora.request("/api/stats");
      if (request !== statsRequest) return;
      setStat("stat-open", stats.open);
      setStat("stat-critical", stats.critical);
      setStat("stat-confirmed", stats.confirmed);
      setStat("stat-confirm-time", formatWait(stats.avg_seconds_to_confirmation));
      setStat("stat-teams", stats.teams_available + "/" + stats.teams_total);
      // "online" counts open connections per role, e.g. {"operator": 1, "citizen": 3}.
      setStat("stat-online", (stats.online && stats.online.citizen) || 0);
      document.getElementById("stat-critical-box").classList.toggle("alert", stats.critical > 0);
    } catch (e) {
      /* The next round tries again; the connection status shows the problem. */
    }
  }

  // ---------- Incident queue ----------

  // The highest urgency first; equal urgency: the one waiting longest first.
  function sortedIncidents() {
    return Array.from(incidents.values()).sort(function (a, b) {
      if (b.urgency !== a.urgency) return b.urgency - a.urgency;
      return a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0;
    });
  }

  function confirmations(incident) {
    return (incident.reports_count - 1) + incident.witness_yes;
  }

  function pillsHtml(incident) {
    var pills = [];
    if (incident.confirmed) {
      pills.push('<span class="pill pill-green">Потвърден от ' + Vigora.escapeHtml(Vigora.people(confirmations(incident))) + "</span>");
    } else if (incident.witnesses_asked > 0) {
      pills.push('<span class="pill">Чака свидетели (' + incident.witnesses_asked + ")</span>");
    }
    if (incident.witness_no > 0) {
      pills.push('<span class="pill pill-red">Отхвърлен от ' + Vigora.escapeHtml(Vigora.people(incident.witness_no)) + "</span>");
    }
    if (incident.has_photo) pills.push('<span class="pill">Снимка</span>');
    if (incident.photo_warning) pills.push('<span class="pill pill-red">Съмнителна снимка</span>');
    if (incident.photo_mismatch) pills.push('<span class="pill pill-amber">Снимката не съвпада</span>');
    if (incident.assigned_team) {
      pills.push('<span class="pill pill-blue">' + Vigora.escapeHtml(incident.status_label) + "</span>");
    }
    return pills.length ? '<span class="ticket-pills">' + pills.join("") + "</span>" : "";
  }

  function ticketHtml(incident) {
    var classes = ["ticket", "level-" + incident.level];
    if (incident.id === selectedId) classes.push("selected");
    if (newIds.has(incident.id)) classes.push("is-new");
    else if (changedIds.has(incident.id)) classes.push("changed");
    var affected = incident.people_affected > 0
      ? incident.people_affected + " засегнати"
      : "Брой засегнати не е посочен";
    var level = LEVEL_WORDS[incident.level] || incident.level;
    return (
      '<button type="button" class="' + classes.join(" ") + '" data-id="' + incident.id + '"' +
      ' aria-pressed="' + (incident.id === selectedId) + '"' +
      ' aria-label="' + Vigora.escapeHtml(incident.type_label + ", спешност " + Math.round(incident.urgency) + ", " + level) + '">' +
      '<span class="ticket-score"><b>' + Math.round(incident.urgency) + "</b><small>" + Vigora.escapeHtml(level) + "</small></span>" +
      '<span class="ticket-body">' +
      '<span class="ticket-top"><span class="ticket-type">' + Vigora.escapeHtml(incident.type_label) + "</span>" +
      '<span class="ticket-time">' + Vigora.escapeHtml(Vigora.timeAgo(incident.created_at)) + "</span></span>" +
      '<span class="ticket-people">' + Vigora.escapeHtml(affected) + "</span>" +
      pillsHtml(incident) +
      "</span></button>"
    );
  }

  function renderQueue() {
    var list = sortedIncidents();
    queueCount.textContent = list.length ? String(list.length) : "";
    if (!list.length) {
      queueList.innerHTML =
        '<div class="queue-empty"><p>Няма активни сигнали.</p>' +
        '<p class="hint">Новите ще се появят тук автоматично.</p></div>';
    } else {
      var scroll = queueList.scrollTop;
      queueList.innerHTML = list.map(ticketHtml).join("");
      queueList.scrollTop = scroll;
    }
    changedIds.clear();
    newIds.clear();
    renderIncidentMarkers();
  }

  queueList.addEventListener("click", function (event) {
    var ticket = event.target.closest(".ticket");
    if (ticket) select(Number(ticket.dataset.id));
  });

  // ---------- Incident markers ----------

  function incidentTooltip(incident) {
    return (
      "<b>" + Vigora.escapeHtml(incident.type_label) + "</b><br>" +
      "Спешност " + Math.round(incident.urgency) + " · " + Vigora.escapeHtml(LEVEL_WORDS[incident.level] || incident.level)
    );
  }

  function renderIncidentMarkers() {
    if (!incidentLayer) return;
    // Remove the markers of incidents that are gone.
    incidentMarkers.forEach(function (marker, id) {
      if (!incidents.has(id)) {
        incidentLayer.removeLayer(marker);
        incidentMarkers.delete(id);
      }
    });
    incidents.forEach(function (incident, id) {
      var icon = Vigora.incidentIcon(incident.type, { level: incident.level, selected: id === selectedId });
      // Critical ones lie on top, then by urgency; the selected one above all.
      var z = LEVEL_ORDER[incident.level] * 1000 + Math.round(incident.urgency) + (id === selectedId ? 10000 : 0);
      var marker = incidentMarkers.get(id);
      if (!marker) {
        marker = L.marker([incident.lat, incident.lng], { icon: icon, zIndexOffset: z, keyboard: false });
        marker.bindTooltip("", { direction: "top", offset: [0, -16], className: "team-tip" });
        marker.on("click", function () { select(id); });
        marker.addTo(incidentLayer);
        incidentMarkers.set(id, marker);
      } else {
        marker.setLatLng([incident.lat, incident.lng]);
        marker.setIcon(icon);
        marker.setZIndexOffset(z);
      }
      marker.setTooltipContent(incidentTooltip(incident));
    });
  }

  // ---------- Selection ----------

  function select(id) {
    var incident = incidents.get(id);
    if (!incident) return;
    selectedId = id;
    renderQueue();
    var ticket = queueList.querySelector('.ticket[data-id="' + id + '"]');
    if (ticket) ticket.scrollIntoView({ block: "nearest" });
    if (map) map.panTo([incident.lat, incident.lng], { animate: true });
    openDetail(id);
  }

  // ---------- Detail ----------

  var detailBody = document.getElementById("detail-body");
  var detailEmpty = document.getElementById("detail-empty");
  var detailId = null; // stays after the incident closes, so the final state can be read
  var detail = null; // the last loaded detail
  var detailRequest = 0;
  var busy = false; // an action is running
  var photoUrls = new Map(); // photo name -> blob URL (the endpoint needs the login)

  // Situation guide of the open incident (GET /api/incidents/{id}/guide), kept apart from the detail.
  var guide = null;
  var guideRequest = 0;
  var guideStepsOpen = false; // "Какво вижда подателят" stays open across live updates
  var askingKeys = new Set(); // questions being sent right now
  var guideTimer = null; // ends the "анализира се…" spinner when the model's time is up
  var AUTO_SOURCE = "автоматичен анализ";
  // The model gets about this long on the server (GUIDE_MODEL_TIMEOUT_S, 60 s by default).
  var MODEL_WAIT_MS = 60000;
  var MODEL_SEEN_KEY = "vigora.operator.guideModelSeen";

  function openDetail(id) {
    if (detailId !== id) {
      detail = null;
      guide = null;
      guideStepsOpen = false;
      askingKeys.clear();
      resetChat();
      detailBody.innerHTML = '<p class="hint detail-loading">Зареждане…</p>';
      // Another incident: the panel slides in (short, and it never waits for anything).
      detailBody.classList.remove("slide-in");
      void detailBody.offsetWidth;
      detailBody.classList.add("slide-in");
    }
    detailId = id;
    detailEmpty.classList.add("hidden");
    detailBody.classList.remove("hidden");
    detailBody.scrollTop = 0;
    loadDetail();
  }

  function closeDetail() {
    detailRequest++;
    guideRequest++;
    clearTimeout(guideTimer);
    resetChat();
    detailId = null;
    detail = null;
    guide = null;
    detailBody.innerHTML = "";
    detailBody.classList.add("hidden");
    detailEmpty.classList.remove("hidden");
  }

  async function loadDetail() {
    if (detailId === null) return;
    loadGuide();
    loadChat();
    var request = ++detailRequest;
    var id = detailId;
    try {
      var data = await Vigora.request("/api/incidents/" + id);
      if (request !== detailRequest) return;
      detail = data;
      renderDetail();
    } catch (e) {
      if (request !== detailRequest) return;
      if (e.status === 404) {
        closeDetail(); // deleted, e.g. by a demo reset
      } else {
        detailBody.innerHTML = '<p class="error-text detail-loading">' + Vigora.escapeHtml(e.message) + "</p>";
      }
    }
  }

  function signed(points) {
    if (points < 0) return '<span class="minus">−' + Math.abs(points) + "</span>";
    return "+" + points;
  }

  function headerHtml(d) {
    var level = LEVEL_WORDS[d.level] || d.level;
    var status = Vigora.escapeHtml(d.status_label) +
      (d.assigned_team ? ": " + Vigora.escapeHtml(d.assigned_team.name) : "");
    return (
      '<header class="detail-head level-' + Vigora.escapeHtml(d.level) + '">' +
      '<span class="ticket-score detail-score"><b>' + Math.round(d.urgency) + "</b><small>" + Vigora.escapeHtml(level) + "</small></span>" +
      '<div class="detail-title"><h2>' + Vigora.escapeHtml(d.type_label) + "</h2>" +
      "<p>" + status + ". Получен в " + Vigora.clock(d.created_at) + ".</p></div>" +
      '<button type="button" class="btn btn-small btn-quiet detail-replay" data-action="replay">Повторение</button>' +
      '<button type="button" class="detail-close" data-action="close" aria-label="Затвори детайлите">' +
      '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>' +
      "</button></header>"
    );
  }

  function breakdownHtml(d) {
    var rows = (d.urgency_breakdown || []).map(function (item) {
      return "<tr><td>" + Vigora.escapeHtml(item.label) + '</td><td class="num">' + signed(item.points) + "</td></tr>";
    });
    rows.push('<tr class="total"><td>Общо</td><td class="num">' + Math.round(d.urgency) + "</td></tr>");
    return (
      '<section class="detail-section"><h3>Защо е с тази спешност</h3>' +
      '<table class="breakdown"><tbody>' + rows.join("") + "</tbody></table></section>"
    );
  }

  function witnessesHtml(d) {
    var asked = d.witnesses_asked;
    var body;
    if (!asked) {
      body = '<p class="hint">Нямаше хора наблизо, споделили местоположение.</p>';
    } else {
      var waiting = Math.max(0, asked - d.witness_yes - d.witness_no - d.witness_unsure);
      var part = function (n, cls) {
        return n ? '<i class="' + cls + '" style="width:' + (n / asked) * 100 + '%"></i>' : "";
      };
      body =
        '<div class="witness-bar" role="img" aria-label="Отговори на свидетели">' +
        part(d.witness_yes, "yes") + part(d.witness_no, "no") + part(d.witness_unsure, "unsure") + part(waiting, "waiting") +
        "</div>" +
        '<p class="witness-counts"><span>Да: <b>' + d.witness_yes + "</b></span><span>Не: <b>" + d.witness_no +
        "</b></span><span>Не виждат: <b>" + d.witness_unsure + "</b></span><span>Чакат: <b>" + waiting + "</b></span></p>";
    }
    if (d.reports_count > 1) {
      var others = d.reports_count - 1;
      body += '<p class="witness-more">' +
        (others === 1 ? "Още 1 човек е подал" : "Още " + others + " души са подали") +
        " отделен сигнал за същото място.</p>";
    }
    return '<section class="detail-section"><h3>Свидетели наблизо</h3>' + body + "</section>";
  }

  function teamsHtml(d) {
    var canAssign = d.status === "new" || d.status === "assigned";
    var list = d.team_candidates || [];
    var body = list.length
      ? list.map(function (team, i) {
          return (
            '<li class="candidate glow-card' + (i === 0 ? " preferred" : "") + '">' +
            '<span class="candidate-main"><b>' + Vigora.escapeHtml(team.name) + "</b>" +
            (i === 0 ? '<span class="pill pill-orange">Препоръчан</span>' : "") +
            '<small>' + Vigora.escapeHtml(team.kind_label) + " · " + Vigora.escapeHtml(Vigora.formatDistance(team.distance_m)) +
            " · около " + team.eta_min + " мин</small></span>" +
            '<button type="button" class="btn btn-small ' + (i === 0 ? "btn-primary" : "btn-quiet") + '"' +
            ' data-action="assign" data-team="' + team.id + '"' + (canAssign && !busy ? "" : " disabled") + ">Изпрати</button></li>"
          );
        }).join("")
      : '<li class="hint">Няма свободен подходящ екип в момента.</li>';
    return '<section class="detail-section"><h3>Екипи</h3><ul class="candidates">' + body + "</ul></section>";
  }

  function reportsHtml(d) {
    var items = d.reports.map(function (r) {
      var affected = r.people_affected > 0 ? r.people_affected + " засегнати" : "Брой засегнати не е посочен";
      return (
        '<li class="report"><p class="report-text' + (r.description ? "" : " empty") + '">' +
        Vigora.escapeHtml(r.description || "Без описание") + "</p>" +
        '<p class="report-meta">' + Vigora.clock(r.created_at) + " · " + Vigora.escapeHtml(affected) +
        " · доверие на подателя: " + Math.round(r.reporter_trust) + "/100</p></li>"
      );
    });
    return (
      '<section class="detail-section"><h3>Сигнали от граждани (' + d.reports.length + ")</h3>" +
      '<ul class="reports">' + items.join("") + "</ul></section>"
    );
  }

  function photoNames(d) {
    var names = d.reports.map(function (r) { return r.photo; }).filter(Boolean);
    return names.concat(d.witness_photos || []);
  }

  // What the photo check found, by level. Signals for the operator, never a verdict.
  var PHOTO_LEVELS = {
    ok: { text: "Изглежда истинска", pill: "pill-green" },
    check: { text: "Провери", pill: "pill-amber" },
    warning: { text: "Внимание", pill: "pill-red" },
  };

  // Photo name -> {level, reasons}. Photos saved before checks existed have none.
  function photoChecks(d) {
    var checks = new Map();
    (d.photo_checks || []).forEach(function (c) { checks.set(c.name, c); });
    return checks;
  }

  function photoBadgeHtml(check) {
    var level = check && PHOTO_LEVELS[check.level];
    if (!level) return "";
    return '<span class="pill ' + level.pill + ' photo-badge">' + Vigora.escapeHtml(level.text) + "</span>";
  }

  // Photo name -> what our trained classifier saw. Only when the photo check with the model is on.
  function photoAnalyses(d) {
    var analyses = new Map();
    (d.photo_analysis || []).forEach(function (a) { analyses.set(a.name, a); });
    return analyses;
  }

  // "Модел: пожар (92%) — съвпада". Green when it matches, amber when it does not, grey otherwise.
  function photoModelHtml(analysis) {
    if (!analysis) return "";
    var text = "Модел: " + analysis.label_bg + " (" + Math.round(analysis.confidence * 100) + "%)";
    var tone = "photo-model-neutral";
    if (analysis.matches === true) {
      text += " — съвпада";
      tone = "photo-model-match";
    } else if (analysis.matches === false) {
      text += " — не съвпада със сигнала";
      tone = "photo-model-mismatch";
    } else if (analysis.verdict) {
      text += " — " + analysis.verdict;
    }
    return '<span class="photo-model ' + tone + '" title="' + Vigora.escapeHtml(analysis.description) + '">' +
      Vigora.escapeHtml(text) + "</span>";
  }

  // Photo name -> where it probably comes from (our real-vs-AI model + the photo check).
  function photoOrigins(d) {
    var origins = new Map();
    (d.photo_origin || []).forEach(function (o) { origins.set(o.name, o); });
    return origins;
  }

  // "Произход: вероятно генерирана (84%)", coloured by level: green ok, amber check, red warning.
  function photoOriginHtml(origin) {
    if (!origin) return "";
    var text = "Произход: " + origin.short;
    if (origin.confidence !== null && origin.confidence !== undefined) {
      text += " (" + Math.round(origin.confidence * 100) + "%)";
    }
    return '<span class="photo-origin photo-origin-' + Vigora.escapeHtml(origin.level) + '" title="' +
      Vigora.escapeHtml(origin.line) + '">' + Vigora.escapeHtml(text) + "</span>";
  }

  function photoOriginReasonsHtml(origin) {
    if (!origin || !origin.reasons.length) return "";
    return '<p class="photo-origin-reasons">' + Vigora.escapeHtml(origin.text + ": " + origin.reasons.join("; ")) + "</p>";
  }

  function photoReasonsHtml(check) {
    if (!check || !check.reasons.length) return "";
    return '<ul class="photo-reasons">' + check.reasons.map(function (reason) {
      return "<li>" + Vigora.escapeHtml(reason) + "</li>";
    }).join("") + "</ul>";
  }

  function photosHtml(d) {
    var names = photoNames(d);
    if (!names.length) return "";
    var checks = photoChecks(d);
    var analyses = photoAnalyses(d);
    var origins = photoOrigins(d);
    var items = names.map(function (name) {
      var url = photoUrls.get(name);
      var check = checks.get(name);
      var level = check && PHOTO_LEVELS[check.level];
      return (
        '<div class="photo-item">' +
        '<button type="button" class="photo" data-action="photo" data-name="' + Vigora.escapeHtml(name) + '"' +
        ' aria-label="' + Vigora.escapeHtml("Отвори снимката" + (level ? " (" + level.text + ")" : "")) + '">' +
        (url ? '<img src="' + url + '" alt="">' : '<span class="photo-loading"></span>') +
        "</button>" +
        photoBadgeHtml(check) +
        photoModelHtml(analyses.get(name)) +
        photoOriginHtml(origins.get(name)) +
        "</div>"
      );
    });
    return (
      '<section class="detail-section"><h3>Снимки</h3>' +
      '<p class="photos-note">Проверката показва сигнали, не присъда.</p>' +
      (origins.size ? '<p class="photos-note photos-note-origin">Подсказка, не присъда.</p>' : "") +
      '<div class="photos">' + items.join("") + "</div></section>"
    );
  }

  function actionsHtml() {
    return (
      '<section class="detail-section detail-actions">' +
      '<button type="button" class="btn btn-primary" data-action="resolve"' + (busy ? " disabled" : "") + ">Приключи</button>" +
      '<button type="button" class="btn btn-quiet btn-outline-danger" data-action="false"' + (busy ? " disabled" : "") + ">Фалшив сигнал</button>" +
      "</section>"
    );
  }

  function historyHtml(d) {
    var items = d.events.map(function (e) {
      return '<li><time>' + Vigora.clock(e.created_at) + "</time><span>" + Vigora.escapeHtml(e.text) + "</span></li>";
    });
    return '<section class="detail-section"><h3>История</h3><ol class="history">' + items.join("") + "</ol></section>";
  }

  // ---------- Guide chat with the people who reported ----------
  //
  // One DOM node for the whole incident, moved into the "Насоки" section on every render, so
  // a live update never wipes what the operator is typing.

  var OPERATOR_CHAT_MAX = 300;
  var chatData = null; // GET /api/incidents/{id}/chat: {incident_id, reports, messages}
  var chatTab = null; // report id of the chat shown
  var chatRequest = 0;
  var chatSending = false;

  var chatNode = document.createElement("div");
  chatNode.className = "op-chat";
  chatNode.innerHTML =
    '<h4 class="guide-subtitle" id="op-chat-title">Чат с подателя</h4>' +
    '<div class="op-chat-tabs hidden" role="tablist" aria-label="Податели"></div>' +
    '<div class="op-chat-list" role="log" aria-live="polite" aria-relevant="additions" ' +
    'aria-labelledby="op-chat-title" tabindex="0"><p class="hint">Зареждане…</p></div>' +
    '<p class="error-text op-chat-error hidden" role="alert"></p>' +
    '<form class="chat-form op-chat-form" novalidate>' +
    '<div class="chat-input-wrap">' +
    '<label for="op-chat-input" class="sr-only">Съобщение до подателя</label>' +
    '<textarea id="op-chat-input" class="chat-input" rows="1" maxlength="300" autocomplete="off" ' +
    'placeholder="Напишете на подателя…" aria-describedby="op-chat-count"></textarea>' +
    '<span id="op-chat-count" class="chat-count" aria-live="off"><span>0</span>/300</span>' +
    "</div>" +
    '<button type="submit" class="btn btn-primary chat-send" aria-label="Изпрати съобщението на подателя">' +
    '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h13M13 6l6 6-6 6"/></svg>' +
    "</button></form>";

  var chatTabs = chatNode.querySelector(".op-chat-tabs");
  var chatList = chatNode.querySelector(".op-chat-list");
  var chatForm = chatNode.querySelector(".op-chat-form");
  var chatInput = chatNode.querySelector(".chat-input");
  var chatCount = chatNode.querySelector(".chat-count span");
  var chatSendButton = chatNode.querySelector(".chat-send");
  var chatError = chatNode.querySelector(".op-chat-error");

  function reportNumber(reportId) {
    var report = chatData && chatData.reports.filter(function (r) { return r.id === reportId; })[0];
    return report ? report.number : null;
  }

  function tabMessages(reportId) {
    return chatData ? chatData.messages.filter(function (m) { return m.report_id === reportId; }) : [];
  }

  function resetChat() {
    chatRequest++;
    chatData = null;
    chatTab = null;
    chatInput.value = "";
    chatTabs.innerHTML = "";
    chatTabs.classList.add("hidden");
    chatList.innerHTML = '<p class="hint">Зареждане…</p>';
    showChatError("");
    updateChatForm();
  }

  function showChatError(text) {
    chatError.textContent = text || "";
    chatError.classList.toggle("hidden", !text);
  }

  function updateChatForm() {
    var open = Boolean(detail) && OPEN_STATUSES.indexOf(detail.status) !== -1;
    chatForm.classList.toggle("hidden", !open || !chatData || !chatTab);
    var length = chatInput.value.length;
    chatCount.textContent = length;
    chatCount.parentNode.classList.toggle("near", length > OPERATOR_CHAT_MAX - 30);
    chatSendButton.disabled = chatSending || !chatInput.value.trim();
    chatInput.style.height = "auto";
    chatInput.style.height = chatInput.scrollHeight + 2 + "px";
  }

  // Tabs per person who reported, only when there is more than one. A tab with a danger
  // notice is marked, so it is not missed.
  function renderChatTabs() {
    var reports = chatData ? chatData.reports : [];
    chatTabs.classList.toggle("hidden", reports.length < 2);
    chatTabs.innerHTML = reports.map(function (r) {
      var selected = r.id === chatTab;
      var danger = tabMessages(r.id).some(function (m) { return m.kind === "notice"; });
      return (
        '<button type="button" role="tab" class="op-chat-tab' + (danger ? " danger" : "") + '" data-chat-tab="' + r.id +
        '" aria-selected="' + selected + '" tabindex="' + (selected ? 0 : -1) + '">' +
        "Подател " + r.number + (danger ? ' <span class="op-chat-danger-dot" aria-label="има опасност"></span>' : "") +
        "</button>"
      );
    }).join("");
  }

  function chatMessageHtml(m, waiting, isNew) {
    return VigoraChat.messageHtml(m, { viewer: "operator", waiting: Boolean(waiting[m.id]), isNew: isNew });
  }

  function renderChatList() {
    if (!chatData) return;
    var messages = tabMessages(chatTab);
    var waiting = VigoraChat.waitingIds(messages);
    chatList.innerHTML = messages.length
      ? messages.map(function (m) { return chatMessageHtml(m, waiting, false); }).join("")
      : '<p class="hint">Още няма съобщения.</p>';
    chatList.scrollTop = chatList.scrollHeight;
  }

  function renderChat() {
    renderChatTabs();
    renderChatList();
    updateChatForm();
  }

  async function loadChat() {
    if (detailId === null) return;
    var request = ++chatRequest;
    var id = detailId;
    try {
      var data = await Vigora.request("/api/incidents/" + id + "/chat");
      if (request !== chatRequest || id !== detailId) return;
      // Same incident and the same people: only add what is new, so the live region doesn't
      // read the whole chat again after every refresh of the detail.
      var sameReports = chatData && chatData.incident_id === data.incident_id &&
        chatData.reports.length === data.reports.length;
      if (sameReports) {
        data.messages.forEach(addChatMessage);
        return;
      }
      chatData = data;
      var ids = data.reports.map(function (r) { return r.id; });
      if (ids.indexOf(chatTab) === -1) chatTab = ids.length ? ids[ids.length - 1] : null; // the newest report
      renderChat();
    } catch (e) {
      if (request === chatRequest) chatList.innerHTML = '<p class="error-text">' + Vigora.escapeHtml(e.message) + "</p>";
    }
  }

  // A live message: added at the bottom when its tab is shown; the tabs show where it went.
  function addChatMessage(m) {
    if (!chatData || m.incident_id !== chatData.incident_id) return;
    if (reportNumber(m.report_id) === null) {
      loadChat(); // a new report joined the incident
      return;
    }
    var added = VigoraChat.merge(chatData.messages, [m]);
    if (!added.length) return;
    if (m.report_id !== chatTab) {
      renderChatTabs();
      return;
    }
    var messages = tabMessages(chatTab);
    var waiting = VigoraChat.waitingIds(messages);
    var empty = chatList.querySelector(".hint");
    if (empty) empty.remove();
    var holder = document.createElement("div");
    holder.innerHTML = chatMessageHtml(m, waiting, true);
    chatList.appendChild(holder.firstChild);
    // A question that got its answer no longer waits.
    chatList.querySelectorAll(".chat-options").forEach(function (line) {
      if (!waiting[Number(line.closest(".chat-msg").dataset.id)]) line.remove();
    });
    if (m.kind === "notice") renderChatTabs();
    VigoraChat.scrollToEnd(chatList);
  }

  chatTabs.addEventListener("click", function (event) {
    var tab = event.target.closest("[data-chat-tab]");
    if (!tab) return;
    chatTab = Number(tab.dataset.chatTab);
    renderChat();
    renderDetail(); // "Попитай подателя" now sends to this person
    var selected = chatTabs.querySelector('[aria-selected="true"]');
    if (selected) selected.focus();
  });

  // Arrow keys move between the tabs, as in any tab list.
  chatTabs.addEventListener("keydown", function (event) {
    if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
    var tabs = Array.prototype.slice.call(chatTabs.querySelectorAll("[data-chat-tab]"));
    var index = tabs.indexOf(document.activeElement);
    if (index === -1) return;
    event.preventDefault();
    var next = tabs[(index + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
    next.click();
  });

  chatForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    var text = chatInput.value.trim().slice(0, OPERATOR_CHAT_MAX);
    if (!text || chatSending || detailId === null || !chatTab) return;
    var id = detailId;
    chatSending = true;
    showChatError("");
    updateChatForm();
    try {
      var message = await Vigora.request("/api/incidents/" + id + "/chat", {
        method: "POST",
        json: { report_id: chatTab, text: text },
      });
      if (id === detailId) {
        chatInput.value = "";
        addChatMessage(message);
      }
    } catch (e) {
      if (id === detailId) showChatError(e.message);
    } finally {
      chatSending = false;
      updateChatForm();
    }
  });

  chatInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!chatSendButton.disabled) chatForm.requestSubmit();
    }
  });

  chatInput.addEventListener("input", updateChatForm);

  // Put the chat node into its place after the detail was drawn again, keeping the focus, the
  // cursor and the scroll position of the messages.
  function placeChat(focused, selection, listScroll) {
    var slot = detailBody.querySelector('[data-slot="chat"]');
    if (!slot) return;
    slot.replaceWith(chatNode);
    chatList.scrollTop = listScroll;
    updateChatForm();
    if (focused && chatNode.contains(focused)) {
      focused.focus({ preventScroll: true });
      if (selection && focused.setSelectionRange) focused.setSelectionRange(selection[0], selection[1]);
    }
  }

  // ---------- Situation guide ----------

  function toDate(value) {
    // The server sends UTC times; add "Z" when the zone is missing.
    if (typeof value === "string" && !/[zZ]|[+-]\d\d:?\d\d$/.test(value)) value += "Z";
    return new Date(value);
  }

  // The model runs only when the server has it on. The panel can't ask, so it waits for the
  // spinner until it has seen at least one model result (remembered in this browser).
  function modelSeen() {
    try {
      return localStorage.getItem(MODEL_SEEN_KEY) === "1";
    } catch (e) {
      return false;
    }
  }

  function rememberModel() {
    try {
      localStorage.setItem(MODEL_SEEN_KEY, "1");
    } catch (e) {
      /* only a convenience */
    }
  }

  async function loadGuide() {
    if (detailId === null) return;
    var request = ++guideRequest;
    var id = detailId;
    try {
      var data = await Vigora.request("/api/incidents/" + id + "/guide");
      if (request !== guideRequest || id !== detailId) return;
      showGuide(data);
    } catch (e) {
      /* the guide is a help; the rest of the detail works without it */
    }
  }

  function showGuide(data) {
    guideRequest++; // a guide still loading is older than this one
    guide = data;
    if (data.source_label === AUTO_SOURCE) rememberModel();
    renderDetail();
  }

  // Milliseconds since the newest report or answer of the incident.
  function sinceLastChange(d) {
    var times = d.reports.map(function (r) { return toDate(r.created_at).getTime(); });
    (guide.questions || []).forEach(function (q) {
      if (q.asked && q.asked.answered_at) times.push(toDate(q.asked.answered_at).getTime());
    });
    return times.length ? Date.now() - Math.max.apply(null, times) : Infinity;
  }

  // "анализира се…": the model is on, its answer for the newest text has not come yet, and it still has time.
  function guidePending(d) {
    clearTimeout(guideTimer);
    if (!guide || guide.source_label === AUTO_SOURCE || !modelSeen()) return false;
    var left = MODEL_WAIT_MS - sinceLastChange(d);
    if (left <= 0) return false;
    guideTimer = setTimeout(renderDetail, left + 500); // hide the spinner once the time is up
    return true;
  }

  function guideAnswerTime(q) {
    var label = q.asked.answer_label || "";
    return '<span class="guide-answer"><b>' + Vigora.escapeHtml(label.charAt(0).toUpperCase() + label.slice(1)) +
      "</b> · " + Vigora.clock(q.asked.answered_at) + "</span>";
  }

  function guideQuestionHtml(q, canAsk) {
    var state;
    if (q.status === "answered") {
      state = guideAnswerTime(q);
    } else if (q.status === "asked") {
      state = '<span class="pill pill-blue guide-sent">изпратен · ' + Vigora.clock(q.asked.asked_at) + "</span>";
    } else if (q.status === "known") {
      state = '<span class="guide-known">от текста: ' + Vigora.escapeHtml(q.known_answer ? q.known_answer.label : "") + "</span>";
    } else {
      var sending = askingKeys.has(q.key);
      var number = reportNumber(chatTab);
      var target = number && chatData.reports.length > 1 ? "Попитай подател " + number : "Попитай подателя";
      state = '<button type="button" class="btn btn-small btn-quiet" data-action="ask" data-key="' +
        Vigora.escapeHtml(q.key) + '" title="Въпросът отива в чата"' + (canAsk && !sending ? "" : " disabled") + ">" +
        (sending ? "Изпращане…" : target) + "</button>";
    }
    var note = q.status === "answered" && q.asked.answer_text
      ? '<p class="guide-answer-text">„' + Vigora.escapeHtml(q.asked.answer_text) + "“</p>"
      : "";
    return (
      '<li class="guide-question status-' + Vigora.escapeHtml(q.status) + '">' +
      '<span class="guide-question-text">' + Vigora.escapeHtml(q.text) + note + "</span>" +
      '<span class="guide-question-state">' + state + "</span></li>"
    );
  }

  function guideHtml(d, open) {
    var title = '<section class="detail-section guide-section" aria-labelledby="guide-title"><h3 id="guide-title">Насоки</h3>';
    var chatSlot = '<div data-slot="chat"></div>';
    if (!guide || guide.incident_id !== d.id) {
      return title + '<p class="hint">Зареждане…</p>' + chatSlot + "</section>";
    }
    var auto = guide.source_label === AUTO_SOURCE;
    var summary =
      '<p class="guide-summary">' + Vigora.escapeHtml(guide.summary) +
      ' <span class="guide-source' + (auto ? " auto" : "") + '">' + Vigora.escapeHtml(guide.source_label) + "</span>" +
      (guidePending(d)
        ? ' <span class="guide-pending" role="status"><i class="guide-spinner" aria-hidden="true"></i>анализира се…</span>'
        : "") +
      "</p>";
    var flags = guide.flags.length
      ? '<div class="guide-flags">' + guide.flags.map(function (f) {
          return '<span class="pill pill-red">' + Vigora.escapeHtml(f.label) + "</span>";
        }).join("") + "</div>"
      : "";
    var steps =
      '<details class="guide-steps" data-guide="steps"' + (guideStepsOpen ? " open" : "") + ">" +
      "<summary>Какво вижда подателят</summary><ol>" +
      guide.steps.map(function (s) { return "<li>" + Vigora.escapeHtml(s) + "</li>"; }).join("") +
      "</ol></details>";
    var questions = guide.questions.length
      ? '<h4 class="guide-subtitle">Попитайте</h4><ul class="guide-questions">' +
        guide.questions.map(function (q) { return guideQuestionHtml(q, open && !busy); }).join("") + "</ul>"
      : "";
    return title + summary + flags + steps + questions + chatSlot + "</section>";
  }

  async function askQuestion(key) {
    if (detailId === null || askingKeys.has(key)) return;
    var id = detailId;
    askingKeys.add(key);
    renderDetail();
    try {
      var body = { key: key };
      if (chatTab) body.report_id = chatTab; // the person whose chat is shown
      var view = await Vigora.request("/api/incidents/" + id + "/guide/questions", { method: "POST", json: body });
      askingKeys.delete(key);
      if (id === detailId) showGuide(view);
      Vigora.toast("Въпросът е изпратен в чата.");
    } catch (e) {
      askingKeys.delete(key);
      Vigora.toast(e.message, { error: true });
      if (id === detailId) loadGuide();
    }
  }

  // <details> does not bubble "toggle"; listen while capturing to remember the open steps.
  detailBody.addEventListener("toggle", function (event) {
    if (event.target.matches && event.target.matches('[data-guide="steps"]')) guideStepsOpen = event.target.open;
  }, true);

  function renderDetail() {
    if (!detail) return;
    var d = detail;
    var open = OPEN_STATUSES.indexOf(d.status) !== -1;
    var scroll = detailBody.scrollTop;
    var focused = chatNode.contains(document.activeElement) ? document.activeElement : null;
    var selection = focused && "selectionStart" in focused ? [focused.selectionStart, focused.selectionEnd] : null;
    var listScroll = chatList.scrollTop;
    detailBody.innerHTML =
      headerHtml(d) +
      guideHtml(d, open) +
      breakdownHtml(d) +
      witnessesHtml(d) +
      (open ? teamsHtml(d) : "") +
      reportsHtml(d) +
      photosHtml(d) +
      (open ? actionsHtml() : "") +
      historyHtml(d);
    placeChat(focused, selection, listScroll);
    detailBody.scrollTop = scroll;
    loadPhotos(d);
  }

  // Photos need the login, so they are fetched with the token and shown as blob URLs.
  function loadPhotos(d) {
    photoNames(d).forEach(function (name) {
      if (photoUrls.has(name)) return;
      photoUrls.set(name, null); // loading
      var session = Vigora.session;
      fetch("/api/photos/" + encodeURIComponent(name), {
        headers: session ? { Authorization: "Bearer " + session.access_token } : {},
      })
        .then(function (response) {
          if (!response.ok) throw new Error("photo " + response.status);
          return response.blob();
        })
        .then(function (blob) {
          photoUrls.set(name, URL.createObjectURL(blob));
          var button = detailBody.querySelector('.photo[data-name="' + CSS.escape(name) + '"]');
          if (button) button.innerHTML = '<img src="' + photoUrls.get(name) + '" alt="">';
        })
        .catch(function () {
          photoUrls.delete(name); // try again on the next render
          var button = detailBody.querySelector('.photo[data-name="' + CSS.escape(name) + '"]');
          if (button) button.innerHTML = '<span class="photo-error">Няма снимка</span>';
        });
    });
  }

  function forgetPhotos() {
    photoUrls.forEach(function (url) { if (url) URL.revokeObjectURL(url); });
    photoUrls = new Map();
  }

  // ---------- Detail actions ----------

  async function runAction(path, body, doneText) {
    if (busy || detailId === null) return;
    busy = true;
    renderDetail();
    try {
      var incident = await Vigora.request("/api/incidents/" + detailId + path, { method: "POST", json: body || {} });
      Vigora.toast(doneText(incident));
      applyIncident(incident, false);
      loadStats();
    } catch (e) {
      Vigora.toast(e.message, { error: true });
    } finally {
      busy = false;
      loadDetail();
    }
  }

  var photoView = document.getElementById("photo-view");
  var falseDialog = document.getElementById("false-dialog");

  detailBody.addEventListener("click", function (event) {
    var button = event.target.closest("[data-action]");
    if (!button || button.disabled) return;
    var action = button.dataset.action;
    if (action === "close") {
      selectedId = null;
      renderQueue();
      closeDetail();
    } else if (action === "assign") {
      var teamId = Number(button.dataset.team);
      var team = (detail.team_candidates || []).filter(function (t) { return t.id === teamId; })[0];
      runAction("/assign", { team_id: teamId }, function () {
        return "Изпратен екип: " + (team ? team.name : "");
      });
    } else if (action === "replay") {
      VigoraReplay.open(detailId);
    } else if (action === "ask") {
      askQuestion(button.dataset.key);
    } else if (action === "resolve") {
      runAction("/resolve", null, function () { return "Сигналът е приключен."; });
    } else if (action === "false") {
      falseDialog.showModal();
    } else if (action === "photo") {
      var url = photoUrls.get(button.dataset.name);
      if (!url) return;
      var check = photoChecks(detail).get(button.dataset.name);
      var analysis = photoAnalyses(detail).get(button.dataset.name);
      var origin = photoOrigins(detail).get(button.dataset.name);
      document.getElementById("photo-view-img").src = url;
      // The reasons are shown with the opened photo, where there is room to read them.
      var info = document.getElementById("photo-view-info");
      info.innerHTML = check || analysis || origin
        ? photoBadgeHtml(check) + photoModelHtml(analysis) + photoOriginHtml(origin) +
          photoReasonsHtml(check) + photoOriginReasonsHtml(origin) +
          '<p class="photo-view-note">Проверката показва сигнали, не присъда.' +
          (origin ? " Произход: подсказка, не присъда." : "") + "</p>"
        : "";
      info.hidden = !(check || analysis || origin);
      photoView.showModal();
    }
  });

  document.getElementById("false-confirm").addEventListener("click", function () {
    runAction("/false", null, function () { return "Сигналът е отбелязан като фалшив."; });
  });

  // A click anywhere on the full-screen photo closes it.
  photoView.addEventListener("click", function () {
    photoView.close();
  });

  // ---------- Loading and live changes ----------

  async function loadIncidents() {
    var request = ++incidentsRequest;
    try {
      var list = await Vigora.request("/api/incidents");
      if (request !== incidentsRequest) return;
      incidents = new Map(list.map(function (i) { return [i.id, i]; }));
      if (selectedId !== null && !incidents.has(selectedId)) selectedId = null;
      renderQueue();
    } catch (e) {
      if (request === incidentsRequest) Vigora.toast(e.message, { error: true });
    }
  }

  // An incident from a live event: add or update it, or drop it once it is closed.
  function applyIncident(incident, isNew) {
    incidentsRequest++; // a list still loading is older than this event
    if (OPEN_STATUSES.indexOf(incident.status) === -1) {
      incidents.delete(incident.id);
      if (selectedId === incident.id) selectedId = null;
    } else {
      if (isNew && !incidents.has(incident.id)) newIds.add(incident.id);
      incidents.set(incident.id, incident);
      changedIds.add(incident.id);
    }
    renderQueue();
    if (incident.id === detailId) loadDetail();
    if (isNew && incident.level === "critical") {
      Vigora.toast("Нов критичен сигнал: " + incident.type_label, { error: true, ms: 6000 });
    }
  }

  function clearIncidents() {
    incidentsRequest++;
    incidents = new Map();
    selectedId = null;
    changedIds.clear();
    renderQueue();
    closeDetail();
    forgetPhotos();
  }

  // ---------- Teams ----------

  function teamTooltip(team) {
    var free = team.status === "available";
    return (
      "<b>" + Vigora.escapeHtml(team.name) + "</b><br>" +
      '<span class="tip-status ' + (free ? "free" : "busy") + '">' + (free ? "свободен" : "зает") + "</span>"
    );
  }

  function showTeam(team) {
    var marker = teamMarkers[team.id];
    if (!marker) {
      marker = L.marker([team.lat, team.lng], { icon: Vigora.teamIcon(team), keyboard: false });
      marker.bindTooltip("", { direction: "top", offset: [0, -12], className: "team-tip" });
      marker.addTo(teamLayer);
      teamMarkers[team.id] = marker;
    }
    marker.setLatLng([team.lat, team.lng]);
    marker.setIcon(Vigora.teamIcon(team));
    marker.setTooltipContent(teamTooltip(team));
  }

  async function loadTeams() {
    try {
      var teams = await Vigora.request("/api/teams");
      teams.forEach(showTeam);
    } catch (e) {
      Vigora.toast(e.message, { error: true });
    }
  }

  // ---------- Map ----------

  function renderLegend(meta) {
    var items = meta.types.map(function (t) {
      return (
        '<span class="legend-item"><i class="legend-dot" style="--dot:' + Vigora.escapeHtml(t.color) + '"></i>' +
        Vigora.escapeHtml(t.label) + "</span>"
      );
    });
    items.push('<span class="legend-item"><i class="legend-team">М</i>Екип</span>');
    document.getElementById("legend").innerHTML = items.join("");
  }

  function ensureMap() {
    if (map) {
      requestAnimationFrame(function () { map.invalidateSize(); });
      return;
    }
    map = Vigora.makeMap(document.getElementById("map"), { zoom: 13 });
    teamLayer = L.layerGroup().addTo(map);
    incidentLayer = L.layerGroup().addTo(map);
  }

  // ---------- Demo reset ----------

  document.getElementById("reset-demo").addEventListener("click", function () {
    resetDialog.showModal();
  });

  // The form closes the dialog by itself (method="dialog"); the confirm button also resets.
  document.getElementById("reset-confirm").addEventListener("click", async function () {
    try {
      await Vigora.request("/api/demo/reset", { method: "POST" });
      Vigora.toast("Демото е нулирано.");
      clearIncidents();
      loadStats();
      loadTeams();
    } catch (e) {
      Vigora.toast(e.message, { error: true });
    }
  });

  // ---------- Live events ----------

  function onEvent(event, data) {
    if (event === "incident.created" || event === "incident.updated") {
      applyIncident(data, event === "incident.created");
      loadStats();
    } else if (event === "team.updated") {
      showTeam(data);
      loadStats();
      loadDetail(); // the free teams to choose from may have changed
    } else if (event === "guide_updated") {
      if (data && data.incident_id === detailId) showGuide(data);
    } else if (event === "chat_message") {
      if (data && data.incident_id === detailId) addChatMessage(data);
    } else if (event === "guide_danger") {
      var labels = (data.flags || []).map(function (f) { return f.label; }).join(", ");
      Vigora.toast("Опасност по думите на подателя (случай " + data.incident_id + "): " + labels, { error: true, ms: 8000 });
    } else if (event === "demo.reset") {
      clearIncidents();
      loadStats();
      loadTeams();
    }
  }

  // After every (re)connect: pick up what happened while offline.
  function onOpen() {
    loadStats();
    loadTeams();
    loadIncidents();
    loadDetail();
  }

  // ---------- Start and stop ----------

  function startPanel() {
    VigoraProfile.refresh();
    loginScreen.classList.add("hidden");
    panel.classList.remove("hidden");
    setConnection(false);
    connLabel.textContent = "Свързване…";

    ensureMap();
    Vigora.loadMeta()
      .then(function (meta) {
        renderLegend(meta);
        renderQueue(); // the markers use the type colors
      })
      .catch(function () { /* the map works without it */ });
    loadTeams();
    loadStats();
    loadIncidents();
    statsTimer = setInterval(loadStats, STATS_EVERY_MS);
    incidentsTimer = setInterval(loadIncidents, INCIDENTS_EVERY_MS);
    socket = Vigora.connect({ onStatus: setConnection, onEvent: onEvent, onOpen: onOpen });

    // ?replay=<incident id> opens that incident's replay at once (a backup for the demo).
    var replayId = Number(new URLSearchParams(location.search).get("replay"));
    if (replayId > 0) VigoraReplay.open(replayId);
  }

  function stopPanel() {
    clearInterval(statsTimer);
    clearInterval(incidentsTimer);
    statsTimer = incidentsTimer = null;
    statsRequest++;
    if (socket) socket.close();
    socket = null;
    if (teamLayer) teamLayer.clearLayers();
    teamMarkers = {};
    clearIncidents();
    document.querySelectorAll(".stat dd").forEach(function (el) { el.textContent = "—"; });
    document.getElementById("stat-critical-box").classList.remove("alert");
  }

  // A login from earlier in this tab is reused; an account of another role is dropped.
  var session = Vigora.session;
  if (session && session.user && session.user.role === "operator") {
    startPanel();
  } else {
    if (session) Vigora.setSession(null);
    loginScreen.classList.remove("hidden");
    Vigora.reveal(loginScreen);
  }
})();

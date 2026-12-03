/* Replay of how an incident developed, from GET /api/incidents/{id}/replay.

   Everything on screen is drawn from "the state at real time T" (seconds from the first report).
   Playback runs on its own clock: long quiet gaps (over 30 s) are played faster, so the replay
   never feels stuck, while the clock on screen always shows the real time. */
(function () {
  "use strict";

  var QUIET_S = 30; // gaps longer than this are sped up...
  var QUIET_FACTOR = 10; // ...this many times (on top of the chosen speed)
  var TAIL_S = 5; // a little time after the last moment
  // The level names come from the dictionary (rp.level.*), in the current language.
  var LEVELS = [
    { key: "low", from: 0, pill: "pill" },
    { key: "medium", from: 40, pill: "pill pill-blue" },
    { key: "high", from: 65, pill: "pill pill-amber" },
    { key: "critical", from: 90, pill: "pill pill-red" },
  ];

  function t(key, params) {
    return Vigora.t(key, params);
  }

  function levelName(level) {
    return t("rp.level." + level.key);
  }

  var dialog = document.getElementById("replay");
  var playButton = document.getElementById("replay-play");
  var slider = document.getElementById("replay-slider");
  var clockEl = document.getElementById("replay-clock");
  var momentsEl = document.getElementById("replay-moments");
  var lineEl = document.getElementById("replay-line");
  var levelEl = document.getElementById("replay-level");

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  var data = null; // the replay from the server
  var knots = []; // [{real, play}] for turning real time into playback time and back
  var playEnd = 0;
  var pos = 0; // playback position, in playback seconds
  var playing = false;
  var speed = 30;
  var lastFrame = 0;
  var frameId = null;
  var shownIndex = -2; // the last moment drawn, so the heavy parts redraw only when it changes
  var request = 0;

  var map = null;
  var layers = null;
  var incidentMarker = null;
  var circle = null;
  var teamMarker = null;
  var reportMarkers = []; // [moment index, marker]
  var answerMarkers = [];

  // ---------- Time ----------

  function buildTimeline(moments) {
    var times = moments.map(function (m) { return m.t; });
    var end = (times.length ? Math.max.apply(null, times) : 0) + TAIL_S;
    times.push(0, end);
    times = Array.from(new Set(times)).sort(function (a, b) { return a - b; });
    knots = [];
    var play = 0;
    times.forEach(function (t, i) {
      if (i > 0) {
        var gap = t - times[i - 1];
        play += gap <= QUIET_S ? gap : QUIET_S + (gap - QUIET_S) / QUIET_FACTOR;
      }
      knots.push({ real: t, play: play });
    });
    playEnd = play;
  }

  function convert(value, from, to) {
    for (var i = 1; i < knots.length; i++) {
      if (value <= knots[i][from]) {
        var a = knots[i - 1];
        var b = knots[i];
        var span = b[from] - a[from];
        return span ? a[to] + ((value - a[from]) / span) * (b[to] - a[to]) : b[to];
      }
    }
    return knots.length ? knots[knots.length - 1][to] : 0;
  }

  function realAt(play) { return convert(play, "play", "real"); }
  function playAt(real) { return convert(real, "real", "play"); }

  function clockText(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
  }

  // ---------- The state at a time ----------

  function indexAt(real) {
    var index = -1;
    data.moments.forEach(function (m, i) { if (m.t <= real) index = i; });
    return index;
  }

  function levelOf(key) {
    return LEVELS.filter(function (l) { return l.key === key; })[0] || LEVELS[0];
  }

  function statusLabel(key) {
    var meta = Vigora.meta && Vigora.meta.statusByKey && Vigora.meta.statusByKey[key];
    return Vigora.label("status", key, meta ? meta.label : key);
  }

  function statusAt(index) {
    var status = "new";
    for (var i = 0; i <= index; i++) {
      var m = data.moments[i];
      if (m.kind === "assigned") status = "assigned";
      else if ((m.kind === "team_status" || m.kind === "closed") && m.status) status = m.status;
    }
    return status;
  }

  function firstTime(test) {
    var m = data.moments.filter(test)[0];
    return m ? m.t : null;
  }

  // ---------- Drawing ----------

  function cssColor(name, fallback) {
    var value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value || fallback;
  }

  function ensureMap() {
    if (!map) {
      map = Vigora.makeMap(document.getElementById("replay-map"), { zoom: 15 });
      layers = L.layerGroup().addTo(map);
    }
  }

  function buildLayers() {
    layers.clearLayers();
    reportMarkers = [];
    answerMarkers = [];
    var inc = data.incident;
    var green = cssColor("--green", "#d4621a");
    var grey = cssColor("--ink-faint", "#8e8984");

    incidentMarker = L.marker([inc.lat, inc.lng], { icon: Vigora.incidentIcon(inc.type), keyboard: false });
    circle = L.circle([inc.lat, inc.lng], {
      radius: inc.witness_radius_m,
      className: "replay-radius",
      color: cssColor("--orange", "#d4621a"),
      weight: 2,
      fillOpacity: 0.06,
      interactive: false,
    });

    data.moments.forEach(function (m, i) {
      if (m.kind === "report_merged" && m.lat !== undefined) {
        var marker = L.circleMarker([m.lat, m.lng], {
          radius: 6, color: cssColor("--ink", "#f5f3f1"), weight: 2, fillColor: cssColor("--orange", "#d4621a"),
          fillOpacity: 0.9,
        }).bindTooltip(m.reporter ? t("rp.anotherReportBy", { name: m.reporter }) : t("rp.anotherReport"));
        reportMarkers.push([i, marker]);
      } else if (m.kind === "witness_answer" && m.lat !== undefined) {
        var unsure = m.answer !== "yes" && m.answer !== "no";
        var color = m.answer === "yes" ? green : grey;
        var dot = L.circleMarker([m.lat, m.lng], {
          radius: 6, color: color, weight: 2, fillColor: color, fillOpacity: unsure ? 0 : 0.9,
        }).bindTooltip(t("rp.witness", {
          answer: VigoraI18n.has("rp.answer." + m.answer) ? t("rp.answer." + m.answer) : m.answer,
          distance: Vigora.formatDistance(m.distance_m),
        }));
        answerMarkers.push([i, dot]);
      }
    });

    var team = data.teams[0];
    teamMarker = team
      ? L.marker([team.start.lat, team.start.lng], {
          icon: Vigora.teamIcon({ kind: team.kind, name: team.name, status: "busy" }), keyboard: false,
        }).bindTooltip(t("rp.teamStart", { team: team.name }))
      : null;

    var points = [[inc.lat, inc.lng]];
    data.moments.forEach(function (m) { if (m.lat !== undefined) points.push([m.lat, m.lng]); });
    if (team) points.push([team.start.lat, team.start.lng]);
    map.fitBounds(L.latLng(inc.lat, inc.lng).toBounds(inc.witness_radius_m * 2.4).extend(L.latLngBounds(points)),
      { padding: [24, 24], animate: false });
  }

  function show(layer, visible) {
    if (!layer) return;
    if (visible && !layers.hasLayer(layer)) layers.addLayer(layer);
    if (!visible && layers.hasLayer(layer)) layers.removeLayer(layer);
  }

  // Where the team is at real time T: at its start once sent, moving between "on the way" and "on scene".
  function teamPosition(real) {
    var team = data.teams[0];
    var sent = firstTime(function (m) { return m.kind === "assigned"; });
    if (!team || sent === null || real < sent) return null;
    var arrived = firstTime(function (m) { return m.status === "on_scene"; });
    var leftAt = firstTime(function (m) { return m.status === "accepted"; });
    if (leftAt === null) leftAt = sent;
    var from = [team.start.lat, team.start.lng];
    var to = [data.incident.lat, data.incident.lng];
    if (arrived === null || real <= leftAt) return from;
    if (real >= arrived) return to;
    if (reduceMotion) return from; // no gliding: it jumps when it arrives
    var k = (real - leftAt) / Math.max(arrived - leftAt, 1);
    return [from[0] + (to[0] - from[0]) * k, from[1] + (to[1] - from[1]) * k];
  }

  function drawLine(index) {
    var W = 300;
    var H = 120;
    var top = 110; // the highest score drawn
    var y = function (score) { return H - (Math.min(score, top) / top) * (H - 6) - 3; };
    var x = function (real) { return 34 + (playAt(real) / Math.max(playEnd, 1)) * (W - 38); };
    var parts = [];
    LEVELS.forEach(function (level, i) {
      var upper = i + 1 < LEVELS.length ? LEVELS[i + 1].from : top;
      parts.push(
        '<rect class="band band-' + level.key + '" x="34" y="' + y(upper) + '" width="' + (W - 38) +
        '" height="' + (y(level.from) - y(upper)) + '"></rect>' +
        '<text class="band-label" x="31" y="' + ((y(level.from) + y(upper)) / 2 + 3) + '">' +
        Vigora.escapeHtml(levelName(level)) + "</text>"
      );
    });
    var path = "";
    for (var i = 0; i <= index; i++) {
      var m = data.moments[i];
      var px = x(m.t);
      var py = y(m.score);
      if (i === 0) path = "M" + px + " " + py;
      else path += " H" + px + " V" + py; // the urgency changes in steps, at the moments
    }
    if (path) parts.push('<path class="urgency-path" d="' + path + '"></path>');
    parts.push('<line id="replay-cursor" class="urgency-cursor" x1="34" x2="34" y1="0" y2="' + H + '"></line>');
    lineEl.innerHTML = parts.join("");
    lineEl._x = x;
  }

  function drawMoments() {
    momentsEl.innerHTML = data.moments.map(function (m, i) {
      var level = levelOf(m.level);
      return (
        '<li><button type="button" class="replay-moment" data-index="' + i + '">' +
        '<span class="replay-moment-time">' + clockText(m.t) + "</span>" +
        '<span class="replay-moment-text">' + Vigora.escapeHtml(VigoraHistory.text(m.event, m.text)) + "</span>" +
        '<span class="replay-moment-level level-' + level.key + '" title="' + Vigora.escapeHtml(levelName(level)) + '"></span>' +
        "</button></li>"
      );
    }).join("");
  }

  // The parts that change only when a new moment is reached.
  function drawIndex(index) {
    shownIndex = index;
    var moments = data.moments;
    momentsEl.querySelectorAll(".replay-moment").forEach(function (button, i) {
      var current = i === index;
      button.classList.toggle("current", current);
      button.classList.toggle("past", i < index);
      if (current) {
        button.setAttribute("aria-current", "step");
        button.scrollIntoView({ block: "nearest", behavior: reduceMotion ? "auto" : "smooth" });
      } else {
        button.removeAttribute("aria-current");
      }
    });

    var reports = 0;
    var yes = 0;
    var no = 0;
    for (var i = 0; i <= index; i++) {
      var m = moments[i];
      if (m.kind === "report" || m.kind === "report_merged") reports++;
      if (m.kind === "witness_answer" && m.answer === "yes") yes++;
      if (m.kind === "witness_answer" && m.answer === "no") no++;
    }
    document.getElementById("replay-reports").textContent = String(reports);
    document.getElementById("replay-yes").textContent = String(yes);
    document.getElementById("replay-no").textContent = String(no);
    document.getElementById("replay-status").textContent = index >= 0 ? statusLabel(statusAt(index)) : "—";

    var level = levelOf(index >= 0 ? moments[index].level : "low");
    levelEl.className = level.pill;
    levelEl.textContent = index >= 0 ? levelName(level) : "—";

    show(incidentMarker, index >= 0);
    reportMarkers.forEach(function (pair) { show(pair[1], pair[0] <= index); });
    answerMarkers.forEach(function (pair) { show(pair[1], pair[0] <= index); });
    drawLine(index);
  }

  // Every frame: the clock, the slider, the cursor on the line, the circle and the team.
  function draw() {
    var real = realAt(pos);
    var index = indexAt(real);
    if (index !== shownIndex) drawIndex(index);

    clockEl.textContent = clockText(real);
    slider.value = String(Math.round((pos / Math.max(playEnd, 0.001)) * 1000));
    slider.setAttribute("aria-valuetext", t("rp.sliderValue", { time: clockText(real) }));
    var cursor = document.getElementById("replay-cursor");
    if (cursor && lineEl._x) {
      var cx = lineEl._x(real);
      cursor.setAttribute("x1", cx);
      cursor.setAttribute("x2", cx);
    }

    var asked = firstTime(function (m) { return m.kind === "witness_asked"; });
    var answers = data.moments.filter(function (m) { return m.kind === "witness_answer"; });
    var lastAnswer = answers.length ? answers[answers.length - 1].t : null;
    var closed = firstTime(function (m) { return m.kind === "closed"; });
    var circleOn = asked !== null && real >= asked;
    show(circle, circleOn);
    var waiting = circleOn && (lastAnswer !== null ? real < lastAnswer : closed === null || real < closed);
    var el = circle && circle.getElement && circle.getElement();
    if (el) el.classList.toggle("pulsing", waiting && !reduceMotion);

    var where = teamPosition(real);
    if (teamMarker) {
      show(teamMarker, where !== null);
      if (where) teamMarker.setLatLng(where);
    }
  }

  // ---------- Playing ----------

  function setPlaying(value) {
    playing = value && data !== null;
    playButton.classList.toggle("playing", playing);
    playButton.setAttribute("aria-label", t(playing ? "rp.pause" : "rp.play"));
    cancelAnimationFrame(frameId);
    if (playing) {
      if (pos >= playEnd) pos = 0; // at the end: play from the start
      lastFrame = performance.now();
      frameId = requestAnimationFrame(tick);
    }
  }

  function tick(now) {
    if (!playing) return;
    pos = Math.min(pos + ((now - lastFrame) / 1000) * speed, playEnd);
    lastFrame = now;
    draw();
    if (pos >= playEnd) setPlaying(false);
    else frameId = requestAnimationFrame(tick);
  }

  function jumpToReal(real) {
    pos = playAt(real);
    draw();
  }

  function step(direction) {
    if (!data || !data.moments.length) return;
    var index = indexAt(realAt(pos));
    var moment = realAt(pos);
    var target;
    if (direction > 0) {
      target = Math.min(index + 1, data.moments.length - 1);
    } else {
      // Back: to the start of the current moment, or to the one before if already there.
      target = index > 0 && Math.abs(data.moments[index].t - moment) < 0.5 ? index - 1 : Math.max(index, 0);
    }
    setPlaying(false);
    jumpToReal(data.moments[target].t);
  }

  playButton.addEventListener("click", function () { setPlaying(!playing); });
  document.getElementById("replay-restart").addEventListener("click", function () {
    pos = 0;
    draw();
    setPlaying(true);
  });
  document.getElementById("replay-close").addEventListener("click", function () { dialog.close(); });

  slider.addEventListener("input", function () {
    pos = (Number(slider.value) / 1000) * playEnd;
    draw();
  });

  dialog.querySelectorAll("[data-speed]").forEach(function (button) {
    button.addEventListener("click", function () {
      speed = Number(button.dataset.speed);
      dialog.querySelectorAll("[data-speed]").forEach(function (b) {
        b.setAttribute("aria-pressed", String(b === button));
      });
    });
  });

  momentsEl.addEventListener("click", function (event) {
    var button = event.target.closest(".replay-moment");
    if (!button) return;
    setPlaying(false);
    jumpToReal(data.moments[Number(button.dataset.index)].t);
  });

  // Space plays or pauses, the arrows go to the previous or next moment (also on the slider).
  dialog.addEventListener("keydown", function (event) {
    if (event.key === " " || event.key === "Spacebar") {
      event.preventDefault(); // no page scroll, and no second "click" on a focused button
      setPlaying(!playing);
    } else if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      step(event.key === "ArrowRight" ? 1 : -1);
    }
  });
  dialog.addEventListener("keyup", function (event) {
    if (event.key === " " || event.key === "Spacebar") event.preventDefault();
  });

  dialog.addEventListener("close", function () {
    setPlaying(false);
    request++; // a replay still loading must not open again
  });

  // ---------- Language ----------

  function drawSubtitle() {
    var inc = data.incident;
    document.getElementById("replay-subtitle").textContent = t("rp.subtitle", {
      type: Vigora.label("type", inc.type, inc.type_label),
      id: String(inc.id),
      status: statusLabel(inc.status),
      count: data.moments.length,
    });
  }

  // A new language: the texts are drawn again, at the same moment, playing or not. The moments'
  // own words come from the server in the language it knew when the replay was opened; their
  // fixed lines are drawn from their keys here.
  document.addEventListener("languagechange", function () {
    playButton.setAttribute("aria-label", t(playing ? "rp.pause" : "rp.play"));
    if (!data) return;
    drawSubtitle();
    drawMoments();
    buildLayers();
    shownIndex = -2;
    draw();
  });

  // ---------- Opening ----------

  async function open(incidentId) {
    var mine = ++request;
    data = null;
    setPlaying(false);
    document.getElementById("replay-subtitle").textContent = t("common.loading");
    momentsEl.innerHTML = "";
    lineEl.innerHTML = "";
    if (!dialog.open) dialog.showModal();
    ensureMap();
    try {
      try {
        await Vigora.loadMeta(); // type colors and status labels; the replay also works without them
      } catch (e) {
        /* ignore */
      }
      var replay = await Vigora.request("/api/incidents/" + incidentId + "/replay");
      if (mine !== request) return;
      data = replay;
      drawSubtitle();
      buildTimeline(replay.moments);
      drawMoments();
      shownIndex = -2;
      pos = 0;
      requestAnimationFrame(function () {
        map.invalidateSize(); // the map was hidden: let it measure itself before fitting the view
        buildLayers();
        draw();
        setPlaying(true);
      });
    } catch (e) {
      if (mine !== request) return;
      document.getElementById("replay-subtitle").textContent = e.message;
    }
  }

  window.VigoraReplay = { open: open };
})();

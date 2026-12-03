/* Vigora — the guide chat, shared by the citizen app and the operator panel.
 *
 * Only drawing and small helpers: each app loads, sends and keeps its own messages. A message is
 * what the API sends (GET /api/reports/{id}/chat, GET /api/incidents/{id}/chat, "chat_message"):
 *   {id, report_id, role: assistant|citizen|operator, kind: text|steps|question|answer|notice,
 *    text, question_key, options: [{key, label}], steps: [...], created_at, understood_label?}
 */
(function () {
  "use strict";

  var esc = function (value) { return Vigora.escapeHtml(value); };

  var t = function (key, params) { return Vigora.t(key, params); };

  // Who wrote a message, in the current language.
  var NAMES = { assistant: "chat.assistant", operator: "chat.operator", citizen: "chat.citizen" };

  function capitalize(text) {
    text = String(text || "");
    return text ? text.charAt(0).toUpperCase() + text.slice(1) : "";
  }

  // Add new messages to a list kept in id order; a message already there is not added twice.
  // Returns the messages that were new.
  function merge(list, incoming) {
    var known = {};
    list.forEach(function (m) { known[m.id] = true; });
    var added = (incoming || []).filter(function (m) {
      if (!m || known[m.id]) return false;
      known[m.id] = true;
      return true;
    });
    added.forEach(function (m) { list.push(m); });
    list.sort(function (a, b) { return a.id - b.id; });
    return added;
  }

  // The question messages that still wait for an answer, by id. Like the server: per report, the
  // newest question of a key waits until an answer with that key comes after it.
  function waitingIds(list) {
    var byReport = {};
    list.forEach(function (m) {
      var open = byReport[m.report_id] || (byReport[m.report_id] = {});
      if (m.kind === "question" && m.question_key) open[m.question_key] = m.id;
      else if (m.kind === "answer" && m.question_key) delete open[m.question_key];
    });
    var ids = {};
    Object.keys(byReport).forEach(function (rid) {
      Object.keys(byReport[rid]).forEach(function (key) { ids[byReport[rid][key]] = true; });
    });
    return ids;
  }

  var MARK = '<span class="chat-mark" aria-hidden="true">V</span>';

  /* One message as HTML.
   * options.viewer: "citizen" or "operator" — whose screen it is; their own messages go right.
   * options.waiting: the question still waits; options.canAnswer: show the quick replies. */
  function messageHtml(m, options) {
    options = options || {};
    var viewer = options.viewer || "citizen";
    var mine = m.role === viewer;
    var who = mine ? t(viewer === "operator" ? "chat.youOperator" : "chat.you") : NAMES[m.role] ? t(NAMES[m.role]) : "";
    var classes = "chat-msg role-" + m.role + " kind-" + m.kind + (mine ? " mine" : "") +
      (options.isNew ? " is-new" : "") + (m.local ? " is-sending" : "");
    // Who wrote it: shown for the operator's messages on the citizen's screen and for everyone
    // else's on the operator's; otherwise only read out by screen readers.
    var visible = !mine && (viewer === "operator" || m.role === "operator");
    var label = visible
      ? '<span class="chat-who">' + esc(who) + "</span>"
      : '<span class="sr-only">' + esc(who) + ": </span>";
    var model = m.understood_label
      ? ' <span class="chat-model" title="' + esc(t("chat.understood")) + '">' + esc(m.understood_label) + "</span>"
      : "";
    var time = m.created_at ? '<time class="chat-time">' + Vigora.clock(m.created_at) + "</time>" : "";
    var body;

    if (m.kind === "notice") {
      body =
        '<div class="chat-notice" role="' + (viewer === "citizen" ? "alert" : "note") + '">' +
        '<p class="chat-notice-text">' + esc(m.text) + "</p>" +
        (viewer === "citizen"
          ? '<a class="btn btn-danger chat-call" href="tel:112">' + esc(t("chat.call112")) + "</a>"
          : '<p class="chat-notice-note">' + esc(t("chat.noticeShown")) + "</p>") +
        "</div>";
      return '<div class="' + classes + '" data-id="' + m.id + '">' + label + body +
        '<span class="chat-meta">' + time + model + "</span></div>";
    }

    if (m.kind === "steps") {
      var steps = (m.steps || []).map(function (s) { return "<li>" + esc(s) + "</li>"; }).join("");
      body = viewer === "operator"
        ? '<details class="chat-steps"><summary>' + esc(m.text) + " (" + (m.steps || []).length + ")</summary><ol>" + steps + "</ol></details>"
        : '<div class="chat-steps"><p class="chat-steps-title">' + esc(m.text) + "</p><ol>" + steps + "</ol></div>";
    } else if (m.kind === "question") {
      var qid = "chat-q-" + m.id;
      var replies = "";
      if (options.waiting && options.canAnswer) {
        replies = '<div class="chat-replies" role="group" aria-labelledby="' + qid + '">' +
          (m.options || []).map(function (o) {
            return '<button type="button" class="btn chat-reply" data-reply-key="' + esc(m.question_key) +
              '" data-reply-option="' + esc(o.key) + '" aria-describedby="' + qid + '">' + esc(capitalize(o.label)) + "</button>";
          }).join("") + "</div>";
      } else if (options.waiting && viewer === "operator") {
        replies = '<p class="chat-options"><span class="pill pill-blue">' + esc(t("chat.waiting")) + "</span> " +
          esc((m.options || []).map(function (o) { return o.label; }).join(" · ")) + "</p>";
      }
      body = '<div class="chat-bubble"><p id="' + qid + '">' + esc(m.text) + "</p></div>" + replies;
    } else if (m.kind === "advice") {
      // Short first-aid advice from the assistant: always with the reminder that 112 leads.
      body = '<div class="chat-bubble chat-advice"><p>' + esc(m.text) + "</p>" +
        '<p class="chat-advice-note">' + esc(t("chat.adviceNote")) + "</p></div>";
    } else {
      var text = m.kind === "answer" && m.role === "citizen" ? capitalize(m.text) : m.text;
      body = '<div class="chat-bubble"><p>' + esc(text) + "</p></div>";
    }

    var mark = m.role === "assistant" ? MARK : "";
    return '<div class="' + classes + '" data-id="' + m.id + '">' + label +
      '<div class="chat-row">' + mark + '<div class="chat-content">' + body + "</div></div>" +
      '<span class="chat-meta">' + (m.local ? esc(t("chat.sending")) : time) + model + "</span></div>";
  }

  // Scroll a list to its newest message; smooth unless the person asked for less motion.
  function scrollToEnd(list) {
    var reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (list.scrollTo) list.scrollTo({ top: list.scrollHeight, behavior: reduce ? "auto" : "smooth" });
    else list.scrollTop = list.scrollHeight;
  }

  window.VigoraChat = {
    merge: merge,
    waitingIds: waitingIds,
    messageHtml: messageHtml,
    scrollToEnd: scrollToEnd,
    capitalize: capitalize,
  };
})();

/* Vigora — Bulgarian and English for the web frontend. Bulgarian is the default.
 *
 * Load it before vigora.js. It gives:
 *   VigoraI18n.t(key, params)   the text for the current language; {name} placeholders are filled
 *                               from params; an entry { one, other } picks the plural form for
 *                               params.count with Intl.PluralRules. A missing English text falls
 *                               back to Bulgarian, a missing key to the key itself.
 *   VigoraI18n.lang()           "bg" or "en"
 *   VigoraI18n.setLanguage(l)   switch, remember in localStorage and fire "languagechange"
 *   VigoraI18n.apply(root)      fill data-i18n, data-i18n-html and data-i18n-attr in root
 *   VigoraI18n.add(dicts)       add an app's own texts ({ bg: {...}, en: {...} }, e.g. citizen/texts.js)
 *   VigoraI18n.label(group, key, fallback)
 *                               a backend value by its key (type "fire", status "on_scene",
 *                               level "critical", team kind "police"); never by its Bulgarian text
 *
 * The language: localStorage "vigora.lang", then the profile setting once logged in
 * (VigoraI18n.fromProfile), then the browser: English only if it starts with "en".
 *
 * In the HTML:
 *   data-i18n="key"                         the text content
 *   data-i18n-html="key"                    the content as HTML (only for our own texts)
 *   data-i18n-attr="aria-label:key,placeholder:key"
 *   <div data-lang-switch></div>            the "BG | EN" switch is drawn here
 *
 * Every change fires a "languagechange" event on document (detail: { lang, byUser }). Texts the
 * server writes (the guide, the chat) come in the language saved in the profile: profile.js fires
 * "languagesaved" once the new choice is saved, and the apps load those texts again then.
 */
(function () {
  "use strict";

  var STORAGE_KEY = "vigora.lang";
  var LANGS = ["bg", "en"];

  var DICT = {
    bg: {
      // ---------- Common ----------
      "app.name": "Vigora",
      "common.home": "Vigora — начална страница",
      "common.close": "Затвори",
      "common.loading": "Зареждане…",
      "lang.switch": "Език / Language",
      "lang.bg": "Български",
      "lang.en": "English",
      "theme.toLight": "Светла тема",
      "theme.toDark": "Тъмна тема",
      "call.bar": "При опасност за живота се обадете",
      "call.112": "Обадете се на 112",

      // ---------- Connection ----------
      "conn.online": "На линия",
      "conn.offline": "Няма връзка",
      "conn.connecting": "Свързване…",

      // ---------- Errors (vigora.js) ----------
      "err.offline": "Няма връзка със сървъра. Проверете интернет връзката и опитайте отново.",
      "err.invalid": "Невалидни данни: {details}",
      "err.server": "Грешка от сървъра ({status}).",
      "err.tooMany": "Твърде много опити. Опитайте след малко.",
      "err.forbidden": "Нямате достъп до това действие",

      // ---------- Time, units, numbers ----------
      "time.justNow": "току-що",
      "time.minAgo": "преди {count} мин",
      "time.hoursAgo": "преди {count} ч",
      "time.daysAgo": { one: "преди {count} ден", other: "преди {count} дни" },
      "unit.people": { one: "{count} човек", other: "{count} души" },
      "unit.m": "{value} м",
      "unit.km": "{value} км",

      // ---------- Login ----------
      "login.username": "Потребителско име",
      "login.password": "Парола",
      "login.fullName": "Име и фамилия",
      "login.submit": "Вход",
      "login.missing": "Въведете потребителско име и парола.",
      "login.wrong": "Грешно потребителско име или парола",
      "login.otherApp": "Този акаунт е за друго приложение.",
      "login.citizen.app": "Граждани",
      "login.citizen.title": "Вход за граждани",
      "login.register.title": "Регистрация",
      "login.register.submit": "Регистрация",
      "login.toRegister": "Нямате акаунт? Регистрация",
      "login.toLogin": "Имате акаунт? Вход",
      "login.register.needName": "Въведете име и фамилия.",
      "login.register.shortUser": "Потребителското име трябва да е поне 3 знака.",
      "login.register.shortPass": "Паролата трябва да е поне 6 знака.",
      "login.register.taken": "Потребителското име е заето",
      "login.demoCitizens": "Демо акаунти. Отворете различни раздели за различни хора.",
      "login.operator.app": "Оператор 112",
      "login.operator.title": "Вход за оператори",
      "login.demoAccount": "Демо акаунт",
      "login.team.app": "Приложение за екипи",
      "login.team.title": "Вход за екипи",
      "login.demoTeams": "Демо екипи",
      "demo.operator": "Оператор 112",
      "demo.med1": "Линейка 1",
      "demo.med2": "Линейка 2",
      "demo.fire1": "Пожарна 1",
      "demo.fire2": "Пожарна 2",
      "demo.police1": "Патрул 1",
      "demo.police2": "Патрул 2",

      // ---------- Top bars ----------
      "top.operator": "Оператор 112",
      "top.stats": "Статистика за последните 24 часа",
      "top.stat.open": "Активни",
      "top.stat.critical": "Критични",
      "top.stat.confirmed": "Потвърдени",
      "top.stat.confirmTime": "До потвърждение",
      "top.stat.teams": "Свободни екипи",
      "top.stat.online": "Граждани онлайн",
      "top.resetDemo": "Нулирай демото",

      // ---------- Backend values by key ----------
      "type.medical": "Медицински случай",
      "type.fire": "Пожар",
      "type.violence": "Грабеж / насилие",
      "type.accident": "Катастрофа",
      "type.suspicious": "Подозрителна активност",
      "type.other": "Друго",
      "status.new": "Приет от 112",
      "status.assigned": "Екипът е уведомен",
      "status.accepted": "Екип на път",
      "status.on_scene": "Екипът е на място",
      "status.resolved": "Приключен",
      "status.false_report": "Отхвърлен",
      "level.critical": "критичен",
      "level.high": "висок",
      "level.medium": "среден",
      "level.low": "нисък",
      "teamKind.medical": "Медицински екип",
      "teamKind.fire": "Пожарен екип",
      "teamKind.police": "Полиция",
      "teamLetter.medical": "М",
      "teamLetter.fire": "П",
      "teamLetter.police": "Р",

      // ---------- Notifications (vigora.js) ----------
      "push.blocked": "Известията са спрени в браузъра. Въпросите ще идват само докато приложението е отворено.",
      "push.unsupported": "Този браузър не поддържа известия.",
      "push.checkFailed": "Не успяхме да проверим известията.",
      "push.serverOff": "Известията не са включени на този сървър.",
      "push.denied": "Спрени са в настройките на браузъра.",
      "push.on": "Включени: въпросите идват и при затворено приложение.",
      "push.off": "Изключени: въпросите идват само докато приложението е отворено.",
      "push.staff": "Известия получават гражданите за въпросите като свидетел.",

      // ---------- Profile ----------
      "profile.title": "Профил",
      "profile.close": "Затвори профила",
      "profile.account": "Акаунт",
      "profile.name": "Име",
      "profile.username": "Потребителско име",
      "profile.role": "Роля",
      "profile.since": "Член от",
      "profile.activity": "Активност",
      "profile.sent": "изпратени сигнала",
      "profile.confirmed": "потвърдени от други",
      "profile.answers": "отговора като свидетел",
      "profile.noReports": "Още нямате сигнали.",
      "profile.lastReport": "Последен сигнал",
      "profile.settings": "Настройки",
      "profile.theme": "Тема",
      "profile.theme.dark": "Тъмна",
      "profile.theme.light": "Светла",
      "profile.theme.system": "Като устройството",
      "profile.notify": "Известия",
      "profile.checking": "Проверяваме…",
      "profile.witness": "Искам да получавам въпроси като свидетел",
      "profile.witness.hint": "Да ви питаме дали виждате нещо, когато наблизо има нов сигнал.",
      "profile.large": "По-голям текст",
      "profile.large.hint": "Целият текст става с около 12% по-едър.",
      "profile.motion": "По-малко движение",
      "profile.motion.hint": "Без анимации. Включено, ако устройството го иска.",
      "profile.language": "Език",
      "profile.saved": "Запазено.",
      "profile.security": "Сигурност",
      "profile.pw.current": "Текуща парола",
      "profile.pw.new": "Нова парола",
      "profile.pw.newHint": "Поне 8 знака, различна от текущата.",
      "profile.pw.repeat": "Повторете новата парола",
      "profile.pw.submit": "Смени паролата",
      "profile.pw.busy": "Смяна…",
      "profile.pw.done": "Паролата е сменена.",
      "profile.pw.needCurrent": "Въведете текущата си парола.",
      "profile.pw.short": "Новата парола трябва да е поне {min} знака.",
      "profile.pw.same": "Новата парола трябва да е различна от текущата.",
      "profile.pw.mismatch": "Паролите не съвпадат.",
      "profile.pw.wrongCurrent": "Текущата парола е грешна.",
      "profile.logout": "Изход от профила",
      "profile.privacy": "Поверителност",
      "profile.privacy.text":
        "Местоположението ви се използва само докато приложението е отворено и не се запазва. Снимките остават на нашия сървър.",
      "role.citizen": "Гражданин",
      "role.operator": "Оператор 112",
      "role.team": "Екип",
      "role.teamNamed": "Екип: {name}",

      // ---------- Guide chat controls (chat.js) ----------
      "chat.assistant": "Vigora помощник",
      "chat.operator": "Оператор 112",
      "chat.citizen": "Подател",
      "chat.you": "Вие",
      "chat.youOperator": "Вие (112)",
      "chat.understood": "Разбрано от автоматичния анализ",
      "chat.call112": "Обадете се на 112",
      "chat.noticeShown": "Показано на подателя: бутон за обаждане на 112.",
      "chat.waiting": "чака отговор",
      "chat.adviceNote": "Общи насоки. Следвайте указанията на 112.",
      "chat.sending": "изпраща се…",

      // ---------- Start page ----------
      "home.title": "Vigora — сигнал до 112 за секунди",
      "home.description": "Прототип на система за сигнали към 112: граждани, оператор и екипи в реално време.",
      "home.skip": "Към съдържанието",
      "home.nav": "Основна навигация",
      "home.logoLabel": "Vigora, към началото",
      "home.prototype": "Прототип · 112",
      "home.nav.idea": "Идеята",
      "home.nav.citizens": "Граждани",
      "home.nav.operator": "Оператор 112",
      "home.nav.teams": "Екипи",
      "home.nav.api": "API",
      "home.report": "Подай сигнал",
      "home.menu": "Меню",
      "home.roles": "Сигнал, Свидетели, Спешност, Екип",
      "home.role1": "Сигнал",
      "home.role2": "Свидетели",
      "home.role3": "Спешност",
      "home.role4": "Екип",
      "home.desc":
        "<b>Сигнал до 112 за секунди, не за минути.</b> Хората наблизо потвърждават, операторът вижда спешността, а най-близкият подходящ екип тръгва.",
      "home.citizenApp": "Приложение за граждани",
      "home.operatorApp": "Пулт на оператора",
      "home.screen":
        "Пулт на оператора: карта с пожар, ниво критичен, Пожарна 1 пристига след 3 минути",
      "home.sc.title": "Оператор 112",
      "home.sc.map": "Карта на инцидентите",
      "home.sc.live": "На живо",
      "home.sc.open": "ОТВОРЕНИ · 3",
      "home.sc.fire": "Пожар",
      "home.sc.critical": "Критичен",
      "home.sc.fireMeta": "4 сигнала · 2 свидетели · преди 2 мин",
      "home.sc.fireTeam": "Пожарна 1 · 3 мин",
      "home.sc.medical": "Медицински случай",
      "home.sc.high": "Висок",
      "home.sc.medicalMeta": "1 сигнал · питаме 3 души",
      "home.sc.suspicious": "Подозрително",
      "home.sc.low": "Нисък",
      "home.sc.suspiciousMeta": "2 сигнала · преди 9 мин",
      "home.flt.new": "Нов сигнал · преди 10 сек",
      "home.flt.fire": "Пожар, 3 потвърждения",
      "home.flt.accepts": "Пожарна 1 приема",
      "home.flt.arrives": "Пристига след 3 мин",
      "home.scroll": "Превъртете надолу",
      "home.mq.stop": "Спри движението",
      "home.mq.play": "Пусни движението",
      "home.mq.label": "Какво прави Vigora",
      "home.mq.1": "Сигнал за секунди",
      "home.mq.2": "Свидетели наблизо",
      "home.mq.3": "Спешност с обяснение",
      "home.mq.4": "Най-близкият екип",
      "home.mq.5": "Снимките остават при нас",
      "home.idea": "Идеята",
      "home.idea.title": "Когато десет души|видят едно и също",
      "home.idea.lead":
        "При инцидент много хора звънят на 112 и описват едно и също по различен начин. Vigora събира сигналите от телефона с място и снимка, обединява дублиращите се, пита хората наблизо дали виждат същото и подрежда всичко по спешност, за да тръгне правилният екип по-бързо.",
      "home.p1.title": "Десет сигнала, един инцидент",
      "home.p1.text":
        "Сигналите за едно и също място и вид се обединяват автоматично, така операторът не губи време в повторения.",
      "home.p2.title": "Свидетели в реално време",
      "home.p2.text":
        "Хората наблизо получават въпрос „Виждате ли това?“ и отговарят с едно докосване. Местата им остават само в паметта.",
      "home.p3.title": "Спешност, която се обяснява",
      "home.p3.text":
        "Всеки инцидент има ниво и причина: вид, засегнати, потвърждения, снимка, време на чакане. Нищо не е черна кутия.",
      "home.p4.title": "Най-близкият подходящ екип",
      "home.p4.text":
        "Системата предлага свободния екип от правилния вид с разстояние и време. Решава операторът.",
      "home.warn":
        'Vigora е прототип и <b style="color:var(--accent-2);font-weight:500">не замества телефон 112</b>. При реална опасност се обадете.',
      "home.call112": "Обадете се на 112",
      "home.tag": "Национален турнир „Джон Атанасов“ · 2026",
      "home.apps": "Приложения",
      "home.apiDocs": "API документация",
      "home.copy": "© 2026 Vigora. Прототип.",
    },

    en: {
      "app.name": "Vigora",
      "common.home": "Vigora — home page",
      "common.close": "Close",
      "common.loading": "Loading…",
      "lang.switch": "Език / Language",
      "lang.bg": "Български",
      "lang.en": "English",
      "theme.toLight": "Light theme",
      "theme.toDark": "Dark theme",
      "call.bar": "If a life is in danger, call",
      "call.112": "Call 112",

      "conn.online": "Online",
      "conn.offline": "No connection",
      "conn.connecting": "Connecting…",

      "err.offline": "No connection to the server. Check your internet connection and try again.",
      "err.invalid": "Invalid data: {details}",
      "err.server": "Server error ({status}).",
      "err.tooMany": "Too many attempts. Try again in a moment.",
      "err.forbidden": "You can't do this",

      "time.justNow": "just now",
      "time.minAgo": "{count} min ago",
      "time.hoursAgo": "{count} h ago",
      "time.daysAgo": { one: "{count} day ago", other: "{count} days ago" },
      "unit.people": { one: "{count} person", other: "{count} people" },
      "unit.m": "{value} m",
      "unit.km": "{value} km",

      "login.username": "Username",
      "login.password": "Password",
      "login.fullName": "Full name",
      "login.submit": "Log in",
      "login.missing": "Enter your username and password.",
      "login.wrong": "Wrong username or password",
      "login.otherApp": "This account is for another app.",
      "login.citizen.app": "Citizens",
      "login.citizen.title": "Citizen login",
      "login.register.title": "Sign up",
      "login.register.submit": "Sign up",
      "login.toRegister": "No account? Sign up",
      "login.toLogin": "Have an account? Log in",
      "login.register.needName": "Enter your full name.",
      "login.register.shortUser": "The username must be at least 3 characters.",
      "login.register.shortPass": "The password must be at least 6 characters.",
      "login.register.taken": "This username is taken",
      "login.demoCitizens": "Demo accounts. Open different tabs for different people.",
      "login.operator.app": "Operator 112",
      "login.operator.title": "Operator login",
      "login.demoAccount": "Demo account",
      "login.team.app": "Team app",
      "login.team.title": "Team login",
      "login.demoTeams": "Demo teams",
      "demo.operator": "Operator 112",
      "demo.med1": "Ambulance 1",
      "demo.med2": "Ambulance 2",
      "demo.fire1": "Fire crew 1",
      "demo.fire2": "Fire crew 2",
      "demo.police1": "Patrol 1",
      "demo.police2": "Patrol 2",

      "top.operator": "Operator 112",
      "top.stats": "Statistics for the last 24 hours",
      "top.stat.open": "Active",
      "top.stat.critical": "Critical",
      "top.stat.confirmed": "Confirmed",
      "top.stat.confirmTime": "To confirmation",
      "top.stat.teams": "Free teams",
      "top.stat.online": "Citizens online",
      "top.resetDemo": "Reset demo",

      "type.medical": "Medical emergency",
      "type.fire": "Fire",
      "type.violence": "Robbery / violence",
      "type.accident": "Traffic accident",
      "type.suspicious": "Suspicious activity",
      "type.other": "Other",
      "status.new": "Received by 112",
      "status.assigned": "Team notified",
      "status.accepted": "Team on the way",
      "status.on_scene": "Team on scene",
      "status.resolved": "Closed",
      "status.false_report": "Rejected",
      "level.critical": "critical",
      "level.high": "high",
      "level.medium": "medium",
      "level.low": "low",
      "teamKind.medical": "Medical team",
      "teamKind.fire": "Fire crew",
      "teamKind.police": "Police",
      "teamLetter.medical": "M",
      "teamLetter.fire": "F",
      "teamLetter.police": "P",

      "push.blocked": "Notifications are blocked in the browser. Questions will only come while the app is open.",
      "push.unsupported": "This browser doesn't support notifications.",
      "push.checkFailed": "We couldn't check the notifications.",
      "push.serverOff": "Notifications are not turned on on this server.",
      "push.denied": "Blocked in the browser settings.",
      "push.on": "On: questions come even when the app is closed.",
      "push.off": "Off: questions only come while the app is open.",
      "push.staff": "Citizens get notifications for witness questions.",

      "profile.title": "Profile",
      "profile.close": "Close the profile",
      "profile.account": "Account",
      "profile.name": "Name",
      "profile.username": "Username",
      "profile.role": "Role",
      "profile.since": "Member since",
      "profile.activity": "Activity",
      "profile.sent": "reports sent",
      "profile.confirmed": "confirmed by others",
      "profile.answers": "witness answers",
      "profile.noReports": "No reports yet.",
      "profile.lastReport": "Last report",
      "profile.settings": "Settings",
      "profile.theme": "Theme",
      "profile.theme.dark": "Dark",
      "profile.theme.light": "Light",
      "profile.theme.system": "Like the device",
      "profile.notify": "Notifications",
      "profile.checking": "Checking…",
      "profile.witness": "I want to get witness questions",
      "profile.witness.hint": "We ask you if you see something when there is a new report nearby.",
      "profile.large": "Larger text",
      "profile.large.hint": "All text gets about 12% bigger.",
      "profile.motion": "Less motion",
      "profile.motion.hint": "No animations. On if the device asks for it.",
      "profile.language": "Language",
      "profile.saved": "Saved.",
      "profile.security": "Security",
      "profile.pw.current": "Current password",
      "profile.pw.new": "New password",
      "profile.pw.newHint": "At least 8 characters, different from the current one.",
      "profile.pw.repeat": "Repeat the new password",
      "profile.pw.submit": "Change password",
      "profile.pw.busy": "Changing…",
      "profile.pw.done": "Your password has been changed.",
      "profile.pw.needCurrent": "Enter your current password.",
      "profile.pw.short": "The new password must be at least {min} characters.",
      "profile.pw.same": "The new password must be different from the current one.",
      "profile.pw.mismatch": "The passwords don't match.",
      "profile.pw.wrongCurrent": "The current password is wrong.",
      "profile.logout": "Log out",
      "profile.privacy": "Privacy",
      "profile.privacy.text":
        "Your location is only used while the app is open and is not stored. Photos stay on our server.",
      "role.citizen": "Citizen",
      "role.operator": "Operator 112",
      "role.team": "Team",
      "role.teamNamed": "Team: {name}",

      "chat.assistant": "Vigora assistant",
      "chat.operator": "Operator 112",
      "chat.citizen": "Reporter",
      "chat.you": "You",
      "chat.youOperator": "You (112)",
      "chat.understood": "Understood by the automatic analysis",
      "chat.call112": "Call 112",
      "chat.noticeShown": "Shown to the reporter: a button to call 112.",
      "chat.waiting": "waiting for an answer",
      "chat.adviceNote": "General advice. Follow the instructions of 112.",
      "chat.sending": "sending…",

      "home.title": "Vigora — a report to 112 in seconds",
      "home.description": "A prototype of a reporting system for 112: citizens, operator and teams in real time.",
      "home.skip": "Skip to content",
      "home.nav": "Main navigation",
      "home.logoLabel": "Vigora, back to the top",
      "home.prototype": "Prototype · 112",
      "home.nav.idea": "The idea",
      "home.nav.citizens": "Citizens",
      "home.nav.operator": "Operator 112",
      "home.nav.teams": "Teams",
      "home.nav.api": "API",
      "home.report": "Send a report",
      "home.menu": "Menu",
      "home.roles": "Report, Witnesses, Urgency, Team",
      "home.role1": "Report",
      "home.role2": "Witnesses",
      "home.role3": "Urgency",
      "home.role4": "Team",
      "home.desc":
        "<b>A report to 112 in seconds, not minutes.</b> People nearby confirm, the operator sees the urgency, and the nearest suitable team sets off.",
      "home.citizenApp": "App for citizens",
      "home.operatorApp": "Operator console",
      "home.screen": "Operator console: a map with a fire, level critical, Fire crew 1 arrives in 3 minutes",
      "home.sc.title": "Operator 112",
      "home.sc.map": "Incident map",
      "home.sc.live": "Live",
      "home.sc.open": "OPEN · 3",
      "home.sc.fire": "Fire",
      "home.sc.critical": "Critical",
      "home.sc.fireMeta": "4 reports · 2 witnesses · 2 min ago",
      "home.sc.fireTeam": "Fire crew 1 · 3 min",
      "home.sc.medical": "Medical emergency",
      "home.sc.high": "High",
      "home.sc.medicalMeta": "1 report · asking 3 people",
      "home.sc.suspicious": "Suspicious",
      "home.sc.low": "Low",
      "home.sc.suspiciousMeta": "2 reports · 9 min ago",
      "home.flt.new": "New report · 10 sec ago",
      "home.flt.fire": "Fire, 3 confirmations",
      "home.flt.accepts": "Fire crew 1 accepts",
      "home.flt.arrives": "Arrives in 3 min",
      "home.scroll": "Scroll down",
      "home.mq.stop": "Stop the motion",
      "home.mq.play": "Start the motion",
      "home.mq.label": "What Vigora does",
      "home.mq.1": "A report in seconds",
      "home.mq.2": "Witnesses nearby",
      "home.mq.3": "Urgency with a reason",
      "home.mq.4": "The nearest team",
      "home.mq.5": "Photos stay with us",
      "home.idea": "The idea",
      "home.idea.title": "When ten people|see the same thing",
      "home.idea.lead":
        "In an incident, many people call 112 and describe the same thing in different ways. Vigora collects the reports from the phone with a place and a photo, merges the duplicates, asks people nearby if they see the same, and sorts everything by urgency, so the right team sets off sooner.",
      "home.p1.title": "Ten reports, one incident",
      "home.p1.text":
        "Reports about the same place and type are merged automatically, so the operator doesn't lose time on repeats.",
      "home.p2.title": "Witnesses in real time",
      "home.p2.text":
        "People nearby get the question “Do you see this?” and answer with one tap. Their locations are only kept in memory.",
      "home.p3.title": "Urgency that explains itself",
      "home.p3.text":
        "Every incident has a level and a reason: type, people affected, confirmations, photo, waiting time. Nothing is a black box.",
      "home.p4.title": "The nearest suitable team",
      "home.p4.text": "The system suggests the free team of the right type, with distance and time. The operator decides.",
      "home.warn":
        'Vigora is a prototype and <b style="color:var(--accent-2);font-weight:500">does not replace calling 112</b>. In real danger, call.',
      "home.call112": "Call 112",
      "home.tag": "National competition “John Atanasoff” · 2026",
      "home.apps": "Apps",
      "home.apiDocs": "API documentation",
      "home.copy": "© 2026 Vigora. Prototype.",
    },
  };

  // ---------- The language ----------

  function stored() {
    try {
      var value = localStorage.getItem(STORAGE_KEY);
      return LANGS.indexOf(value) !== -1 ? value : null;
    } catch (e) {
      return null;
    }
  }

  function fromBrowser() {
    var list = navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || ""];
    return String(list[0] || "").toLowerCase().indexOf("en") === 0 ? "en" : "bg";
  }

  var current = stored() || fromBrowser();

  function lang() {
    return current;
  }

  function locale() {
    return current === "en" ? "en-GB" : "bg-BG";
  }

  // ---------- Texts ----------

  var pluralRules = {};
  function plural(count) {
    if (!pluralRules[current]) pluralRules[current] = new Intl.PluralRules(current);
    return pluralRules[current].select(count);
  }

  function raw(key, language) {
    var dict = DICT[language] || {};
    if (Object.prototype.hasOwnProperty.call(dict, key)) return dict[key];
    return null;
  }

  function has(key) {
    return raw(key, current) !== null || raw(key, "bg") !== null;
  }

  function t(key, params) {
    params = params || {};
    var entry = raw(key, current);
    if (entry === null) entry = raw(key, "bg"); // a missing English text: the Bulgarian one
    if (entry === null) return key;
    if (typeof entry === "object") {
      var form = typeof params.count === "number" ? plural(params.count) : "other";
      entry = entry[form] || entry.other || "";
    }
    return String(entry).replace(/\{(\w+)\}/g, function (match, name) {
      return params[name] === undefined || params[name] === null ? match : formatValue(params[name]);
    });
  }

  // Numbers in placeholders follow the language (1,5 or 1.5).
  function formatValue(value) {
    return typeof value === "number" ? formatNumber(value) : String(value);
  }

  function formatNumber(value, options) {
    return new Intl.NumberFormat(locale(), options).format(value);
  }

  function formatDate(value, options) {
    var date = value instanceof Date ? value : new Date(value);
    if (isNaN(date)) return "";
    return new Intl.DateTimeFormat(locale(), options || { day: "numeric", month: "long", year: "numeric" }).format(date);
  }

  // A value from the backend by its key: label("type", "fire"), label("status", "on_scene"),
  // label("level", "critical"), label("teamKind", "police"). An unknown key keeps the
  // backend's own text.
  function label(group, key, fallback) {
    var name = group + "." + key;
    return has(name) ? t(name) : fallback || key || "";
  }

  // An app's own texts, added after this file (citizen/texts.js, operator/texts.js, team/texts.js).
  function add(dicts) {
    LANGS.forEach(function (language) {
      var more = (dicts && dicts[language]) || {};
      Object.keys(more).forEach(function (key) {
        DICT[language][key] = more[key];
      });
    });
    apply(document);
  }

  // ---------- The page ----------

  function apply(root) {
    root = root || document;
    if (root === document) {
      document.documentElement.setAttribute("lang", current);
    }
    var scope = root.querySelectorAll ? root : document;
    scope.querySelectorAll("[data-i18n]").forEach(function (el) {
      el.textContent = t(el.getAttribute("data-i18n"));
    });
    scope.querySelectorAll("[data-i18n-html]").forEach(function (el) {
      el.innerHTML = t(el.getAttribute("data-i18n-html")); // only our own dictionary texts
    });
    scope.querySelectorAll("[data-i18n-attr]").forEach(function (el) {
      el.getAttribute("data-i18n-attr").split(",").forEach(function (pair) {
        var parts = pair.split(":");
        if (parts.length === 2) el.setAttribute(parts[0].trim(), t(parts[1].trim()));
      });
    });
    drawSwitches(scope);
  }

  // The "BG | EN" switch: two buttons, the current one pressed.
  function drawSwitches(scope) {
    scope.querySelectorAll("[data-lang-switch]").forEach(function (box) {
      if (!box.firstChild) {
        box.classList.add("lang-switch");
        box.setAttribute("role", "group");
        box.innerHTML =
          '<button type="button" data-lang="bg" lang="bg">BG</button>' +
          '<span aria-hidden="true">|</span>' +
          '<button type="button" data-lang="en" lang="en">EN</button>';
      }
      box.setAttribute("aria-label", t("lang.switch"));
      box.querySelectorAll("[data-lang]").forEach(function (button) {
        var on = button.getAttribute("data-lang") === current;
        button.setAttribute("aria-pressed", on ? "true" : "false");
        button.setAttribute("aria-label", t("lang." + button.getAttribute("data-lang")));
      });
    });
  }

  function fire(byUser) {
    var event;
    try {
      event = new CustomEvent("languagechange", { detail: { lang: current, byUser: !!byUser } });
    } catch (e) {
      event = document.createEvent("CustomEvent");
      event.initCustomEvent("languagechange", false, false, { lang: current, byUser: !!byUser });
    }
    document.dispatchEvent(event);
  }

  function change(next, byUser) {
    if (LANGS.indexOf(next) === -1 || next === current) return;
    current = next;
    apply(document);
    fire(byUser);
  }

  // A choice by the person: remembered on this browser.
  function setLanguage(next) {
    if (LANGS.indexOf(next) === -1) return;
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch (e) {
      /* storage blocked: it still changes until the page is closed */
    }
    change(next, true);
  }

  // The profile setting after a login: used only when nothing was chosen on this browser.
  function fromProfile(language) {
    if (!stored()) change(language, false);
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest("[data-lang-switch] [data-lang]");
    if (button) setLanguage(button.getAttribute("data-lang"));
  });

  // Another tab switched: follow it.
  window.addEventListener("storage", function (event) {
    if (event.key === STORAGE_KEY && LANGS.indexOf(event.newValue) !== -1) change(event.newValue, false);
  });

  window.VigoraI18n = {
    t: t,
    has: has,
    lang: lang,
    locale: locale,
    setLanguage: setLanguage,
    fromProfile: fromProfile,
    chosen: stored, // the choice made on this browser, or null
    apply: apply,
    add: add,
    label: label,
    formatNumber: formatNumber,
    formatDate: formatDate,
  };

  // The page is parsed up to this script (scripts are at the end of <body>), so the texts are
  // switched before the first paint; anything later is filled on DOMContentLoaded.
  apply(document);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { apply(document); });
  }
})();

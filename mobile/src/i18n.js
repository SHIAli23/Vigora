// Texts in Bulgarian and English for the phone app, with the same keys and wording as the web
// apps (frontend/shared/i18n.js and the apps' texts.js); the few lines only the phone has are
// under "m.". Bulgarian is the default; English when the phone's language is English.
//
//   t(key, params)          the text in the current language; {name} is filled from params,
//                           and a text with {one, other} forms is picked by params.count
//   label(group, key, text) a backend value by its key: label("type", "fire"),
//                           label("status", "on_scene"), label("level", "high"),
//                           label("teamKind", "police"); an unknown key keeps the server's text
//   lang(), chosen()        the language now, and the one chosen on this phone (or null)
//   setLanguage(language)   switch, remember on the phone and tell the listeners
//   onLanguage(listener)    called after every switch; returns a function that removes it
//   languageSaved(), onLanguageSaved(listener)
//                           the profile has the new language now, so texts the server writes
//                           (history lines) can be loaded again in it
//   formatDate(value), formatNumber(value), locale()
//
// The language is saved on the phone (SecureStore) and in the profile setting
// (api.syncLanguage and the profile screen). Texts written by people and the server's own
// error messages are shown as they come.

import * as SecureStore from "expo-secure-store";

const STORAGE_KEY = "vigora.lang";
export const LANGS = ["bg", "en"];

const DICT = {
  bg: {
    "common.close": "Затвори",
    "common.loading": "Зареждане…",
    "common.cancel": "Отказ",
    "common.ok": "Добре",
    "m.retry": "Опитай пак",

    "conn.online": "На линия",
    "conn.offline": "Няма връзка",
    "conn.connecting": "Свързване…",

    "err.invalid": "Невалидни данни: {details}",
    "err.server": "Грешка от сървъра ({status}).",
    "err.tooMany": "Твърде много опити. Опитайте след малко.",
    "m.err.noServer": "Няма връзка със сървъра {server}.",

    "time.justNow": "току-що",
    "time.minAgo": "преди {count} мин",
    "time.hoursAgo": "преди {count} ч",
    "time.daysAgo": { one: "преди {count} ден", other: "преди {count} дни" },
    "unit.people": { one: "{count} човек", other: "{count} души" },
    "unit.m": "{value} м",
    "unit.km": "{value} км",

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
    "role.citizen": "Гражданин",
    "role.operator": "Оператор 112",
    "role.team": "Екип",
    "role.teamNamed": "Екип: {name}",
    "lang.bg": "Български",
    "lang.en": "English",

    // Login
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
    "login.register.needName": "Въведете име и фамилия.",
    "login.register.taken": "Потребителското име е заето",
    "login.toRegister": "Нямате акаунт? Регистрация",
    "m.login.toLogin": "Вече имате акаунт? Вход",
    "m.login.demo": "Демо акаунти. На различни телефони влезте като различни хора.",
    "m.login.operator": "Оператор",
    "m.login.server": "Сървър:",
    "m.login.change": "промени",

    // Citizen home
    "c.greetingName": "Здравейте, {name}. Какво се случва?",
    "c.greetingNoName": "Здравейте. Какво се случва?",
    "c.chat.danger": "При опасност за живота се обадете на 112",
    "m.call": "При опасност за живота се обадете",
    "c.place": "Вашето място",
    "c.yourLocation": "Вашето местоположение",
    "c.loc.searching": "Търсим…",
    "c.loc.found": "Определено",
    "c.loc.pick": "Посочете мястото на картата",
    "c.loc.gpsOn": "GPS включен",
    "c.loc.gpsOff": "GPS изключен",
    "c.direct": "Директно към 112",
    "c.step1": "Подайте сигнал",
    "c.step1.hint": "Изберете вида на сигнала. Ще го видят операторите на 112 веднага.",
    "c.urgent": "спешно",
    "m.tileUrgent": "{type}, спешно",
    "c.step2": "Помогнете наблизо",
    "c.witness.title": "Помагам като свидетел",
    "c.witness.text":
      "Когато наблизо има нов сигнал, ще ви попитаме дали виждате нещо. Пазим само приблизителна зона и я забравяме, когато затворите приложението.",
    "c.witness.loc": "Местоположение:",
    "m.witness.manual": "избрано на картата",
    "c.witness.gps": "по GPS",
    "c.witness.unknown": "още не е определено",
    "c.pickOnMap": "Избери на картата",
    "c.witness.backOn": "Въпросите като свидетел са включени отново.",
    "c.step3": "Следете статуса",
    "c.myReports": "Моите сигнали",
    "c.noReports": "Още нямате подадени сигнали.",
    "c.confirmedBy": "потвърден от {people}",
    "c.statusToast": "Вашият сигнал: {status}",
    "m.thanksYes": "Благодарим! Потвърждението е изпратено.",
    "c.answer.thanks": "Благодарим за отговора.",
    "c.sent.merged":
      "Други хора вече са съобщили за това. Вашият сигнал е добавен като потвърждение и вдига спешността му.",
    "c.sent.asked": "Операторът на 112 го вижда. Попитахме {people} наблизо дали го потвърждават.",
    "c.sent.plain": "Операторът на 112 го вижда. Ще ви уведомим, когато екип поеме случая.",

    // Sheets
    "m.noCamera": "Няма достъп до камерата",
    "m.noCameraHint": "Разрешете камерата в настройките на телефона.",
    "c.photo": "Снимка",
    "m.photoSafe": "Само от безопасно място.",
    "m.camera": "Камера",
    "m.gallery": "Галерия",
    "m.photo.optional": "по желание",
    "m.photo.optionalYes": "по желание, само при „Да“",
    "m.photo.change": "Смени",
    "m.photo.remove": "Премахни",
    "m.photo.add": "Добави снимка",
    "c.report.danger": "Ако някой е в опасност сега — обадете се на 112",
    "c.report.where": "Къде е?",
    "m.report.place": "Докоснете картата или плъзнете маркера.",
    "c.report.what": "Какво виждате?",
    "c.report.placeholder": "Напр. „Мъж е паднал на тротоара и не отговаря“",
    "c.report.people": "Колко души са засегнати?",
    "c.less": "По-малко",
    "c.more": "Повече",
    "c.report.send": "Изпрати сигнала",
    "c.report.sending": "Изпращане…",
    "c.loc.title": "Къде се намирате?",
    "c.loc.hint": "Докоснете картата там, където сте в момента.",
    "m.loc.noGps": "GPS не е достъпен. Посочете мястото на картата.",
    "c.loc.gps": "Използвай GPS",
    "c.loc.done": "Готово",
    "m.q.title": "Сигнал на {distance} от вас",
    "c.q.warn": "Не се приближавайте! ",
    "c.q.text": "Наблизо е подаден сигнал: {type}. От безопасно място: {question}",
    "c.q.medical": "Виждате ли човек, който се нуждае от медицинска помощ?",
    "c.q.fire": "Виждате ли дим или огън?",
    "c.q.violence": "Виждате ли сбиване, грабеж или нападение?",
    "c.q.accident": "Виждате ли катастрофа на пътя?",
    "c.q.suspicious": "Забелязвате ли подозрителна активност наблизо?",
    "c.q.other": "Виждате ли проблем на това място?",
    "c.q.timer": "Можете да отговорите още {time} мин.",
    "c.answer.yes": "Да, виждам",
    "c.answer.no": "Не",
    "c.answer.unsure": "Не виждам оттук",
    "m.sent.title": "Сигналът е изпратен",

    // Operator
    "top.stat.open": "Активни",
    "top.stat.critical": "Критични",
    "top.stat.confirmed": "Потвърдени",
    "top.stat.confirmTime": "До потвърждение",
    "top.stat.teams": "Свободни екипи",
    "top.stat.online": "Граждани онлайн",
    "top.resetDemo": "Нулирай демото",
    "o.teamFree": "свободен",
    "o.teamBusy": "зает",
    "o.urgencyLine": "Спешност {score} · {level}",
    "o.confirmedBy": "Потвърден от {people}",
    "o.waitingWitnesses": "Чака свидетели ({count})",
    "o.deniedBy": "Отхвърлен от {people}",
    "o.pill.photo": "Снимка",
    "o.affected": "{count} засегнати",
    "o.affectedUnknown": "Брой засегнати не е посочен",
    "o.wait.s": "{value} с",
    "o.wait.min": "{value} мин",
    "o.newCritical": "Нов критичен сигнал: {type}",
    "o.legendTeam": "Екип",
    "m.queue": "Опашка",
    "o.queue": "Сигнали по спешност",
    "o.queue.empty": "Няма активни сигнали.",
    "o.queue.emptyHint": "Новите ще се появят тук автоматично.",
    "o.empty.title": "Изберете сигнал",
    "m.empty.text": "Изберете сигнал от списъка или от картата, за да видите подробностите и да изпратите екип.",
    "o.reset.title": "Нулиране на демото",
    "o.reset.text":
      "Всички сигнали, свидетелски отговори и задачи ще бъдат изтрити, а екипите ще станат свободни. Акаунтите остават. Това не може да се отмени.",
    "o.reset.confirm": "Нулирай",
    "o.resetDone": "Демото е нулирано.",

    // Incident detail
    "c.report": "Сигнал",
    "o.false.title": "Фалшив сигнал?",
    "o.false.text": "Доверието към подателите ще намалее.",
    "o.falseReport": "Фалшив сигнал",
    "o.markedFalse": "Сигналът е отбелязан като фалшив.",
    "o.received": "{status}. Получен в {time}.",
    "o.why": "Защо е с тази спешност",
    "o.total": "Общо",
    "o.witnesses": "Свидетели наблизо",
    "o.noWitnesses": "Нямаше хора наблизо, споделили местоположение.",
    "o.w.yes": "Да:",
    "o.w.no": "Не:",
    "o.w.unsure": "Не виждат:",
    "o.w.waiting": "Чакат:",
    "o.moreReports": {
      one: "Още {count} човек е подал отделен сигнал за същото място.",
      other: "Още {count} души са подали отделен сигнал за същото място.",
    },
    "o.teams": "Екипи",
    "o.recommended": "Препоръчан",
    "o.teamMeta": "{kind} · {distance} · около {eta} мин",
    "o.send": "Изпрати",
    "o.noTeam": "Няма свободен подходящ екип в момента.",
    "o.sentTeam": "Изпратен екип: {team}",
    "o.reports": "Сигнали от граждани ({count})",
    "o.noDescription": "Без описание",
    "o.trust": "доверие на подателя: {value}/100",
    "o.photos": "Снимки",
    "o.openPhoto": "Отвори снимката",
    "m.closePhoto": "Затвори снимката",
    "o.resolve": "Приключи",
    "o.resolved": "Сигналът е приключен.",
    "o.history": "История",

    "urgency.type": "Тип: {type}",
    "urgency.people": "Засегнати хора: {count}",
    "urgency.confirmations": "Потвърждения: {count}",
    "urgency.photo": "Има снимка",
    "urgency.photoSuspicious": "Снимката е съмнителна",
    "urgency.waiting": "Чака {minutes} мин",
    "urgency.denials": "Отхвърляния от свидетели: {count}",
    "urgency.trust": "Репутация на подателите",

    "history.report": "Нов сигнал: {type}",
    "history.repeat": "Повторен сигнал от същия човек (не се брои отново)",
    "history.merged": "Обединен дублиран сигнал (общо {count} подателя)",
    "history.mergedPlain": "Обединен сигнал",
    "history.witnessAsked": { one: "Изпратен въпрос до {count} човек наблизо", other: "Изпратен въпрос до {count} души наблизо" },
    "history.witnessAnswer": "Свидетел на {distance} {answer}",
    "history.witness.yes": "потвърди",
    "history.witness.no": "не вижда нищо",
    "history.witness.unsure": "не вижда оттам",
    "history.witness.": "отговори",
    "history.guideQuestion": "Въпрос към подателя: {question}",
    "history.guideAnswer": "Отговор: {question} – {answer}",
    "history.answer.yes": "да",
    "history.answer.no": "не",
    "history.answer.unknown": "не знам",
    "history.citizenQuestion": "Въпрос от подателя: {text}",
    "history.operatorMessage": "Съобщение до подателя: {text}",
    "history.danger": "Опасност по думите на подателя: {flags}",
    "history.dangerUrgent": "звучи животозастрашаващо",
    "history.photoCheck": "Проверка на снимката: {text}",
    "history.assigned": "Назначен: {team}",
    "history.teamStatus": "{team}: {status}",
    "history.resolved": "Приключен от оператор",
    "history.falseReport": "Маркиран като фалшив сигнал",

    // Profile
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
    "m.notify.citizen":
      "Въпросите като свидетел идват, докато приложението е отворено. Известия при затворено приложение има в уеб приложението.",
    "m.notify.other": "Известия получават гражданите за въпросите като свидетел.",
    "profile.witness": "Искам да получавам въпроси като свидетел",
    "profile.witness.hint": "Да ви питаме дали виждате нещо, когато наблизо има нов сигнал.",
    "profile.large": "По-голям текст",
    "profile.large.hint": "Целият текст става с около 12% по-едър.",
    "profile.motion": "По-малко движение",
    "m.motion.hint": "Без анимации. Включено, ако телефонът го иска.",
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
  },

  en: {
    "common.close": "Close",
    "common.loading": "Loading…",
    "common.cancel": "Cancel",
    "common.ok": "OK",
    "m.retry": "Try again",

    "conn.online": "Online",
    "conn.offline": "No connection",
    "conn.connecting": "Connecting…",

    "err.invalid": "Invalid data: {details}",
    "err.server": "Server error ({status}).",
    "err.tooMany": "Too many attempts. Try again in a moment.",
    "m.err.noServer": "No connection to the server {server}.",

    "time.justNow": "just now",
    "time.minAgo": "{count} min ago",
    "time.hoursAgo": "{count} h ago",
    "time.daysAgo": { one: "{count} day ago", other: "{count} days ago" },
    "unit.people": { one: "{count} person", other: "{count} people" },
    "unit.m": "{value} m",
    "unit.km": "{value} km",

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
    "role.citizen": "Citizen",
    "role.operator": "Operator 112",
    "role.team": "Team",
    "role.teamNamed": "Team: {name}",
    "lang.bg": "Български",
    "lang.en": "English",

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
    "login.register.needName": "Enter your full name.",
    "login.register.taken": "This username is taken",
    "login.toRegister": "No account? Sign up",
    "m.login.toLogin": "Already have an account? Log in",
    "m.login.demo": "Demo accounts. On different phones, log in as different people.",
    "m.login.operator": "Operator",
    "m.login.server": "Server:",
    "m.login.change": "change",

    "c.greetingName": "Hello, {name}. What is happening?",
    "c.greetingNoName": "Hello. What is happening?",
    "c.chat.danger": "If a life is in danger, call 112",
    "m.call": "If a life is in danger, call",
    "c.place": "Your place",
    "c.yourLocation": "Your location",
    "c.loc.searching": "Searching…",
    "c.loc.found": "Found",
    "c.loc.pick": "Mark the place on the map",
    "c.loc.gpsOn": "GPS on",
    "c.loc.gpsOff": "GPS off",
    "c.direct": "Straight to 112",
    "c.step1": "Send a report",
    "c.step1.hint": "Choose the type of report. The 112 operators will see it at once.",
    "c.urgent": "urgent",
    "m.tileUrgent": "{type}, urgent",
    "c.step2": "Help nearby",
    "c.witness.title": "I help as a witness",
    "c.witness.text":
      "When there is a new report nearby, we will ask you if you see something. We keep only a rough area and forget it when you close the app.",
    "c.witness.loc": "Location:",
    "m.witness.manual": "chosen on the map",
    "c.witness.gps": "by GPS",
    "c.witness.unknown": "not set yet",
    "c.pickOnMap": "Choose on the map",
    "c.witness.backOn": "Witness questions are on again.",
    "c.step3": "Follow the status",
    "c.myReports": "My reports",
    "c.noReports": "You haven't sent any reports yet.",
    "c.confirmedBy": "confirmed by {people}",
    "c.statusToast": "Your report: {status}",
    "m.thanksYes": "Thank you! Your confirmation was sent.",
    "c.answer.thanks": "Thank you for your answer.",
    "c.sent.merged":
      "Other people have already reported this. Your report was added as a confirmation and raises its urgency.",
    "c.sent.asked": "The 112 operator can see it. We asked {people} nearby whether they can confirm it.",
    "c.sent.plain": "The 112 operator can see it. We will let you know when a team takes the case.",

    "m.noCamera": "No access to the camera",
    "m.noCameraHint": "Allow the camera in the phone's settings.",
    "c.photo": "Photo",
    "m.photoSafe": "Only from a safe place.",
    "m.camera": "Camera",
    "m.gallery": "Gallery",
    "m.photo.optional": "optional",
    "m.photo.optionalYes": "optional, only with “Yes”",
    "m.photo.change": "Change",
    "m.photo.remove": "Remove",
    "m.photo.add": "Add a photo",
    "c.report.danger": "If someone is in danger now — call 112",
    "c.report.where": "Where is it?",
    "m.report.place": "Tap the map or drag the marker.",
    "c.report.what": "What do you see?",
    "c.report.placeholder": "E.g. “A man fell on the pavement and doesn't respond”",
    "c.report.people": "How many people are affected?",
    "c.less": "Fewer",
    "c.more": "More",
    "c.report.send": "Send the report",
    "c.report.sending": "Sending…",
    "c.loc.title": "Where are you?",
    "c.loc.hint": "Tap the map where you are right now.",
    "m.loc.noGps": "GPS is not available. Mark the place on the map.",
    "c.loc.gps": "Use GPS",
    "c.loc.done": "Done",
    "m.q.title": "Report {distance} from you",
    "c.q.warn": "Don't go near! ",
    "c.q.text": "A report was sent nearby: {type}. From a safe place: {question}",
    "c.q.medical": "Do you see a person who needs medical help?",
    "c.q.fire": "Do you see smoke or fire?",
    "c.q.violence": "Do you see a fight, robbery or attack?",
    "c.q.accident": "Do you see a road accident?",
    "c.q.suspicious": "Do you notice suspicious activity nearby?",
    "c.q.other": "Do you see a problem at this place?",
    "c.q.timer": "You can answer for {time} more min.",
    "c.answer.yes": "Yes, I see it",
    "c.answer.no": "No",
    "c.answer.unsure": "I can't see from here",
    "m.sent.title": "Report sent",

    "top.stat.open": "Active",
    "top.stat.critical": "Critical",
    "top.stat.confirmed": "Confirmed",
    "top.stat.confirmTime": "To confirmation",
    "top.stat.teams": "Free teams",
    "top.stat.online": "Citizens online",
    "top.resetDemo": "Reset demo",
    "o.teamFree": "free",
    "o.teamBusy": "busy",
    "o.urgencyLine": "Urgency {score} · {level}",
    "o.confirmedBy": "Confirmed by {people}",
    "o.waitingWitnesses": "Waiting for witnesses ({count})",
    "o.deniedBy": "Denied by {people}",
    "o.pill.photo": "Photo",
    "o.affected": "{count} affected",
    "o.affectedUnknown": "Number affected not given",
    "o.wait.s": "{value} s",
    "o.wait.min": "{value} min",
    "o.newCritical": "New critical report: {type}",
    "o.legendTeam": "Team",
    "m.queue": "Queue",
    "o.queue": "Reports by urgency",
    "o.queue.empty": "No active reports.",
    "o.queue.emptyHint": "New ones will appear here by themselves.",
    "o.empty.title": "Choose a report",
    "m.empty.text": "Choose a report from the list or the map to see the details and send a team.",
    "o.reset.title": "Reset the demo",
    "o.reset.text":
      "All reports, witness answers and tasks will be deleted, and the teams will become free. The accounts stay. This can't be undone.",
    "o.reset.confirm": "Reset",
    "o.resetDone": "The demo was reset.",

    "c.report": "Report",
    "o.false.title": "False report?",
    "o.false.text": "The trust in the reporters will go down.",
    "o.falseReport": "False report",
    "o.markedFalse": "The report is marked as false.",
    "o.received": "{status}. Received at {time}.",
    "o.why": "Why this urgency",
    "o.total": "Total",
    "o.witnesses": "Witnesses nearby",
    "o.noWitnesses": "Nobody nearby had shared their location.",
    "o.w.yes": "Yes:",
    "o.w.no": "No:",
    "o.w.unsure": "Can't see:",
    "o.w.waiting": "Waiting:",
    "o.moreReports": {
      one: "{count} more person sent a separate report for the same place.",
      other: "{count} more people sent a separate report for the same place.",
    },
    "o.teams": "Teams",
    "o.recommended": "Recommended",
    "o.teamMeta": "{kind} · {distance} · about {eta} min",
    "o.send": "Send",
    "o.noTeam": "No free suitable team right now.",
    "o.sentTeam": "Team sent: {team}",
    "o.reports": "Reports from citizens ({count})",
    "o.noDescription": "No description",
    "o.trust": "reporter's trust: {value}/100",
    "o.photos": "Photos",
    "o.openPhoto": "Open the photo",
    "m.closePhoto": "Close the photo",
    "o.resolve": "Resolve",
    "o.resolved": "The report is resolved.",
    "o.history": "History",

    "urgency.type": "Type: {type}",
    "urgency.people": "People affected: {count}",
    "urgency.confirmations": "Confirmations: {count}",
    "urgency.photo": "Has a photo",
    "urgency.photoSuspicious": "The photo is doubtful",
    "urgency.waiting": "Waiting {minutes} min",
    "urgency.denials": "Denied by witnesses: {count}",
    "urgency.trust": "Reporters' reputation",

    "history.report": "New report: {type}",
    "history.repeat": "Repeated report from the same person (not counted again)",
    "history.merged": "Merged duplicate report ({count} reporters in total)",
    "history.mergedPlain": "Merged report",
    "history.witnessAsked": { one: "Question sent to {count} person nearby", other: "Question sent to {count} people nearby" },
    "history.witnessAnswer": "Witness {distance} away {answer}",
    "history.witness.yes": "confirmed",
    "history.witness.no": "sees nothing",
    "history.witness.unsure": "can't see from there",
    "history.witness.": "answered",
    "history.guideQuestion": "Question to the reporter: {question}",
    "history.guideAnswer": "Answer: {question} – {answer}",
    "history.answer.yes": "yes",
    "history.answer.no": "no",
    "history.answer.unknown": "don't know",
    "history.citizenQuestion": "Question from the reporter: {text}",
    "history.operatorMessage": "Message to the reporter: {text}",
    "history.danger": "Danger in the reporter's words: {flags}",
    "history.dangerUrgent": "sounds life-threatening",
    "history.photoCheck": "Photo check: {text}",
    "history.assigned": "Assigned: {team}",
    "history.teamStatus": "{team}: {status}",
    "history.resolved": "Resolved by the operator",
    "history.falseReport": "Marked as a false report",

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
    "m.notify.citizen":
      "Witness questions come while the app is open. Notifications when the app is closed are in the web app.",
    "m.notify.other": "Citizens get notifications for witness questions.",
    "profile.witness": "I want to get witness questions",
    "profile.witness.hint": "We ask you if you see something when there is a new report nearby.",
    "profile.large": "Larger text",
    "profile.large.hint": "All text gets about 12% bigger.",
    "profile.motion": "Less motion",
    "m.motion.hint": "No animations. On if the phone asks for it.",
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
    "profile.privacy.text": "Your location is only used while the app is open and is not stored. Photos stay on our server.",
  },
};

// ---------- The language ----------

// The phone's own language: English if it starts with "en", otherwise Bulgarian.
function fromPhone() {
  try {
    const locale = Intl.DateTimeFormat().resolvedOptions().locale || "";
    return locale.toLowerCase().startsWith("en") ? "en" : "bg";
  } catch (e) {
    return "bg";
  }
}

let current = "bg";
let choice = null; // the language chosen on this phone, or null: then the phone's language
const listeners = new Set();

export function lang() {
  return current;
}

export function chosen() {
  return choice;
}

export function locale() {
  return current === "en" ? "en-GB" : "bg-BG";
}

// Read the saved choice once, before the first screen is drawn.
export async function loadLanguage() {
  try {
    const value = await SecureStore.getItemAsync(STORAGE_KEY);
    choice = LANGS.includes(value) ? value : null;
  } catch (e) {
    choice = null;
  }
  current = choice || fromPhone();
  return current;
}

// Switch the language: remembered on the phone and every listener is told. Saving it in the
// profile is the caller's part (api.syncLanguage, the profile screen).
export async function setLanguage(language) {
  if (!LANGS.includes(language)) return;
  const changed = language !== current;
  choice = language;
  current = language;
  if (changed) listeners.forEach((listener) => listener(current));
  try {
    await SecureStore.setItemAsync(STORAGE_KEY, language);
  } catch (e) {
    /* not saved: it still works until the app is closed */
  }
}

export function onLanguage(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

const savedListeners = new Set();

export function languageSaved() {
  savedListeners.forEach((listener) => listener(current));
}

export function onLanguageSaved(listener) {
  savedListeners.add(listener);
  return () => savedListeners.delete(listener);
}

// ---------- Texts ----------

const pluralRules = {};
function plural(count) {
  try {
    if (!pluralRules[current]) pluralRules[current] = new Intl.PluralRules(current);
    return pluralRules[current].select(count);
  } catch (e) {
    return count === 1 ? "one" : "other"; // a phone without Intl.PluralRules
  }
}

function raw(key, language) {
  const dict = DICT[language] || {};
  return Object.prototype.hasOwnProperty.call(dict, key) ? dict[key] : null;
}

export function has(key) {
  return raw(key, current) !== null || raw(key, "bg") !== null;
}

export function formatNumber(value, options) {
  try {
    return new Intl.NumberFormat(locale(), options).format(value);
  } catch (e) {
    return String(value);
  }
}

export function t(key, params = {}) {
  let entry = raw(key, current);
  if (entry === null) entry = raw(key, "bg"); // a missing English text: the Bulgarian one
  if (entry === null) return key;
  if (typeof entry === "object") {
    const form = typeof params.count === "number" ? plural(params.count) : "other";
    entry = entry[form] || entry.other || "";
  }
  return String(entry).replace(/\{(\w+)\}/g, (match, name) => {
    const value = params[name];
    if (value === undefined || value === null) return match;
    return typeof value === "number" ? formatNumber(value) : String(value);
  });
}

// A value from the backend by its key; an unknown key keeps the backend's own text.
export function label(group, key, fallback) {
  const name = group + "." + key;
  return has(name) ? t(name) : fallback || key || "";
}

export function formatDate(value, options = { day: "numeric", month: "long", year: "numeric" }) {
  const date = value instanceof Date ? value : new Date(value);
  if (isNaN(date)) return "";
  try {
    return new Intl.DateTimeFormat(locale(), options).format(date);
  } catch (e) {
    return date.toISOString().slice(0, 10);
  }
}

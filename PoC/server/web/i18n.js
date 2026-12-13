// Textos da interface do PWA em português, inglês e espanhol. O idioma é o da Minnie (global no servidor):
// chega em /api/info e pelo /ws ({"type":"language"}) quando alguém troca por voz ou pelo seletor.
// No HTML: data-i18n (texto), data-i18n-placeholder, data-i18n-aria (aria-label), data-i18n-say (chip).

const STRINGS = {
  pt: {
    connected: "conectada",
    disconnected: "desconectada",
    language: "Idioma",
    insecureTitle: "Abra pelo HTTPS para usar o microfone e as notificações.",
    insecureStep1: "1. Instale o certificado:",
    insecureCa: "baixar minnie-ca.crt",
    insecureStep2: "2. Depois abra",
    insecureLink: "o endereço HTTPS",
    unlock: "Toque aqui para ativar o som",
    "status.idle": "Toque para falar",
    "status.listening": "Ouvindo…",
    "status.thinking": "Pensando…",
    "status.speaking": "Falando…",
    "status.playing": "Tocando",
    "status.alarm": "Alarme!",
    talkAria: "Falar com a Minnie",
    talk: "Falar",
    talkListening: "Ouvindo",
    stop: "Parar",
    stopAlarm: "Parar alarme",
    micDenied: "Sem permissão para o microfone. Libere nas configurações do navegador.",
    micError: "Microfone indisponível: {msg}",
    textPlaceholder: "Ou escreva um pedido…",
    send: "Enviar",
    chipTime: "Que horas são?",
    sayTime: "Que horas são?",
    chipDate: "Que dia é hoje?",
    sayDate: "Que dia é hoje?",
    chipAlarms: "Meus alarmes",
    sayAlarms: "Quais são os meus alarmes?",
    chipPlay: "Tocar música…",
    fillPlay: "Toca ",
    chipAlarm: "Alarme em…",
    fillAlarm: "Alarme em ",
    volume: "Volume",
    alarms: "Alarmes",
    timezone: "fuso {tz}",
    noAlarms: "Nenhum alarme.",
    alarmWhen: "Data e hora",
    alarmLabel: "Compromisso (opcional)",
    alarmCreate: "Criar alarme",
    alarmDefault: "Alarme",
    alarmCancel: "Cancelar",
    alarmCancelAria: "Cancelar {what}",
    alarmCreateError: "Não consegui criar o alarme.",
    notifications: "Notificações",
    pushIdle: "Os alarmes chegam como notificação, mesmo com o app fechado.",
    pushEnable: "Ativar notificações",
    pushTest: "Testar",
    pushIos: "No iPhone, adicione o app à tela de início (Compartilhar → Adicionar à Tela de Início) e abra por lá.",
    pushUnsupported: "Este navegador não suporta notificações aqui (precisa de HTTPS).",
    pushOn: "Notificações ativas neste aparelho.",
    pushDenied: "As notificações foram bloqueadas. Libere nas configurações do navegador.",
    pushFailed: "Não consegui ativar: {msg}",
    pushSent: "Notificação de teste enviada.",
    pushNone: "Nenhum aparelho recebeu (veja o log do servidor).",
  },
  en: {
    connected: "connected",
    disconnected: "disconnected",
    language: "Language",
    insecureTitle: "Open over HTTPS to use the microphone and notifications.",
    insecureStep1: "1. Install the certificate:",
    insecureCa: "download minnie-ca.crt",
    insecureStep2: "2. Then open",
    insecureLink: "the HTTPS address",
    unlock: "Tap here to turn on sound",
    "status.idle": "Tap to talk",
    "status.listening": "Listening…",
    "status.thinking": "Thinking…",
    "status.speaking": "Speaking…",
    "status.playing": "Playing",
    "status.alarm": "Alarm!",
    talkAria: "Talk to Minnie",
    talk: "Talk",
    talkListening: "Listening",
    stop: "Stop",
    stopAlarm: "Stop alarm",
    micDenied: "No microphone permission. Allow it in the browser settings.",
    micError: "Microphone unavailable: {msg}",
    textPlaceholder: "Or type a request…",
    send: "Send",
    chipTime: "What time is it?",
    sayTime: "What time is it?",
    chipDate: "What's the date?",
    sayDate: "What's the date today?",
    chipAlarms: "My alarms",
    sayAlarms: "What are my alarms?",
    chipPlay: "Play music…",
    fillPlay: "Play ",
    chipAlarm: "Alarm in…",
    fillAlarm: "Alarm in ",
    volume: "Volume",
    alarms: "Alarms",
    timezone: "time zone {tz}",
    noAlarms: "No alarms.",
    alarmWhen: "Date and time",
    alarmLabel: "Appointment (optional)",
    alarmCreate: "Create alarm",
    alarmDefault: "Alarm",
    alarmCancel: "Cancel",
    alarmCancelAria: "Cancel {what}",
    alarmCreateError: "I couldn't create the alarm.",
    notifications: "Notifications",
    pushIdle: "Alarms arrive as notifications, even with the app closed.",
    pushEnable: "Turn on notifications",
    pushTest: "Test",
    pushIos: "On iPhone, add the app to the Home Screen (Share → Add to Home Screen) and open it from there.",
    pushUnsupported: "This browser doesn't support notifications here (HTTPS required).",
    pushOn: "Notifications are on for this device.",
    pushDenied: "Notifications are blocked. Allow them in the browser settings.",
    pushFailed: "Couldn't turn them on: {msg}",
    pushSent: "Test notification sent.",
    pushNone: "No device received it (check the server log).",
  },
  es: {
    connected: "conectada",
    disconnected: "desconectada",
    language: "Idioma",
    insecureTitle: "Abre por HTTPS para usar el micrófono y las notificaciones.",
    insecureStep1: "1. Instala el certificado:",
    insecureCa: "descargar minnie-ca.crt",
    insecureStep2: "2. Después abre",
    insecureLink: "la dirección HTTPS",
    unlock: "Toca aquí para activar el sonido",
    "status.idle": "Toca para hablar",
    "status.listening": "Escuchando…",
    "status.thinking": "Pensando…",
    "status.speaking": "Hablando…",
    "status.playing": "Sonando",
    "status.alarm": "¡Alarma!",
    talkAria: "Hablar con Minnie",
    talk: "Hablar",
    talkListening: "Escuchando",
    stop: "Parar",
    stopAlarm: "Parar alarma",
    micDenied: "Sin permiso para el micrófono. Actívalo en la configuración del navegador.",
    micError: "Micrófono no disponible: {msg}",
    textPlaceholder: "O escribe un pedido…",
    send: "Enviar",
    chipTime: "¿Qué hora es?",
    sayTime: "¿Qué hora es?",
    chipDate: "¿Qué día es hoy?",
    sayDate: "¿Qué día es hoy?",
    chipAlarms: "Mis alarmas",
    sayAlarms: "¿Cuáles son mis alarmas?",
    chipPlay: "Poner música…",
    fillPlay: "Pon ",
    chipAlarm: "Alarma en…",
    fillAlarm: "Alarma en ",
    volume: "Volumen",
    alarms: "Alarmas",
    timezone: "zona horaria {tz}",
    noAlarms: "Ninguna alarma.",
    alarmWhen: "Fecha y hora",
    alarmLabel: "Compromiso (opcional)",
    alarmCreate: "Crear alarma",
    alarmDefault: "Alarma",
    alarmCancel: "Cancelar",
    alarmCancelAria: "Cancelar {what}",
    alarmCreateError: "No pude crear la alarma.",
    notifications: "Notificaciones",
    pushIdle: "Las alarmas llegan como notificación, incluso con la app cerrada.",
    pushEnable: "Activar notificaciones",
    pushTest: "Probar",
    pushIos: "En el iPhone, añade la app a la pantalla de inicio (Compartir → Añadir a pantalla de inicio) y ábrela desde allí.",
    pushUnsupported: "Este navegador no admite notificaciones aquí (necesita HTTPS).",
    pushOn: "Notificaciones activas en este dispositivo.",
    pushDenied: "Las notificaciones están bloqueadas. Actívalas en la configuración del navegador.",
    pushFailed: "No pude activarlas: {msg}",
    pushSent: "Notificación de prueba enviada.",
    pushNone: "Ningún dispositivo la recibió (mira el log del servidor).",
  },
};

export const LANGUAGES = [
  { code: "pt", name: "Português", locale: "pt-BR" },
  { code: "en", name: "English", locale: "en-US" },
  { code: "es", name: "Español", locale: "es-ES" },
];

// antes do servidor responder: o último idioma visto (offline), senão o do navegador, senão português
let lang = pick(localStorage.getItem("lang") || navigator.language?.slice(0, 2));

function pick(code) {
  return STRINGS[code] ? code : "pt";
}

export function getLang() {
  return lang;
}

export function locale() {
  return LANGUAGES.find((l) => l.code === lang)?.locale || "pt-BR";
}

/** Texto no idioma atual, com {nome} trocado pelos valores. */
export function t(key, vars = {}) {
  const text = STRINGS[lang][key] ?? STRINGS.pt[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (m, name) => (name in vars ? String(vars[name]) : m));
}

/** Troca o idioma e reescreve os textos fixos do HTML. Devolve true se mudou. */
export function setLang(code) {
  const next = pick(code);
  const changed = next !== lang;
  lang = next;
  localStorage.setItem("lang", lang);
  applyDom();
  return changed;
}

export function applyDom(root = document) {
  document.documentElement.lang = locale();
  for (const el of root.querySelectorAll("[data-i18n]")) el.textContent = t(el.dataset.i18n);
  for (const el of root.querySelectorAll("[data-i18n-placeholder]")) el.placeholder = t(el.dataset.i18nPlaceholder);
  for (const el of root.querySelectorAll("[data-i18n-aria]")) el.setAttribute("aria-label", t(el.dataset.i18nAria));
  for (const el of root.querySelectorAll("[data-i18n-say]")) el.dataset.say = t(el.dataset.i18nSay);
  for (const el of root.querySelectorAll("[data-i18n-fill]")) el.dataset.fill = t(el.dataset.i18nFill);
}

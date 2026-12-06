"use strict";

const FALLBACK_TITLE = "Evo Agent Hub";
const FALLBACK_URL = "/inbox";
const ICON = "/icon-192.png";
const DEVICES = "/v1/me/push/devices";

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

function readPayload(data) {
  if (!data) return null;
  try {
    const value = data.json();
    return value && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}

function text(value, fallback) {
  return typeof value === "string" && value.trim() ? value : fallback;
}

function ownUrl(url) {
  const origin = self.location.origin;
  try {
    const parsed = new URL(typeof url === "string" && url ? url : FALLBACK_URL, origin);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return new URL(FALLBACK_URL, origin).href;
    return new URL(`${parsed.pathname}${parsed.search}${parsed.hash}`, origin).href;
  } catch {
    return new URL(FALLBACK_URL, origin).href;
  }
}

self.addEventListener("push", (event) => {
  const payload = readPayload(event.data) || {};
  const title = text(payload.title, FALLBACK_TITLE);
  const options = {
    body: text(payload.body, ""),
    icon: ICON,
    badge: ICON,
    data: { url: ownUrl(payload.url), kind: text(payload.kind, null), project: text(payload.project, null) },
  };
  if (typeof payload.tag === "string" && payload.tag) options.tag = payload.tag;
  event.waitUntil(Promise.all([self.registration.showNotification(title, options), noteDecision(payload)]));
});

async function noteDecision(payload) {
  if (payload.kind !== "decision") return;
  try {
    if (typeof self.navigator === "object" && self.navigator && typeof self.navigator.setAppBadge === "function") {
      await self.navigator.setAppBadge();
    }
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of windows) client.postMessage({ type: "attention" });
  } catch {
    // A badge is a courtesy: the notification above is what matters.
  }
}

async function openPage(url) {
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  const same = windows.find((client) => client.url === url);
  if (same) return same.focus();
  const first = windows.find((client) => client.url.startsWith(self.location.origin));
  if (first) {
    try {
      const focused = await first.focus();
      const moved = typeof focused.navigate === "function" ? await focused.navigate(url) : null;
      if (moved) return moved;
    } catch {
      // A tab this worker does not control cannot be navigated: a new one opens below.
    }
  }
  return self.clients.openWindow(url);
}

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  event.waitUntil(openPage(ownUrl(data.url)));
});

async function serverKey(old) {
  const known = old && old.options && old.options.applicationServerKey;
  if (known) return known;
  const response = await fetch("/v1/push/config", { credentials: "same-origin" });
  if (!response.ok) return null;
  const config = await response.json();
  const key = config && config.vapid_public_key;
  if (typeof key !== "string" || !key) return null;
  const padded = key.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (key.length % 4)) % 4);
  return Uint8Array.from(atob(padded), (char) => char.charCodeAt(0));
}

async function resubscribe(event) {
  const subscription =
    event.newSubscription ||
    (await (async () => {
      const key = await serverKey(event.oldSubscription);
      if (!key) return null;
      return self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    })());
  if (!subscription) return;
  const csrf = await fetch("/v1/auth/web/csrf", { credentials: "same-origin" });
  if (!csrf.ok) return;
  const { csrf: token, header } = await csrf.json();
  await fetch(DEVICES, {
    method: "POST",
    credentials: "same-origin",
    headers: { "content-type": "application/json", [header]: token },
    body: JSON.stringify({ kind: "webpush", subscription: subscription.toJSON() }),
  });
}

self.addEventListener("pushsubscriptionchange", (event) => {
  event.waitUntil(resubscribe(event).catch(() => undefined));
});

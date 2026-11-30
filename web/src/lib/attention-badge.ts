/**
 * What the tab shows of the decisions that need the member (web/DESIGN.md, Chat home; docs/notifications.md): a
 * "(N) " before the tab's title, a dot on the favicon and the app badge of an installed web app. The number is
 * GET /v1/me/notifications/attention: the open decisions that block a waiting or parked run, plus those opened after the
 * member last opened the Inbox. The bell keeps the whole backlog.
 *
 * The pieces here have no React in them: the title, the favicon dot and the badge API, and what this browser keeps
 * (the switch "Show count in browser tab", and when the Inbox was last open).
 */

export const TAB_COUNT_KEY = "evo.attention.tab";
export const INBOX_SEEN_KEY = "evo.inbox.seen";
/** The one event of this window that says the switch changed: a `storage` event only reaches the other tabs. */
export const TAB_COUNT_EVENT = "evo:attention-tab";

const PREFIX = /^\(\d+\) /;
const DOT_FALLBACK = "#e9a23b";

/** The title with its "(N) " prefix put, changed or taken off (count 0). */
export function titleWithCount(title: string, count: number): string {
  const bare = title.replace(PREFIX, "");
  return count > 0 ? `(${count}) ${bare}` : bare;
}

/** Whether the member wants the count in this browser's tab: on until they turn it off. */
export function readShowCount(storage: Pick<Storage, "getItem"> = window.localStorage): boolean {
  try {
    return storage.getItem(TAB_COUNT_KEY) !== "off";
  } catch {
    return true;
  }
}

export function writeShowCount(on: boolean): void {
  try {
    window.localStorage.setItem(TAB_COUNT_KEY, on ? "on" : "off");
  } catch {
    // Storage is blocked: the switch holds for this page only.
  }
  window.dispatchEvent(new Event(TAB_COUNT_EVENT));
}

/** When the member last had the Inbox open (an ISO time), or null before the first visit. */
export function readInboxSeen(storage: Pick<Storage, "getItem"> = window.localStorage): string | null {
  try {
    return storage.getItem(INBOX_SEEN_KEY);
  } catch {
    return null;
  }
}

export function writeInboxSeen(now: Date = new Date()): void {
  try {
    window.localStorage.setItem(INBOX_SEEN_KEY, now.toISOString());
  } catch {
    // Without storage every decision counts as new, which only makes the number larger.
  }
}

/** The app badge of an installed web app: set to `count`, cleared at 0; a browser without the API does nothing. */
export async function setAppBadge(count: number): Promise<void> {
  const nav = navigator as Navigator & { setAppBadge?: (count: number) => Promise<void>; clearAppBadge?: () => Promise<void> };
  try {
    if (count > 0) await nav.setAppBadge?.(count);
    else await nav.clearAppBadge?.();
  } catch {
    // The badge is a courtesy: a refusal (not installed) is not an error.
  }
}

function iconLink(): HTMLLinkElement | null {
  return document.querySelector<HTMLLinkElement>('link[rel~="icon"][data-attention-dot], link[rel~="icon"]');
}

/** Whether the tab's favicon is the web's own mark (same origin as the page), the only one the dot is drawn on. */
export function ownFavicon(link: HTMLLinkElement | null, origin: string): boolean {
  if (!link?.href) return true;
  try {
    return new URL(link.href, origin).origin === origin;
  } catch {
    return false;
  }
}

function loadIcon(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("icon"));
    image.src = src;
  });
}

let original: string | null = null;

/**
 * Put the attention dot on the favicon, drawn from public/icon.svg of this origin, or take it off (`on` false). A
 * favicon of another origin (the hub's branding) is left alone: a canvas cannot read it, and the title carries the count.
 */
export async function setFaviconDot(on: boolean): Promise<void> {
  const link = iconLink();
  if (!ownFavicon(link, window.location.origin)) return;
  if (!on) {
    if (link && original !== null) {
      link.href = original;
      link.removeAttribute("data-attention-dot");
    }
    original = null;
    return;
  }
  try {
    const image = await loadIcon("/icon.svg");
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 64;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(image, 0, 0, 64, 64);
    const fill = getComputedStyle(document.documentElement).getPropertyValue("--attention-solid").trim() || DOT_FALLBACK;
    ctx.beginPath();
    ctx.arc(47, 17, 14, 0, Math.PI * 2);
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.lineWidth = 4;
    ctx.strokeStyle = "#ffffff";
    ctx.stroke();
    const target = iconLink() ?? document.head.appendChild(Object.assign(document.createElement("link"), { rel: "icon" }));
    if (original === null) original = target.getAttribute("href") ?? "/icon.svg";
    target.type = "image/png";
    target.href = canvas.toDataURL("image/png");
    target.setAttribute("data-attention-dot", "");
  } catch {
    // No canvas or icon: the title and the badge still say it.
  }
}

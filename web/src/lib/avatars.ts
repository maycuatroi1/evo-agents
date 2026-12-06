import type { Agent } from "@/lib/agents";

export const COLOR = /^#[0-9a-f]{6}$/;
export const AVATAR_MAX_BYTES = 512 * 1024;
export const AVATAR_TYPES = ["image/png", "image/jpeg", "image/webp"] as const;

export function agentInitial(agent: Pick<Agent, "name" | "handle">): string {
  const letter = [...agent.name.trim()].find((char) => /[\p{L}\p{N}]/u.test(char)) ?? agent.handle.charAt(0);
  return letter.toLocaleUpperCase();
}

function channel(value: number): number {
  const c = value / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

function luminance(hex: string): number {
  const n = Number.parseInt(hex.slice(1), 16);
  return 0.2126 * channel((n >> 16) & 255) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255);
}

const WHITE = "#ffffff";
const INK = "#0e1116"; // the kit's fg in light

export function inkOn(color: string): string {
  if (!COLOR.test(color)) return WHITE;
  const ground = luminance(color);
  const onWhite = 1.05 / (ground + 0.05);
  const onInk = (ground + 0.05) / (luminance(INK) + 0.05);
  return onWhite >= onInk ? WHITE : INK;
}

export function avatarProblem(file: Pick<File, "type" | "size">): "type" | "size" | null {
  if (!(AVATAR_TYPES as readonly string[]).includes(file.type)) return "type";
  if (file.size > AVATAR_MAX_BYTES) return "size";
  return null;
}

export async function fileBase64(file: Blob): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  const CHUNK = 0x8000;
  for (let start = 0; start < bytes.length; start += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(start, start + CHUNK));
  }
  return btoa(binary);
}

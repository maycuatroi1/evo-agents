import { spawnSync } from "node:child_process";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import sharp from "sharp";

import { productImages } from "./product-images.mjs";

const webDir = fileURLToPath(new URL("..", import.meta.url));
const images = path.join(webDir, "..", "docs", "images");

const run = spawnSync("pnpm", ["exec", "playwright", "test", "--config", "e2e/demo/playwright.config.ts", ...process.argv.slice(2)], {
  cwd: webDir,
  stdio: "inherit",
});
if (run.status !== 0) process.exit(run.status ?? 1);

let before = 0;
let after = 0;
const names = readdirSync(images).filter((name) => name.endsWith(".png")).sort();
for (const name of names) {
  const file = path.join(images, name);
  const original = readFileSync(file);
  const packed = await sharp(original).png({ palette: true, quality: 90, effort: 10, dither: 0, compressionLevel: 9 }).toBuffer();
  const kept = packed.length < original.length ? packed : original;
  if (kept === packed) writeFileSync(file, packed);
  before += original.length;
  after += kept.length;
}
const kib = (bytes) => `${Math.round(bytes / 1024)} KiB`;
console.log(`screenshots: ${names.length} images in ${path.relative(process.cwd(), images) || "."}, ${kib(before)} compressed to ${kib(after)}`);
console.log(`product images: ${await productImages()} files in public/product`);

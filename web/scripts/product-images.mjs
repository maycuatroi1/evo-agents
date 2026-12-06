import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import sharp from "sharp";

const webDir = fileURLToPath(new URL("..", import.meta.url));
const shotsDir = path.join(webDir, "..", "docs", "images");
const outDir = path.join(webDir, "public", "product");
const manifestFile = path.join(webDir, "src", "components", "product", "images.json");

export const PAGES = { "kg-entities": 52, "project-plugins": 52, "agent-system": 52, "plan-run": 52 };
const SCHEMES = ["light", "dark"];
const SIDEBAR = 240; // the 1440 px shots' sidebar, cut off: the page shows the work, not the hub's navigation
const PHONE_HEIGHT = 600;

const MARK = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="6 6 36 36" width="44" height="44"><g fill="#09090b">
<path d="M38.5 24A14.5 14.5 0 1 0 34.78 33.7L28.94 31.63A9.4 9.4 0 1 1 35.91 22.55Z"/>
<path d="M13 20.75H38.13A14.5 14.5 0 0 1 38.5 24.35H13Z"/></g></svg>`;

const OG = { width: 1200, height: 630, margin: 71, panelTop: 100, background: "#f4f4f5", border: "#e4e4e7" };
const OG_SOURCE = { file: "kg-entities-1440-light.png", region: { left: 252, top: 52, width: 1176, height: 569 }, pad: 18 };

function png(image) {
  return image.png({ palette: true, quality: 90, effort: 10, dither: 0, compressionLevel: 9 }).toBuffer();
}

const sha256 = (buffer) => createHash("sha256").update(buffer).digest("hex");

async function ogImage(read) {
  const panelWidth = OG.width - 2 * OG.margin;
  const panelHeight = OG.height - OG.panelTop; // the panel runs off the bottom edge, as a window would
  const radius = 10;
  const shotHeight = panelHeight - OG_SOURCE.pad;
  const shot = await sharp({ create: { width: panelWidth, height: panelHeight, channels: 3, background: "#ffffff" } })
    .composite([
      {
        input: await sharp(read(OG_SOURCE.file)).extract(OG_SOURCE.region).resize(panelWidth, shotHeight, { fit: "fill" }).toBuffer(),
        left: 0,
        top: OG_SOURCE.pad,
      },
    ])
    .png()
    .toBuffer();
  const corners = `<svg xmlns="http://www.w3.org/2000/svg" width="${panelWidth}" height="${panelHeight}">
<rect width="${panelWidth}" height="${panelHeight + 2 * radius}" rx="${radius}" fill="#fff"/></svg>`;
  const edge = `<svg xmlns="http://www.w3.org/2000/svg" width="${panelWidth}" height="${panelHeight}">
<rect x="0.5" y="0.5" width="${panelWidth - 1}" height="${panelHeight + 2 * radius}" rx="${radius}" fill="none" stroke="${OG.border}"/></svg>`;
  const panel = await sharp(shot)
    .composite([
      { input: Buffer.from(corners), blend: "dest-in" },
      { input: Buffer.from(edge), blend: "over" },
    ])
    .png()
    .toBuffer();
  const mark = await sharp(Buffer.from(MARK)).png().toBuffer();
  return png(
    sharp({ create: { width: OG.width, height: OG.height, channels: 3, background: OG.background } }).composite([
      { input: mark, left: OG.margin, top: 32 },
      { input: panel, left: OG.margin, top: OG.panelTop },
    ]),
  );
}

export async function productImages() {
  mkdirSync(outDir, { recursive: true });
  const sources = {};
  const read = (name) => {
    const buffer = readFileSync(path.join(shotsDir, name));
    sources[name] = sha256(buffer);
    return buffer;
  };
  const outputs = {};
  const write = (name, buffer) => {
    writeFileSync(path.join(outDir, name), buffer);
    outputs[name] = sha256(buffer);
  };
  for (const [page, phoneTop] of Object.entries(PAGES)) {
    for (const scheme of SCHEMES) {
      const wide = sharp(read(`${page}-1440-${scheme}.png`)).extract({ left: SIDEBAR, top: 0, width: 1440 - SIDEBAR, height: 900 });
      write(`${page}-wide-${scheme}.png`, await png(wide));
      const phone = sharp(read(`${page}-375-${scheme}.png`)).extract({ left: 0, top: phoneTop, width: 375, height: PHONE_HEIGHT });
      write(`${page}-phone-${scheme}.png`, await png(phone));
    }
  }
  write("og.png", await ogImage(read));
  const sorted = (record) => Object.fromEntries(Object.entries(record).sort(([a], [b]) => a.localeCompare(b)));
  writeFileSync(manifestFile, `${JSON.stringify({ sources: sorted(sources), outputs: sorted(outputs) }, null, 2)}\n`);
  return Object.keys(outputs).length;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const count = await productImages();
  console.log(`product images: ${count} files in ${path.relative(process.cwd(), outDir) || "."}`);
}

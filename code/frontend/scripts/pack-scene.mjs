// Regenerate the checked-in web copies after changing source artwork.
// Optional one-off tool: npm exec --package=sharp@0.34.5 or install it in an isolated tools directory.
// node scripts/pack-scene.mjs [tools-directory]
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import path from "node:path";
const requireTool = createRequire(process.argv[2] ? path.resolve(process.argv[2], "package.json") : import.meta.url);
const sharp = requireTool("sharp");
const assets = fileURLToPath(new URL("../public/assets/", import.meta.url));

for (const name of ["qiyu-logo", "scene/tree", "scene/soil", "scene/root", "scene/root-network", "scene/archive-branch",
  "scene/archive-branch-warm", "scene/archive-leaf-macro", "scene/archive-sprigs"]) {
  const src = path.join(assets, name + ".png");
  const art = sharp(src);
  if (name === "qiyu-logo") art.resize(256, 256, {fit: "inside"});
  const encoded = await art.webp({quality: name === "qiyu-logo" ? 92 : 83, effort: 5, alphaQuality: 100})
    .toFile(path.join(assets, name + ".webp"));
  console.log(name, encoded.width, encoded.height, encoded.size);
}
await sharp(path.join(assets, "qiyu-logo.png")).resize(48, 48).webp({quality: 90}).toFile(path.join(assets, "icon.webp"));

import { copyFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const dist = join(here, "..", "node_modules", "bootstrap", "dist");
const target = join(here, "..", "..", "static", "vendor", "bootstrap");

mkdirSync(target, { recursive: true });
copyFileSync(join(dist, "css", "bootstrap.min.css"), join(target, "bootstrap.min.css"));
copyFileSync(join(dist, "js", "bootstrap.bundle.min.js"), join(target, "bootstrap.bundle.min.js"));
console.log(`Vendored Bootstrap into ${target}`);

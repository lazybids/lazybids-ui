import { copyFileSync, mkdirSync } from "node:fs";

const target = "lazybids_ui/static/vendor";
mkdirSync(target, { recursive: true });
const assets = {
  "htmx.js": "htmx.org/dist/htmx.min.js",
  "gridjs.js": "gridjs/dist/gridjs.umd.js",
  "niivue.js": "@niivue/niivue/dist/index.js",
  "tailwind.js": "@tailwindcss/browser/dist/index.global.js",
  "daisyui.css": "daisyui/daisyui.css",
};
for (const [file, source] of Object.entries(assets)) {
  copyFileSync("node_modules/" + source, target + "/" + file);
}

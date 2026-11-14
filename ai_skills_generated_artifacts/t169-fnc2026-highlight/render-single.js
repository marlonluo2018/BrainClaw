// Render both T169 slides into ONE pptxgen instance — no assemble-deck merge step,
// which is what produced the orphaned *_m1 parts and the broken notes ownership.
const path = require("path");
const fs = require("fs");
const pptxgen = require("pptxgenjs");
const html2pptx = require("../assistant_brain/skills/pptx-ibm/scripts/html2pptx.js");

const DIR = __dirname;
const HTML = path.join(DIR, "html");
const OUT = path.join(DIR, "FNC-China-2026-Learning-Highlight.pptx");

(async () => {
  const pres = new pptxgen();
  pres.defineLayout({ name: "EDGE", width: 10, height: 5.625 });
  pres.layout = "EDGE";

  const files = fs.readdirSync(HTML).filter(f => /^slide-.*\.html$/.test(f)).sort();
  console.log("rendering", files.length, "slide(s) into one presentation");

  for (const f of files) {
    const abs = path.join(HTML, f);
    await html2pptx(abs, pres);
    console.log("  + " + f);
  }

  await pres.writeFile({ fileName: OUT });
  const kb = (fs.statSync(OUT).size / 1024).toFixed(1);
  console.log("wrote", path.basename(OUT), kb + " KB");
})().catch(e => {
  console.error("FAILED:", e.message);
  process.exit(1);
});

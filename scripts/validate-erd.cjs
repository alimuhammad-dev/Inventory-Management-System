const fs = require("fs");
const md = fs.readFileSync("docs/erd.md", "utf8");
const fence = md.indexOf("```mermaid");
const start = md.indexOf("\n", fence) + 1;
const end = md.indexOf("```", start);
const block = md.slice(start, end);
const lines = block.split("\r\n".includes(block.slice(-2)) ? "\r\n" : "\n").filter((l) => l.trim());
let inEntity = false;
let entities = 0;
let rels = 0;
const errors = [];
const rel = /^\s*\w+ (\|\|--o\{|\}o--\|\||\|\|--\|\|)\s*\w+ : "[^"]*"$/;
for (const l of lines) {
  if (!inEntity) {
    if (/^\s*erDiagram\s*$/.test(l)) continue;
    if (/^\s*\w+ \{$/.test(l)) {
      inEntity = true;
      entities++;
      continue;
    }
    if (rel.test(l)) {
      rels++;
      continue;
    }
    errors.push("BAD LINE: " + l);
  } else {
    if (/^\s*\}$/.test(l)) {
      inEntity = false;
      continue;
    }
    if (!/^\s+(uuid|string|int|numeric|bool|timestamptz|jsonb) \w+( PK| FK| PK,FK| UK| UK-per-tenant)?( "[^"]*")?$/.test(l)) {
      errors.push("BAD ATTR: " + l);
    }
  }
}
console.log("entities:", entities, "| relationships:", rels, "| errors:", errors.length);
for (const e of errors) console.log(e);
const fs = require("fs");
const path = require("path");

const srcDir = path.join(__dirname, "src");
const distDir = path.join(__dirname, "dist");

const FORBIDDEN_PATTERNS = [
  { name: "localhost reference", regex: /localhost/i },
  { name: "loopback IPv4", regex: /127\.0\.0\.1/ },
  { name: "wildcard bind IP", regex: /0\.0\.0\.0/ },
  { name: "internal Redis URL", regex: /redis:\/\//i },
  { name: "internal Postgres URL", regex: /postgres(?:ql)?:\/\//i },
  { name: "internal API hostname", regex: /https?:\/\/api:8000/i },
  { name: "internal system prompt marker", regex: /INTERNAL_PROMPT_/ },
  { name: "hardcoded JWT secret marker", regex: /jwt_secret_key/i },
  { name: "placeholder secret leaked", regex: /change_me_/i },
];

fs.rmSync(distDir, { recursive: true, force: true });
fs.mkdirSync(distDir, { recursive: true });

const apiBaseUrl = process.env.WEB_API_BASE_URL || "";

for (const entry of fs.readdirSync(srcDir)) {
  const srcPath = path.join(srcDir, entry);
  const distPath = path.join(distDir, entry);
  if (!fs.statSync(srcPath).isFile()) continue;

  let content = fs.readFileSync(srcPath, "utf8");
  if (entry === "app.js") {
    content = content.replace("__API_BASE_URL__", apiBaseUrl);
  }
  fs.writeFileSync(distPath, content, "utf8");
}

// Security build gate: fail if production bundle leaks forbidden strings.
const skipGate = process.env.ALLOW_UNSAFE_BUNDLE === "true";
const violations = [];

for (const entry of fs.readdirSync(distDir)) {
  const fullPath = path.join(distDir, entry);
  if (!fs.statSync(fullPath).isFile()) continue;
  const content = fs.readFileSync(fullPath, "utf8");
  for (const rule of FORBIDDEN_PATTERNS) {
    if (rule.regex.test(content)) {
      violations.push(`${entry}: matched forbidden pattern '${rule.name}' (${rule.regex})`);
    }
  }
}

if (violations.length > 0) {
  console.error("Bundle security gate detected violations:");
  for (const v of violations) {
    console.error("  -", v);
  }
  if (!skipGate) {
    process.exit(1);
  }
  console.warn("Proceeding only because ALLOW_UNSAFE_BUNDLE=true (incident drill mode).");
} else {
  console.log("Web build succeeded and passed bundle security checks -> web/dist/");
}

import { execFileSync } from "node:child_process";
import {
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const frontend = fileURLToPath(new URL("../", import.meta.url));
const source = join(frontend, "src", "locales");
const npm = process.env.npm_execpath;
if (!npm) {
  throw new Error("Run the catalog check with npm run i18n:check.");
}

const temporary = mkdtempSync(join(tmpdir(), "schemessg-catalogs-"));
try {
  const locales = readdirSync(source, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name);
  for (const locale of locales) {
    const target = join(temporary, locale);
    mkdirSync(target);
    copyFileSync(
      join(source, locale, "messages.po"),
      join(target, "messages.po"),
    );
  }

  execFileSync(process.execPath, [npm, "run", "i18n:extract"], {
    cwd: frontend,
    env: {
      ...process.env,
      SCHEMESSG_CATALOG_CHECK_PATH: join(temporary, "{locale}", "messages"),
    },
    stdio: "inherit",
  });

  const changed = locales.filter((locale) => {
    const original = readFileSync(join(source, locale, "messages.po"));
    const extracted = readFileSync(join(temporary, locale, "messages.po"));
    return !original.equals(extracted);
  });
  if (changed.length) {
    console.error(
      `Stale Lingui catalogs for ${changed.join(", ")}. Run npm run i18n:extract.`,
    );
    process.exitCode = 1;
  }
} finally {
  rmSync(temporary, { recursive: true, force: true });
}

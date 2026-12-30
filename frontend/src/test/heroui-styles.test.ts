import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const src = path.resolve(__dirname, "..");
const styles = path.resolve(src, "../node_modules/@heroui/styles/dist/components");
const globals = readFileSync(path.join(src, "globals.css"), "utf8");

/** Every value imported from HeroUI, such as "TextField". Types and hooks have no styles. */
function heroUiImports() {
  const names = new Set<string>();
  for (const file of readdirSync(src, { recursive: true, encoding: "utf8" })) {
    if (!/\.tsx?$/.test(file) || /\.test\./.test(file)) continue;
    const source = readFileSync(path.join(src, file), "utf8");
    for (const [, list] of source.matchAll(/import\s+\{([^}]*)\}\s+from\s+"@heroui\/react"/g)) {
      for (const name of list.split(",").map((item) => item.trim().split(" as ")[0])) {
        if (/^[A-Z]/.test(name)) names.add(name);
      }
    }
  }
  return [...names];
}

/** "ScrollShadow" is scroll-shadow.css, but "TextField" is textfield.css. */
const stylesheetOf = (name: string) =>
  [name.replace(/(?<=[a-z])(?=[A-Z])/g, "-"), name]
    .map((file) => `${file.toLowerCase()}.css`)
    .find((file) => existsSync(path.join(styles, file)));

describe("HeroUI styles", () => {
  it("are loaded for every component we use", () => {
    const needed = heroUiImports().flatMap((name) => stylesheetOf(name) ?? []);

    expect(needed).toContain("textfield.css");
    expect(needed.filter((file) => !globals.includes(`"@heroui/styles/components/${file}"`))).toEqual([]);
  });
});

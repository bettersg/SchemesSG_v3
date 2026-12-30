import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const src = path.resolve(__dirname, "..");
const heroUi = path.resolve(src, "../node_modules/@heroui");
const components = path.join(heroUi, "react/dist/components");
const globals = readFileSync(path.join(src, "globals.css"), "utf8");

/** Imported by another component to read its context, never to render it. */
const CONTEXT_ONLY = new Set(["button-group", "combo-box"]);

/** Every component imported from HeroUI, such as "TextField". Types and hooks have no styles. */
function usedComponents() {
  const names = new Set<string>();
  for (const file of readdirSync(src, { recursive: true, encoding: "utf8" })) {
    if (!/\.tsx?$/.test(file) || /\.test\./.test(file)) continue;
    const source = readFileSync(path.join(src, file), "utf8");
    for (const [, list] of source.matchAll(/import\s+\{([^}]*)\}\s+from\s+["']@heroui\/react["']/g)) {
      for (const name of list.split(",").map((item) => item.trim().split(" as ")[0])) {
        if (/^[A-Z]/.test(name)) names.add(name);
      }
    }
  }
  return names;
}

/** "ScrollShadow" lives in scroll-shadow, but "TextField" in textfield. */
const folderOf = (name: string) =>
  [name.replace(/(?<=[a-z])(?=[A-Z])/g, "-"), name]
    .map((folder) => folder.toLowerCase())
    .find((folder) => existsSync(path.join(components, folder)));

/** A component's folder and those of the parts it renders: a dropdown has menu items. */
function withParts(folder: string, found = new Set<string>()): Set<string> {
  if (found.has(folder) || CONTEXT_ONLY.has(folder)) return found;
  found.add(folder);
  const source = readdirSync(path.join(components, folder))
    .filter((file) => file.endsWith(".js"))
    .map((file) => readFileSync(path.join(components, folder, file), "utf8"))
    .join("\n");
  for (const [, part] of source.matchAll(/from\s*["']\.\.\/([\w-]+)/g)) {
    if (existsSync(path.join(components, part))) withParts(part, found);
  }
  return found;
}

/** The stylesheets `names` need that globals.css does not load. */
const missingFor = (names: Iterable<string>) =>
  [...new Set([...names].flatMap((name) => folderOf(name) ?? []).flatMap((folder) => [...withParts(folder)]))]
    .map((folder) => `${folder}.css`)
    .filter((file) => existsSync(path.join(heroUi, "styles/dist/components", file)))
    .filter((file) => !globals.split("\n").some((line) => line.startsWith(`@import "@heroui/styles/components/${file}"`)));

describe("HeroUI styles", () => {
  it("are loaded for every component we use, and for the parts it renders", () => {
    expect(usedComponents()).toContain("Dropdown");
    expect([...withParts("dropdown")]).toContain("menu-item");
    expect(missingFor(usedComponents())).toEqual([]);
  });

  it("are reported when a new component needs them", () => {
    expect(missingFor(["ListBox"])).toEqual(["list-box.css", "list-box-item.css", "list-box-section.css"]);
  });
});

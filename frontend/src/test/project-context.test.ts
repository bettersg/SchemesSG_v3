import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";

it.each(["DESIGN.md", "PRODUCT.md"])(
  "keeps %s available as project context for Impeccable",
  (filename) => {
    const contents = readFileSync(resolve(process.cwd(), "..", filename), "utf8");
    expect(contents.trim()).not.toBe("");
  },
);

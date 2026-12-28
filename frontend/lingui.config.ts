import { defineConfig } from "@lingui/cli";
import { formatter } from "@lingui/format-po";

export default defineConfig({
  sourceLocale: "en",
  locales: ["en", "zh", "ta", "ms"],
  fallbackLocales: {
    default: "en",
  },
  catalogs: [
    {
      path: process.env.SCHEMESSG_CATALOG_CHECK_PATH ?? "<rootDir>/src/locales/{locale}/messages",
      include: ["src"],
      exclude: ["**/*.test.*", "src/test/**"],
    },
  ],
  compileNamespace: "ts",
  format: formatter({ lineNumbers: false }),
});

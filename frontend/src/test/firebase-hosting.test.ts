import { expect, it } from "vitest";
import firebaseConfig from "../../firebase.json";

it("applies noindex to every path on the staging Hosting target", () => {
  const staging = firebaseConfig.hosting.find(
    ({ target }) => target === "staging",
  );

  expect(staging?.headers).toContainEqual({
    source: "**",
    headers: [{ key: "X-Robots-Tag", value: "noindex" }],
  });
});

it("keeps the sitewide indexing restriction out of production Hosting", () => {
  const production = firebaseConfig.hosting.find(
    ({ target }) => target === "prod",
  );
  const sitewideNoindexHeaders = production?.headers
    .filter(({ source }) => source === "**" || source === "/**")
    .flatMap(({ headers }) => headers)
    .filter(
      ({ key, value }) =>
        key.toLowerCase() === "x-robots-tag" && /\bnoindex\b/i.test(value),
    );

  expect(sitewideNoindexHeaders).toEqual([]);
});

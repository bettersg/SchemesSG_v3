import { Trans } from "@lingui/react/macro";

export function OpensInNewTab() {
  return (
    <span className="sr-only">
      {" "}
      <Trans comment="Read out after a link that opens a new tab">(opens in a new tab)</Trans>
    </span>
  );
}

# Filling the Slack forms with DeskDive

Everything here was learned on the Slack desktop app, full screen on the primary display. Coordinates are
`source_normalized` points from a 756 × 491 observe of monitor 1. Treat them as first guesses; always observe
before acting.

## DeskDive habits

- Observe with `monitor_id` set to the Slack display. Without it you get a thin strip spanning every monitor.
- After any act that changes the screen, observe again before the next act, or DeskDive refuses with
  `stale_context`. A 189 × 123 observe is enough to refresh.
- A workflow stops with "Screen changed outside the target region" when a click changes focus or layout, often on
  empty fields. Observe, check what ran, and send the rest.
- Workflow limits: 12 steps, 2,000 ms of waits in total, 1,000 ms per wait, 256 typed characters. DeskDive
  blocks repeated identical keys (Tab × n).
- Paste long text: `jq -j '.fields.<field>' $SSG_WORK/proposals/<id>.json | pbcopy`, then click the box,
  Cmd+A, Cmd+V. Don't run `pbcopy` in parallel with a paste. The Description box takes `llm_description`.

## Per card

1. Run `$S/next.sh <previousId|-> <entryId>`. It prints the fields to change (`diff`), the category chips to
   add or remove (`cats`) and the proposal's contact fields, then jumps Slack to the card.
2. Observe, then click **Review & Approve** (new) or **Approve Update** (update) and wait about 2 s. The form
   opens with the name field focused.
3. Top of the form: Name (y ≈ 0.383), Scheme URL (0.454), Agency (0.527), Logo/Image URL (0.599). Replace each
   with click, Cmd+A, type.
4. Click **Preview Image** (0.426, 0.646), then move the pointer away and wait about 2 s. A blank area means it is
   still loading. Don't submit until the logo shows.
5. Scroll down (−12 to −20) to Address, Phone, Email and Planning Area. Fill the address last: the box resizes.
6. Categories: fill the lowest box first, because chips resize the boxes above. To add, click empty space in the
   box, type a unique prefix, press Return. You can chain prefix, Return, prefix, Return. To remove, click the
   chip's ×, last chip first. Clicking a ticked option does not untick it. Close the dropdown by clicking a
   section label.
7. Scroll to the bottom with two −20 scrolls. Description (0.496, 0.409), Eligibility (0.496, 0.542) and How to
   Apply (0.496, 0.676) take pasted text. Observe after each paste.
8. Click **Approve & Add** (0.603, 0.774). Then run `next.sh <thisId> <nextId>`; its first line must say
   `approved`.

**Reject** or **Reject Update** on the card rejects at once. Click it only for entries the reviewer named, then
check with `status.py`.

## Never

- Escape inside the form: it asks to discard and can close it.
- Cmd+A then Backspace, or Cmd+Backspace, inside a category box: both delete chips. To clear stray search text,
  click outside the box.

## When the logo preview fails

"Image preview failed" means Slack's image fetcher couldn't download the URL, even if it opens fine on your
machine. Some NGO sites block it. Try in this order:

1. Another size of the same file (WordPress `-768x87` style variants), or the agency's logo from
   `img_lookup.py`.
2. The official file through the images.weserv.nl proxy: `https://images.weserv.nl/?url=<host/path>`.
3. A copy on a public host: Wikimedia (pick a thumbnail width that previews), or a directory such as DeeDa.

Report every substitute host to the reviewer. If nothing previews, keep the official URL and flag it. A failed
preview has once closed the form; reopen it from the card and re-enter the fields.

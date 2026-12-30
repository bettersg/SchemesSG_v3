# Clean up

Sync first (`sync.md`), with `effort` and `last_feedback` filled in, so you judge current facts. About every two weeks is enough.

Nothing gets deleted. Finished work stays in the Shipped tab, and closed feedback keeps its row, because both are the record of what people asked for and what was done.

## What to work on first

The `review` part of the script's output lists the first four:

| Check | Suggest |
|---|---|
| `do_first`: more than five open issues | Which ones don't really risk harm, and a new rating |
| `large_unassigned`: Large, nobody assigned | A first useful slice, or leaving it until someone is free |
| `stale_later`: Later, over six months old, no feedback in that time | Closing it on GitHub as not planned |
| `stale_issues`: open on GitHub, not on the page, no activity for six months | Adding it to the page if users would notice it. Otherwise asking whether it's still wanted, since engineering work belongs on GitHub rather than the page. Close it only if the user or its assignee says so, with thanks and an invitation to reopen |
| Two rows for the same problem | Keeping one, moving the feedback to it, and closing the other as a duplicate |
| Why it matters is out of date or wrong | New wording, from the latest feedback |

## Feedback Hub

Query the Feedback rows and look for:

| Check | Suggest |
|---|---|
| New for more than two weeks | Who should reply, or what decision is needed |
| Triaged with no Issue | An issue to link. For a partnership or a question to answer, a Task in the Tasks database instead, with its assignee. Not planned if nobody will act on it |
| Linked to a Done issue but still open | Done. Do this without asking, as in a sync |
| The same point from the same person twice | Keeping the clearer row and marking the other Not planned |
| Personal details in any field | Rewriting it. Raise this first |
| Last website import over two weeks ago | Running an import |
| Top themes text no longer matches the feedback | New wording. Update its counts and date at the same time |

## Then

Fix facts straight away, and put every judgement in one numbered list with your suggestion, so the user can answer "yes to all" or pick numbers. Put GitHub actions, such as closing an issue, in their own numbered list that needs numbers, as in `sync.md`. Keep it to the ten that matter most, and say how many you left for next time.

# LinkedIn comment sweep

The sweep drafts comments on recent LinkedIn posts for Jim to approve. It is not code in this repository: it is a claude.ai scheduled task, and its instructions live only in that task. This page records what it does, where it gets posts, and what to do when it fails. The search phrases, the watchlist of authors and the drafting rules stay in the task, because this repository is public.

## Where it runs

| | |
|---|---|
| Task | "Daily LinkedIn comment sweep", in the claude.ai Project "Linkedin Writing" |
| Schedule | daily at 6:11 AM Central time |
| Model | Sonnet 5.5 |
| Post sources | the Apify connector in claude.ai: Actor `harvestapi/linkedin-post-search` (keyword lane) and Actor `harvestapi/linkedin-profile-posts` (watchlist lane) |
| Output | the run's reply: a table of up to 10 drafted comments, each with its post id (`urn:li:activity:…`) |
| Posting | none. Nothing is posted or queued without Jim's approval in the reply. |

## What one run does

Approved by Jim on Dec 17 2026, after a test showed the old rule left 3 drafts a day.

1. **Keyword lane.** One Apify LinkedIn Post Search run with the task's 8 search phrases: posts from the past 72 hours, at most 10 per phrase (80 posts), spend capped at $0.20 where the Actor allows it.
2. **Watchlist lane.** One Apify LinkedIn Profile Posts run over the task's watchlist of LinkedIn authors (the people tech hiring managers read on enterprise AI and enterprise systems): posts from the past 24 hours, at most 3 per author. The task starts with 15 authors; Jim picks them.
3. **Rank, not floor.** Both lanes feed one list. The run drops posts under 300 characters, posts not in English, posts with fewer than 3 likes (watchlist posts are exempt from the like rule), and posts on its done list. It scores each remaining post as likes divided by (hours old + 2) and keeps the top 10. A fixed like floor does not work: posts under a day old have not had time to collect likes.
4. It drafts a comment for each of the 10 and replies with the table.

It checks an unfinished Apify run at most 4 times, then reads its results once. It never starts a second run per lane, never uses another Apify Actor or source, and never touches the Apify plan or account.

**Discovery (weekly).** Once a week the keyword lane also runs over the past 7 days and lists authors with a post of 50 or more likes who are not on the watchlist. Jim approves which to add. Nobody is added without his yes.

## Why the rule changed (test of Dec 17 2026)

A 48-post result from the keyword lane, newest first over 24 hours, showed that the like floor decides almost everything:

| Like floor | Posts left of 48 |
|---|---|
| 15 | 3 |
| 10 | 3 |
| 8 | 6 |
| 5 | 13 |
| 3 | 24 |

Every post was already over 300 characters. One of the three posts that passed the old 15-like floor was not in English. The keyword lane also returned mostly authors Jim's audience does not read, which is why the watchlist lane exists.

## When it fails

On the first Apify error (sign-in, credit, usage limit, failed or timed-out run) in either lane the run stops: no retry, no other source, no push notification. Its reply is two lines starting "Apify failed," and naming the error. A failure therefore looks like that reply, never like an empty table.

## Cost

Apify's free plan gives $5 of use a month with no card. Both Actors are priced per post at $0.002 on the free tier. Measured Dec 17 2026: a 48-post keyword run cost $0.098.

| Part | Estimate a month |
|---|---|
| Keyword lane, daily | about $3 |
| Watchlist lane, 15 authors, daily | about $1.50 to $2 |
| Weekly discovery | under $1 |
| Total | about $5.50 to $6, slightly over the free credit |

If the credit runs out the run stops with the Apify error above. Check the usage page in Apify after the first week. The cheapest paid plan is $19 a month and needs Jim's yes; a shorter watchlist or 5 phrases instead of 8 keeps the free plan.

## Why not Taplio

Until the switch on Dec 17 2026 the sweep searched with Taplio's `search_inspiration`. Taplio's free plan allows 50 calls in total, not per day, and all 50 were used before the sweep's first run on Dec 4 2026, so no run ever drafted anything. The replacements compared on Dec 17 2026:

| Option | Searches recent posts | LinkedIn terms | Cost | Result |
|---|---|---|---|---|
| Apify LinkedIn Post Search | yes: keyword, newest first, past day or week, by named people with a keyword | a scraper of public posts; the terms risk is Apify's, Jim's account is never used | free credit covers about 80 posts a day | chosen |
| Exa search | partly: can limit to linkedin.com and a date range, no post or author search | no issue | $10 free credit a month | runner-up |
| LinkedIn digest emails in Gmail | no: about 4 emails in 9 days, posts 6 to 16 days old | no issue | free | extra source at most |
| Unipile, Crispy, LinkMCP | yes (Crispy, LinkMCP) | automate Jim's own logged-in account, so his account is at risk | $39 to €49 a month | rejected |
| Zernio, Typefully, Ordinal | no: they publish, they cannot search other people's posts | no issue | n/a | rejected |

## Changing or stopping it

- **Pause:** open the task in claude.ai and pause it. Nothing else depends on it.
- **Change the searches, the watchlist or the cap:** edit the task's instructions; keep the stop-at-first-error rule and the one-run-per-lane limit.
- **The Apify connector:** it is added in claude.ai (+ → Plugins → Add or manage plugins) and must stay switched on for the task (task edit dialog → Advanced settings → Connectors).

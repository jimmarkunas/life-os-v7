# LinkedIn comment sweep

The sweep drafts comments on recent LinkedIn posts for Jim to approve. It is not code in this repository: it is a claude.ai scheduled task, and its instructions live only in that task. This page records what it does, where it gets posts, and what to do when it fails. The search phrases and the drafting rules stay in the task, because this repository is public.

## Where it runs

| | |
|---|---|
| Task | "Daily LinkedIn comment sweep", in the claude.ai Project "Linkedin Writing" |
| Schedule | daily at 6:11 AM Central time |
| Model | Sonnet 5.5 |
| Post source | the Apify connector in claude.ai, Actor `harvestapi/linkedin-post-search` |
| Output | the run's reply: a table of up to 10 drafted comments, each with its post id (`urn:li:activity:…`) |
| Posting | none. Nothing is posted or queued without Jim's approval in the reply. |

## What one run does

1. One Apify LinkedIn Post Search run with the task's 8 search phrases: newest first, posts from the past 24 hours, at most 10 per phrase (80 posts), spend capped at $0.20 where the Actor allows it. It checks an unfinished run at most 4 times, then reads its results once.
2. It drops posts with fewer than 15 likes or under 300 characters, and posts already on its done list.
3. It drafts up to 10 comments and replies with the table.

It never starts a second Apify run, never uses another Apify Actor or source, and never touches the Apify plan or account.

## When it fails

On the first Apify error (sign-in, credit, usage limit, failed or timed-out run) the run stops: no retry, no other source, no push notification. Its reply is two lines starting "Apify failed," and naming the error. A failure therefore looks like that reply, never like an empty table.

## Cost

Apify's free plan gives $5 of use a month with no card. The Actor's listed price is $1.50 to $2 per 1,000 posts, so 80 posts a day is about $3.60 to $4.80 a month: close to the free credit. If the credit runs out the run stops with the Apify error above. Check the usage page in Apify after the first week; the cheapest paid plan is $19 a month and needs Jim's yes.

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
- **Change the searches or the cap:** edit the task's instructions; keep the stop-at-first-error rule and the one-run limit.
- **The Apify connector:** it is added in claude.ai (+ → Plugins → Add or manage plugins) and must stay switched on for the task (task edit dialog → Advanced settings → Connectors).

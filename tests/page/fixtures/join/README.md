# What the join checks need beside themselves

`../../join.test.mjs` holds the checks; without a number it lists them.

## The scripted server

```sh
OA_JOIN=<name> tests/page/fixtures/join/server.sh start     # container fa-<name>-agent; restart after a merge
OA_JOIN=<name> OA_STATE=<state.json> node tests/page/join.test.mjs <number>
OA_JOIN=<name> tests/page/fixtures/join/server.sh stop
```

Add it once in the account, AI > Add Agent, with `http://fa-<name>-agent:6070`. Their app takes no second agent with
a name or an id it already has, so it is called "49 Pilot (scripted)". Check 4c removes it, adds it anew with capitals
in the address, and at the end once more in small letters; if it was cut off in between, add the agent again.
The account also needs a dashboard made from the app "Fund overview". One check at a time, one browser at a time.

## Scripts

Each `*.json` is a script of the scripted model (`server/model/scripted.py` holds the format). The check fills in
what only the account knows and writes the result to `playing.json`, which the server reads for every question
anew. That file stays out of git, and so does `record-16.json`, the frames of the last run of check 16
(`join.test.mjs 16r` judges them again).

`burst.json` is the script of check 16c: two cards, then the whole text at once.

| In a script | Becomes |
|---|---|
| `{{dashboard}}` | the id of the open dashboard |
| `{{tab:Risk}}` | the id of its tab "Risk" |
| `{{widget:Risk/Limits}}` | the uuid of the widget "Limits" on that tab |
| `{{anything else}}` | what the check hands over under that name |

## The checks with the real model

11c, 12, 16 and 16b ask `http://our-agent:6070`, which has to be in the account too. Each costs a real answer.

| Setting | Means |
|---|---|
| `OA_REAL_MS` | how long such an answer may take, in ms (110000) |
| `OA_PAGE=own` | with the page of this worktree, not the one that the shared server hands out |

16 asks for text alone, 16b also for a chart and a table, 16c is the same with the scripted model. What they hold:
the text begins to show within two frames and is all seen within 1.2 s, it is never away or there twice, nothing moves
by more than 1 px where their message takes the place of ours, the list glides by at most 52 px in a frame, and the
place of a card stands empty for at most 1.5 s.

`change.mjs` measures that change in the page, for these checks and for `../../live.test.mjs`; its head says how.
`answers.json` adapts two recorded answers to invented prices and companies while retaining the server events:
one has its cards within the text, the other has its cards before it. Live's check 22 plays them.

## A firm's theme

`firm.css` is the made-up firm's theme of checks 14, 14b and 14c. They add its address to `/config.js` on the way
to their own browser; the app then loads it by itself. With the real setting: start `web` with `firm.yml` as one
more compose file (`OA_FIRM_CSS` is the absolute path of `firm.css`) and run the check with `OA_FIRM=real`.

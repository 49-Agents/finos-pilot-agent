# The demo fund: Harbor Lane Capital

A small long/short equity fund of 35 positions, served to FINOS Workspace over their data backend
protocol. **Everything in the default pack is invented:** the fund, companies, positions, prices, exchange
rates, reporting days, news and filings.

## Three data connections

One process, three addresses. They are connected separately, so a hard question needs rows from more
than one of them.

| Address | Widgets |
| --- | --- |
| `/portfolio` | fund summary, positions, sector exposure (table and chart), value over time, daily P&L, trades, limits, holdings calendar, holdings news, about this data |
| `/market` | quotes, price history, relative performance, earnings calendar, news, exchange rates |
| `/research` | risk figures per name, filings, filing text, analyst notes, a risk report (PDF) |

`/portfolio` offers the dashboard **Fund overview** (tabs Overview, Positions, Risk, Calendar and
news), `/research` offers **Research desk**. An app can only place widgets of its own connection, which
is why the portfolio has a calendar and news of its own holdings.

On the Research desk one company, chosen at the top of any widget, drives the whole page. The two lists
(risk by name, filings) keep all their rows and mark the chosen company, so that it is seen among the
others and no widget shrinks to one line; the note and the filing text are about that company alone. The
weekly risk note is about the fund.

A layout reaches a dashboard only when the dashboard is made from the app. After a change to a layout or to
a widget's options, make the dashboards anew. The Agent Kit version that knows the options has to be
approved first: Workspace drops the ones it does not know, and the dashboard keeps what was left.

While the dashboard area is narrower than 768 px, Workspace puts all widgets below each other, and it
**saves** that layout. A dashboard opened once in such a window (for example 1500 px wide with the chat
docked) stays stacked in a wide one. For a film, open it only in a window that leaves the dashboard more
room than that (1680 px with the chat docked), or make it anew.

## Running it

With Workspace: `--profile demo` ([install/README.md](../install/README.md)). Alone, with the image of
their backend:

```sh
docker run --rm -p 127.0.0.1:5050:5050 -v "$PWD/demo":/demo:ro --entrypoint python \
  finos/workspace-backend:latest -m uvicorn --app-dir /demo app:app --host 0.0.0.0 --port 5050
```

| Variable | Default | |
| --- | --- | --- |
| `DEMO_PACK` | `demo/packs/invented` | the data folder to serve |
| `WIDGET_TYPES` | `kit` | `kit` uses the agent-kit plugin's table, chart and figure types; `builtin` serves the same rows as HTML and Markdown, for a Workspace without the plugin |
| `DEMO_ROLL` | `0` | `1` moves every date by whole weekdays so that the pack's "today" is today |

`DEMO_ROLL=1` is for showing the demo (a film, a sales call). Prices and events are then **dated
wrongly**, and the text inside filings keeps its original dates. The "About this data" widget says
which mode is running.

## The pictures of the apps

`pictures/` holds one picture of each app, dark and light, for Workspace's list of apps. They show the
invented pack. After a change of the dashboards or the pack, take them again from the running app.

## The pack

The backend reads only the folder named by `DEMO_PACK`, so changing the data changes no code. All
files are plain CSV, JSON and Markdown. Money is in the pack's currency; dates are `YYYY-MM-DD`;
prices are split-adjusted closes.

| File | Contents |
| --- | --- |
| `meta.json` | `format`, `fund`, `kind`, `as_of` (the pack's today), `last_close`, `currency`, `benchmark`, `sources` |
| `securities.csv` | `ticker, name, sector, industry, currency` |
| `prices.csv` | `date, ticker, close, volume` (includes the benchmark) |
| `positions.csv` | `ticker, quantity` (negative is short), `average_price, opened` |
| `trades.csv` | `id, date, ticker, action, quantity, price` |
| `pnl.csv` | `date, ticker, pnl`: each day's profit or loss by name, this year |
| `nav.csv` | `date, nav, pnl`: the fund's value |
| `risk.csv` | per ticker: volatility, beta, 95% one-day VaR (share and money), drawdown, returns, average volume, days to liquidate. Shares are fractions (0.25 is 25%) |
| `limits.json` | `id, name, measure, max` (and `min` where there is a floor), as fractions of the fund's value |
| `earnings.csv` | `date, ticker, when, status, source_url` |
| `news.json` | `date, time, ticker, title, excerpt, body, url, source` |
| `filings/index.csv` | `id, ticker, form, filed, title, file, url`; the texts are the `.md` files beside it |
| `notes.json` | `ticker, date, conviction, position, thesis, watch` |
| `fx.csv` | `date` and units per US dollar for EUR, GBP, JPY, CHF |

## Making a pack again

```sh
python3 demo/make_pack.py --seed 49 --as-of 2026-10-26 --out demo/packs/invented
python3 demo/make_pack.py --tiny --out /tmp/tiny
```

## The five questions with known answers

`demo/truth/*.json`, computed from the pack's files by `make_truth.py`, apart from the backend's code.
Each file has the question, the widgets it needs, the answer as data and one sentence saying it. Use
them to judge the agent and to rehearse a demonstration. The fifth ("What's our tech exposure?") has
two readings on purpose, a sector alone or with the internet platforms: a good reply answers with one, says
which, and gives the other's figures. After changing the pack:

```sh
python3 demo/make_truth.py            # --pack and --out for another pack; --roll with DEMO_ROLL
```

## Test

`demo/test/check.sh` runs the pack and widget checks over loopback in one networkless test container.

`demo/test/check.sh --networked` starts the backend (the invented pack in both widget modes, the tiny and the made-up
pack in its place, and the moved dates), fetches every widget and dashboard from a second container,
holds the plugin widgets' definitions against the plugin's own schemas and works the five answers out
again from the fetched rows. Its containers publish no port and are removed at the end.

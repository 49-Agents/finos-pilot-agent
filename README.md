# 49 Pilot

An agent for [FINOS Workspace](https://github.com/finos-labs/finos-workspace) that answers from your own data and shows you where each
figure stands. Its chat floats over every page, and it can take you across dashboards and tabs, point at the widget
it is talking about and, once you agree, change a dashboard for you.

It runs beside Workspace. None of Workspace's files is changed, and removing it puts everything back.

![49 Pilot has opened the Risk tab, lit up the limits and points at the worst breach](docs/media/pointing-at-a-limit.png)

https://github.com/user-attachments/assets/346494cf-03da-4556-ae3a-489f3b3b1f0d

## What it does

- **Answers across sources.** It reads the widgets of every connection you have, also those on tabs that are not
  open, joins them with SQL and calculates with the result.
- **Shows its sources.** Each part of an answer names the widgets it came from. Click one: the page goes there and
  lights the widget.
- **Checks its figures.** The figures of an answer are compared with the data that was read. One that is not there
  goes back to the model to be corrected, and is marked if it stays.
- **Leads you.** "Take me to the limits we broke" opens the dashboard and the tab, moves a pointer to the widget and
  dims the rest.
- **Asks before it changes anything.** Pinning a table, adding a tab, making a dashboard, filling in a form: a card
  says what will happen, and nothing happens until you press "Do it".
- **Gives tours.** Step by step through your own screen: how to add the agent, what a dashboard shows, the first day.
- **Reads files.** PDFs and tables you attach to the chat.
- **Works while you do.** Close the chat and go on; a small pill shows what the agent is doing and when the answer is there.

## Try it

You need a running FINOS Workspace (checked with 0.1.0), Docker Compose 2.24.4 or newer, and a key for a model. A
sample fund, Harbor Lane Capital, comes with it.

```sh
export OA_DIR=/path/to/this/repository
cp "$OA_DIR/install/env.example" "$OA_DIR/install/agent.env"
chmod 600 "$OA_DIR/install/agent.env"      # then open it: set MODEL and its key

# from your Workspace folder
docker compose --env-file "$OA_DIR/install/agent.env" \
  -f docker-compose.yml -f docker-compose.hub.yml -f "$OA_DIR/install/agent.compose.yml" \
  --profile demo up -d
"$OA_DIR/install/check.sh"
```

`check.sh` says what works and what is left to do, with the commands written out: approve the plugin, add the agent in
Workspace, connect the sample data. The [install guide](install/README.md) explains each step, also for a Workspace
built from source or behind your own proxy.

Then ask:

- *Which of our positions report results this week, how big is each as a share of the fund, and is any of them over a limit?*
- *Pin this table to a new tab called Earnings week.*
- *Which of our limits are broken? Take me to them.*

**Models:** Anthropic's, and any server that speaks the OpenAI API, your own included. **Accounts:** in Workspace 0.1.0
only accounts of type Admin or Developer can add an agent.

## How it works

```mermaid
flowchart LR
  You --- App[FINOS Workspace in the browser]
  App -- question, widget data --> Server[49 Pilot server]
  Server -- answer, commands to the page --> App
  Server <--> Model[The model you chose]
  App <--> Data[Your connections]
  Script[Page script] -. floating chat, pointer, tours .- App
```

A small proxy adds one script tag to Workspace's page. The script draws the floating chat, the pointer, the tours and
the question cards. The server is an ordinary Workspace agent: Workspace sends it the question, and it asks Workspace
for data and tools with the rights of the person who asked. Its commands to the page travel in the answer's own stream.

| Folder | What is in it |
| --- | --- |
| [`server/`](server) | the agent: model loop, data engine, tools, checks |
| [`page/`](page/README.md) | the script on Workspace's page |
| [`plugin/`](plugin/README.md) | Agent Kit, a Workspace plugin for tables, charts and figures |
| [`demo/`](demo/README.md) | the sample fund and its three data connections |
| [`install/`](install/README.md) | compose file, settings, guide and checks |
| [`docs/contracts/`](docs/contracts) | how [server](docs/contracts/agent-server.md) and [page](docs/contracts/screen-protocol.md) talk to each other |

## Your data

- The question, the conversation and the data an answer needs go to the model service you set, and to no other.
- The key stays in the server's settings. The page and Workspace never see it.
- The agent sees what the person who asks may see. Chats of different people are kept apart.
- Fetching pages from the web is off until you switch it on.
- There is no telemetry.

## Tests

The server's tests need no network, no key and no Workspace:

```sh
docker run --rm --network none -v "$PWD":/w:ro -w /w --entrypoint python \
  -e PYTHONDONTWRITEBYTECODE=1 finos/workspace-backend:latest -m unittest discover -s tests/server
```

The [page's checks](tests/page/README.md) open a real browser on a running Workspace. The [demo](demo/README.md) and the
[install](install/README.md#tests) have their own.

## License

Copyright 2026 49 Agents. Licensed under the [Apache License 2.0](LICENSE). The bundled PDF reader,
[pypdf](server/vendor/README.md), keeps its own BSD-3-Clause license.

---

Made by [49 Agents](https://49agents.com). We set it up for funds, with their data and their rules.

# Installing 49 Pilot beside FINOS Workspace

49 Pilot is an agent for FINOS Workspace. It answers questions from the data you have connected, shows
where each figure comes from, and can lead you through the app, in a chat that floats over every page.

It is installed with one compose file, used next to Workspace's own. None of Workspace's files is
changed, and removing it puts everything back.

| Service | What it is |
| --- | --- |
| `our-page` | nginx in front of Workspace's web container. It serves the agent's page script under `/our-agent/`, adds one script tag to the app's page and passes everything else through. It takes over port 3000. |
| `our-agent` | The agent's server. No published port: Workspace reaches it inside the compose network. |
| `our-demo` | Sample data for Harbor Lane Capital, a made-up fund ([demo/README.md](../demo/README.md)). Starts only with `--profile demo`. |

They are all named `our-…`, because compose merges services of the same name, and Workspace already has
one called `agent`. The install check, `install/check.sh`
([step 3](#3-add-the-plugin-the-agent-and-the-data)), fails if a compose file of yours has a service of its
own under one of these names. Workspace's `WL_STYLESHEET` setting is not used: it stays free for your own
theme.

**You need** a running FINOS Workspace started from its compose files (the agent was checked with version
0.1.0), Docker Compose 2.24.4 or newer, and a key for a model. This repository's folders must be readable
by everyone on the host (the normal result of `git clone`), because the containers do not run as you.

## 1. Settings

```sh
export OA_DIR=/path/to/this/repository
cp "$OA_DIR/install/env.example" "$OA_DIR/install/agent.env"
chmod 600 "$OA_DIR/install/agent.env"
```

Open `agent.env` and set `MODEL` and its key. Every command below expects `OA_DIR` to be set.
`PACE_SECONDS` controls the maximum delay of a piece of a streamed answer (0 to 5 seconds, default 2).
`BROWSER_CALLS` limits browser round trips per question (default 40). Both are optional.

## 2. Start

From your Workspace folder:

```sh
docker compose --env-file "$OA_DIR/install/agent.env" \
  -f docker-compose.yml -f docker-compose.hub.yml -f "$OA_DIR/install/agent.compose.yml" \
  --profile demo up -d
```

- Leave out `--profile demo` if you do not want the sample data.
- **Built from source?** Leave out `-f docker-compose.hub.yml` and set `OA_IMAGE=workspace-api:local`
  in `agent.env`.
- **Your folder has a `.env`?** Add `--env-file .env` *before* the other `--env-file`: naming one
  file stops compose reading `.env` by itself.
- Workspace's `web` container is recreated once, because port 3000 moves to `our-page`. The app is away
  for a few seconds; no data is touched.
- **Use the same files for every later `docker compose` command** on this Workspace. A plain
  `up` without them would try to give port 3000 back to `web`.

## 3. Add the plugin, the agent and the data

```sh
"$OA_DIR/install/check.sh"
```

It says what works, what is broken and what is left, with the commands written out for your
containers. (If your compose project is not called `workspace`, pass its name.) The steps are:

1. **The Agent Kit plugin** (`agent-kit`: tables and charts). Copy `plugin/agent-kit` into Workspace's
   plugins folder (`widget-plugins` beside its compose files, unless `WORKSPACE_PLUGINS_DIR` names
   another). Then have Workspace read the folder again, approve the plugin and enable it: `check.sh`
   writes out these commands. Last, give it to the roles that should see it, in the app: `/admin` >
   "Roles and Access" > "Edit permissions", choose the role, open "Widget plugins", tick "All widgets of
   this plugin" under Agent Kit, then "Save changes" and "Yes, Continue". More in
   [plugin/README.md](../plugin/README.md). The check also reports when the approved version differs
   from the newest version in this repository.
2. **The agent, once for each person who will use it.** Signed in with an account of type Admin or
   Developer: AI > Add Agent, address `http://our-agent:6070`. In FINOS Workspace an agent belongs to
   the account that added it; there is no place to add one for everybody.
3. **The sample data,** if you started it, in one of two ways. Take one way for all three addresses:
   once an address is added for the organization, nobody can connect it by hand ("already using this
   URL").
   - **For yourself.** Signed in as Admin or Developer: Connections > Connect Backend, once for each
     of `http://our-demo:5050/portfolio`, `http://our-demo:5050/market` and
     `http://our-demo:5050/research`. The dialog also asks for a name, such as "Harbor Lane
     portfolio". These backends and their widgets are yours alone.
   - **For everyone,** the way a firm gives data to its people. Add the three for the organization,
     then give them to a role ([The sample data for everyone](#the-sample-data-for-everyone)).

   Then each person opens Apps and clicks "Fund overview" and "Research desk": that creates the
   dashboards.

**Who gets the agent.** Accounts of type Admin and Developer, each after step 2. An account of type
User cannot add an agent and cannot use one that somebody else added, in every mode of Workspace and
at every address (FINOS Workspace v0.1.0). Such a person keeps Workspace's built-in agent, and still
gets the floating chat, the Agent Kit tables and charts, and the sample data when a role grants it.
`OA_AGENT_BASE` is only for giving the agent another address than `http://our-agent:6070`; set it
before step 2, because the page takes instructions only from an agent added at exactly that address.

**Its name.** `OA_AGENT_NAME` in `agent.env` gives the agent another name than 49 Pilot in the page's
own texts, such as its cards and the label of its pointer. The list of agents and the line above
each answer show the name the agent's server gives itself, which this setting does not reach. Write the
name as it is, spaces, apostrophes and umlauts included; if it holds `$` or `#`, put it in single quotes.
Then recreate `our-page`, as under [Updating](#updating), and reload the app.

People who can add the agent see a small card beside the chat on their first visits ("49 Pilot is not
in this chat yet") that offers to show where. `OA_INVITE=0` in `agent.env` switches it off (then recreate
`our-page`).

Without the plugin the sample data still works: set `WIDGET_TYPES=builtin` in `agent.env`, and its tables
and charts are served as plain HTML.

## The sample data for everyone

A backend reaches people other than the one who connected it only when it belongs to the organization and
a role grants both the backend and each of its widgets. For that, follow these steps instead of connecting
the sample data by hand, with the sample data running.

**Add the three addresses for the organization.** Run these on the host, with the name of your API
container (`check.sh` writes out the ones still to run, with it filled in). The first lists the
organizations with their ids; if you have several, run the other three for each that should have the
sample data.

```sh
docker exec <api container> python -m scripts.workspace_admin entity list
docker exec <api container> python -m scripts.workspace_admin data-backend add <entity id> --name "Harbor Lane portfolio" --url http://our-demo:5050/portfolio
docker exec <api container> python -m scripts.workspace_admin data-backend add <entity id> --name "Harbor Lane market" --url http://our-demo:5050/market
docker exec <api container> python -m scripts.workspace_admin data-backend add <entity id> --name "Harbor Lane research" --url http://our-demo:5050/research
```

**Give them to a role.** Until a role grants it, a backend reaches nobody, administrators included. The
role that every new user has is "Agent User", and these steps use it. FINOS Workspace's own guide has
you set each backend's menu, but before the first grant those menus are disabled: begin with the
control for the whole tab, as in step 3.

1. As an administrator, open `/admin`, select "Roles and Access", then "Edit permissions". In "Setup
   Permissions" choose the role "Agent User" at the top.
2. Open the tab "Connections". Under "Backend Widgets" the three Harbor Lane rows are grey with a
   warning sign ("Backend not connected"). This is normal before the first grant.
3. Tick the box at the top right, which ticks every row, and untick every row that is not Harbor Lane.
   Click the sign left of that box ("Change permissions for all items in current tab") and choose
   "Access".
4. Select "Save changes", then "Yes, Continue". The confirmation says "0 added"; that is right,
   backends are not counted. A message says "Role permissions updated".
5. Reload the page and open the same dialog and tab. The rows are normal now. Tick the three Harbor
   Lane rows, which ticks their widgets, click the same sign and choose "Access".
6. Open the tab "Apps", open "Harbor Lane research" and "Harbor Lane portfolio", and set "Research
   desk" and "Fund overview" to "Access".
7. Optional: on the tab "Prompt Library", set the prompts marked "Fund overview" and "Research desk"
   to "Access". These are the apps' suggested prompts, which have grants of their own; without them
   people see the apps without prompts.
8. Select "Save changes". Under "Library" the confirmation shows 22 widgets added and 0 removed.
   Select "Yes, Continue".
9. People reload, open "Apps" and click an app: that creates the dashboard.

After the second save the library of every person in the role lists 11, 6 and 5 widgets (portfolio,
market, research). With `WIDGET_TYPES=kit`, the default, the sample data's tables and charts are widgets
of the Agent Kit plugin, so give the role the plugin too (step 1 of
[section 3](#3-add-the-plugin-the-agent-and-the-data)).

## You already have nginx, Caddy or Traefik in front

**It forwards to port 3000 on the host:** change nothing. `our-page` answers on that port now. To stop
publishing it to the outside, set `PAGE_LISTEN=127.0.0.1:3000`.

**It reaches `web` over the compose network:** point it at `our-page` instead. One line:

| Proxy | Line |
| --- | --- |
| nginx | `proxy_pass http://our-page:8080;` |
| Caddy | `reverse_proxy our-page:8080` |
| Traefik (file provider) | `url: "http://our-page:8080"` |

**nginx, without the `our-page` container** (Caddy and Traefik cannot rewrite a page without add-ons).
Serve the script, its settings and the tag yourself:

```nginx
location /our-agent/ { alias /path/to/this/repository/page/; add_header Cache-Control no-cache; }
location = /our-agent/config.json {
    default_type application/json;
    return 200 '{"name": "49 Pilot", "agent_base": "http://our-agent:6070", "invite": 1}';
}
# in the location that forwards to Workspace's web container:
proxy_set_header Accept-Encoding "";
sub_filter '<script src="/config.js"' '<script src="/our-agent/boot.js"></script><script src="/config.js"';
```

`name` is what the page calls the agent; written into this line, it may not hold `"`, `'`, `\` or `$`.
`agent_base` must be the address the agent was added with. `"invite": 0` switches off the card beside
the chat. Then start the agent only, by naming it: `docker compose … up -d our-agent`, where `…` stands
for the `--env-file` and `-f` options of [step 2](#2-start). Your usual commands without
`install/agent.compose.yml` leave Workspace's `web` on port 3000 as before (compose then mentions
`our-agent` as an orphan, which is fine).

## Updating

Get the new version of this repository, then recreate what reads it, with the same files as in
[step 2](#2-start):

```sh
docker compose … up -d --force-recreate --no-deps our-agent our-page
```

(add `our-demo` if you run it). Run `install/check.sh` again: it shows if a new Workspace version changed
the page so that the script tag is no longer added, and prints a `todo` with what to try when the running
Workspace is not a version the page was checked with. A new version of the Agent Kit plugin is copied into
the plugins folder and approved as [plugin/README.md](../plugin/README.md) says.

## Removing everything

```sh
# the three containers (same files as above)
docker compose … --profile demo rm --stop --force our-page our-agent our-demo
# Workspace as it was, with web on port 3000 again (built from source: without docker-compose.hub.yml)
docker compose -f docker-compose.yml -f docker-compose.hub.yml up -d
```

Then take out what was added inside Workspace.

- **The agent:** each account that added it removes it on the AI page.
- **The sample data, added for the organization:**

  ```sh
  docker exec <api container> python -m scripts.workspace_admin data-backend delete <entity id> --name "Harbor Lane portfolio"
  docker exec <api container> python -m scripts.workspace_admin data-backend delete <entity id> --name "Harbor Lane market"
  docker exec <api container> python -m scripts.workspace_admin data-backend delete <entity id> --name "Harbor Lane research"
  ```

  This deletes each backend and the access that roles gave to it, and cannot be undone. Workspace's guides
  do not say what becomes of a dashboard that was made from it. They do say that a widget whose backend
  a person cannot reach shows "This data connection is not available to you", with a button "Remove
  Widget". Each person can delete "Fund overview" and "Research desk" from their dashboards.
- **The sample data, connected for yourself:** on the Connections page, tick the three and select
  "Delete connections", then delete the two dashboards.
- **The plugin:** `plugin disable agent-kit --all`, delete `agent-kit` from the plugins folder, `plugin
  rescan`, `plugin forget agent-kit` (each as `docker exec <api container> python -m
  scripts.workspace_admin …`).

Delete `install/agent.env`, which holds your key.

## Tests

| Script | What it proves | Starts |
| --- | --- | --- |
| `test/config.sh` | Workspace's compose files with ours are valid; only `web`'s port moves; the settings reach their services | nothing |
| `test/proxy.sh` | the proxy adds one tag and changes nothing else; `config.json` stays right whatever `OA_INVITE` and `OA_AGENT_NAME` hold | proxies of its own, in front of the running `web` |
| `test/stack.sh` | the three services run as defined, and `check.sh` reports them and their names rightly | the three services and two stand-ins |
| `test/plugin-states.sh` | what `check.sh` says for each state the plugin can be in | one stand-in |
| `test/data-states.sh` | what `check.sh` says for each state of the sample data, about who can add the agent and about the version of Workspace | three stand-ins |

The scripts need Docker and `python3`; they use the images `finos/workspace-backend:latest` and
`nginx:1.29-alpine` and pull none. They publish no ports, name their containers `fa-<SESSION>-…` and remove
them (`SESSION` keeps one run's containers apart from another's; `test` unless set). They look for
Workspace's folder next to this repository; otherwise set `WORKSPACE_DIR`. `proxy.sh` and `stack.sh` join
the network of your running Workspace; if the host has several of them, name it in `NETWORK`.

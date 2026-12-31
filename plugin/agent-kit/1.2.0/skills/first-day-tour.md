# A first-day tour of FINOS Workspace

Use this when someone is new, asks "show me around", or cannot find where things are.

## In this order

1. `screen_read` to see where the user is, what is open, and which places this account has: the entries
   that begin with `@sidebar.`.
2. Find their dashboards (`workspace_map`, or `get_workspace_snapshot`). Pick the one that is open, else
   the one with the most widgets. Keep its id.
3. If they asked about one thing only ("where do I add data?"), do not tour. Go there with
   `screen_open`, point at it with `screen_point`, say one sentence, and stop.
4. Otherwise start `screen_tour` with the steps below. Titles are short; a note is one or two plain
   sentences that say what the place is for. Leave out a step whose place the account does not have:
   - Data only when `@sidebar.connections` is among the places. Without it, go from Apps to Widgets.
   - Agents points at `@sidebar.ai` when the page has no "Add Agent" button for this account.

| Step | `open` | `target` | What the note says |
|---|---|---|---|
| Apps | `{"page":"apps"}` | `@sidebar.apps` | Ready-made sets of dashboards that come with a data connection. |
| Data | `{"page":"connections"}` | `button:Connect Backend` | Each connection is a data service: prices, positions, risk. This button adds one by its web address. |
| Widgets | `{"page":"widgets"}` | `button:Add Data` | Every widget your connections offer is listed here. You can add files and web pages too. |
| Agents | `{"page":"ai"}` | `button:Add Agent` | The agents you can talk to, with their skills and prompts. |
| Dashboard | `{"page":"dashboard","dashboard_id":"<id>"}` | `@dashboard.tabs` | Widgets live here, sorted into tabs. Change a widget's parameters and it fetches again. |
| The chat | the same dashboard | `@chat.box` | Ask in plain words: figures are read from your widgets, and each one says where it came from. |

If they have no dashboard yet, replace the last two steps with one on `@sidebar.new_dashboard`
("Start an empty dashboard and add widgets to it").

5. The tool returns once the first step shows, and the tour then runs on the user's Next and Back. End
   your answer with one line, such as "I have started a six-step tour; press Next when you are ready."
   Count the steps you did start.
   Do not use any other screen tool while it runs.

## Rules

- A tour only looks. Never use `screen_click` or `screen_fill` in it.
- Say only what you have seen or what is in this table.
- Connections and "Add Agent" belong to some types of account and not to others. When somebody asks for
  one that is missing, the reason is the type of their account: an administrator connects data and gives
  it to people through a role.
- Fit the notes to the person: an analyst wants data and dashboards, a developer wants connections and
  agents.

## Without screen tools

Give the same tour as a short numbered list in the chat, naming each sidebar entry, and offer to open the
dashboard with the tools you do have. Leave out Connections when `get_workspace_snapshot` says
`access.may_add_connections` is false.

# The page checks

They open a real Chrome on a running FINOS Workspace, with the files of `page/` in this folder's repository in
place of the installed ones, and look at what a user would see. The agent server is played by `harness/agent.mjs`, so
no model is asked. Two files are different: `join.test.mjs` runs against a real agent server and `plugin.test.mjs`
without a Workspace. Both say in their first lines what they need.

## What they need

- **Node 22 or later, Google Chrome and Playwright.** Playwright is only the library; it starts the Chrome that is
  installed. `npm install playwright` in the repository is enough, or `PLAYWRIGHT_FROM` names a folder that has it.
- **A running FINOS Workspace with the add-on.** The add-on's script tag is what brings our files onto the page. Which
  version of them is installed does not matter.
- **An account of its own**, of type Admin or Developer, with
  - one custom agent, added under AI > Add Agent and picked in the chat. It need not be running when the checks run;
  - a dashboard as the first one in the sidebar, with at least two tabs and some widgets on each of the first two.
- **The saved sign-in of that account**, a file as Playwright's `storageState` writes it. This opens a window; sign in,
  pick the agent in the chat, close the window:

      npx playwright codegen --channel=chrome --save-storage=state.json http://localhost:3000

  The file is as good as the password: keep it out of the repository (`state.json` is ignored by Git) and
  readable for you alone (`chmod 600 state.json`). The checks renew the sign-in in it and change nothing else there.

Workspace allows an account one sign-in at a time: a new one ends all others. So give the checks an account that nobody
works in, and do not sign in to it while they run. They add chats to it and change nothing else.

## Running them

    export OA_STATE=$PWD/state.json
    node tests/page/core.test.mjs            all checks of a file
    node tests/page/core.test.mjs 15         one check, by its number
    node tests/page/act.test.mjs 19 29       several

The files are `core`, `box`, `lead`, `act` and `live`, one for each part of the page. Every check prints one line,
`PASS` or `FAIL` with its number and name; the numbers stand in the files and stay when a check is added. The exit
code is 0 when all passed.

Run one file at a time. Two at once in one account can make two chats in the same millisecond, which Workspace takes
for one, and then it no longer loads for that account. Within a file the checks take care of that.

| Variable | What it holds | Without it |
|---|---|---|
| `OA_STATE` | the file with the saved sign-in | the run stops and says so |
| `OA_SITE` | the address of the Workspace | `http://localhost:3000` |
| `OA_SHOTS` | the folder for the pictures | `tests/page/out/shots/`, which git ignores |
| `PLAYWRIGHT_FROM` | a folder whose `node_modules` has Playwright | Playwright is looked for from here upwards |
| `OA_PATIENCE_MS` | how long a wait lasts before it fails, in ms | 90000 |
| `OA_BROWSER` | the address (`ws://…`) of a Playwright server on another machine: the browser runs there and still sees this machine's `localhost`. The Playwright there must have the same version | Chrome is started here |

Many checks leave pictures, and a check that failed leaves one of the moment it did. A picture is part of the check:
look at it before you call a change of the looks done.

How a check is written, and what `openBrowser` can do, is in `page/README.md` under "Tests".

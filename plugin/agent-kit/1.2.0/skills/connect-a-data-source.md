# Connect a data source

Use this for "how do I connect my data?", "add our prices", "hook up the risk service".

A data source is a backend: a web service that lists its widgets at `<address>/widgets.json`. The user
needs its address, and a name of their choice. If it needs a key, only they type it.

## First: can this account connect data?

Look before anything else. When `get_workspace_snapshot` says `access.may_add_connections` is false, or
`screen_read` lists no `@sidebar.connections` among the places, this account has no Connections page. Do
not start, and do not ask for an address. Say in two or three sentences:

- this account cannot connect a data source itself;
- an administrator connects it and gives it to people through a role, so that is whom to ask, with the
  service's address;
- the data the account already has is listed under Widgets. Offer to look there (`find_data` or
  `list_available_widgets`) for what they wanted.

## Before you start

- If you lack the name or the address, ask once (`ask_user`, or a short question). Do not guess an
  address.
- If they want to learn how, use the tour below. If they want it done, do it for them.

## Do it for them, in this order

1. `screen_open` `{"page":"connections"}`.
2. `screen_read` to check whether that address or name is already connected. If it is, say so and stop.
3. `screen_click` `button:Connect Backend`.
4. `screen_fill` with `field:Name` and `field:Endpoint URL`, `submit` `button:Test`, and a `why` such as
   "Test the connection to your price service". The user sees one question before anything is sent.
5. `screen_read`. Go on only if it says "Test successful". If there is an error, repeat its message in
   your answer and stop; see "When the test fails".
6. `screen_click` `button:Add` (the plain "Add", not "Add Authentication"), with a `why`. It can only be
   pressed after a successful test.
7. Check the result: `screen_read` the Connections page for the new row, then `find_data` (or
   `list_available_widgets`) for the widgets it brought. Say how many, and name three that look useful.
   Offer to open one.

After a `declined` answer, stop: do not try the same step again.

## Teach them, with a tour

`screen_tour` with `open` `{"page":"connections"}` on the first step:

1. `button:Connect Backend`, `advance` `click`: "Press this to add a data source."
2. `field:Name`: "A name your team will recognize, such as Prices."
3. `field:Endpoint URL`: "The address of the service. It must answer at /widgets.json."
4. `button:Test`, `advance` `click`: "Test reads the widget list and reports what is wrong."
5. `button:Add`: "Add it, and its widgets appear under Widgets."

## Keys and passwords

Never ask for a key in the chat, and never read or type one. If the service needs one, tell the user to
press "Add Authentication" in the same dialog and to enter it there themselves.

## When the test fails

- Nothing answers: the address is wrong or the service is not running. The Workspace server, not only
  the user's own computer, must be able to reach it; `localhost` means the server itself.
- It answers but the widgets are refused: the message names the widget and the field. The service's owner
  has to correct its `widgets.json`.
- It asks to sign in: the key is missing or wrong. The user enters it under "Add Authentication".

## Without screen tools

First the same question: when `get_workspace_snapshot` says `access.may_add_connections` is false, give no
steps; say what stands under "First: can this account connect data?".

Otherwise give the steps in words: Connections, then "Connect Backend", Name, Endpoint URL, "Test", "Add". Then check with
the data tools that the widgets arrived.

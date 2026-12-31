# Earnings week check

Use this for "who reports this week?", "what is my earnings risk?", or a Monday review of holdings.

The answer covers: which holdings report soon, how big each position is, whether any is over its limit,
and the news that matters. Every figure comes from a widget and is cited.

## In this order

1. If you can, show a short `plan`: find the data, read it, join and check, answer.
2. `find_data` (or `list_available_widgets`) for: positions or holdings, an earnings calendar, limits or
   exposure, and company news. These are often on different backends.
3. `read_data` for all of them at once. Use `param_options` when a parameter has a list of values. If the
   data has its own as-of date, treat that date as today and say so.
4. Ask one question (`ask_user`) only if the answer would change with it: two funds or books, or two
   positions sources that disagree. "This week" means the next seven days from the as-of date unless the
   user says otherwise; state the window in the answer.
5. `query` the tables. Join positions to the calendar by symbol and keep report dates inside the window.
   Compute each weight (market value over net asset value) unless the data already has it, and compare it
   with the limit for that name or its sector. Let SQL do every sum and ratio; do not add up by eye.
6. Check for gaps: holdings with no date in the calendar, prices older than the as-of date, a limit you
   could not match. Say each one in a sentence.

## Answer like this

1. One sentence with the finding, for example: "Four of your holdings report in the next seven days; one
   is above its single-name limit."
2. A table (`show`, component `agent-kit/table`, or `show_plugin_artifact`) of five columns, which is
   what a chat card holds: symbol, report date, weight, limit, headroom. Declare `weight`, `limit` and
   `headroom` as `percent` (8.3 means 8.3%) and the date as `date`. Give `headroom` `tone: true`, so a
   name over its limit reads in red. Sort by weight, largest first.
3. At most one line of news for each name, cited.
4. If something is over a limit and you have screen tools: `screen_point` at the limits widget with `dim`
   true and a note that states the number.
5. Offer to pin the table to a dashboard. Pin only when the user says yes.

## Rules

- Call a source by what it holds ("the positions table"), not by the name of its connection: that name
  differs from account to account.
- No advice on what to buy or sell. Report positions, limits and dates.
- If a source is missing (no calendar, no limits), say which and answer the rest.

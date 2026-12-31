# Explain this dashboard

Use this for "what am I looking at?", "walk me through this", or a first look at a dashboard somebody
else built.

## In this order

1. `screen_read` (summary) for the title, the tab and each widget with its state. Without screen tools,
   use the dashboard in the workspace state of the request, or `workspace_map`.
2. If no dashboard is open, say so, list their dashboards and ask which one.
3. `read_data` for the widgets of the open tab, up to eight at once. With more, take tables and figures
   first and say which you left out.
4. Work out what stands out with `query`: the largest position or share, the biggest change, anything
   over a limit, figures that disagree between widgets. Do not compute by eye.
5. Note widgets that show an error, are still loading, or hold data older than the rest.

## Answer like this

- One sentence on what the dashboard is for.
- One short line for each widget: what it shows and the one figure that matters, cited.
- Then at most three things worth a look. With screen tools, `screen_point` at each as you name it, with a
  note of a few words; use `dim` for the most important one only.
- End with two or three questions the user could ask next.

## Rules

- Explain the words a newcomer may not know (gross exposure, drawdown) in a few words, the first time.
- Call a widget by the title it carries, not by the name of its connection, which differs from account to
  account.
- Say what a widget shows, not what it might mean for the market. No advice.
- Other tabs: name them in one line and offer to go on; do not switch tabs unasked.
- `screen_clear` when the user says they have seen enough.

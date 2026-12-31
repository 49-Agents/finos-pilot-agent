"""The tools of the conversation itself: the user's screen, the chat's data, charts, the plan, questions.

They need no browser round trip. The tools that do are in `server.tools`.
"""

from server.talk import data, screen, show, turn

TOOLS = [*data.TOOLS, *show.TOOLS, *turn.TOOLS, *screen.TOOLS]

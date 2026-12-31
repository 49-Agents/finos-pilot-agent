"""The data engine: what the agent reads is stored here, and the model works on it.

    data = ChatData(chat_id)  # one for each chat of each user, held by the server
    cards = data.ingest(entry, {"kind": "widget", "name": "Holdings", ...})
    result = data.query("SELECT sector, SUM(quantity) FROM t1 GROUP BY sector")
    passages = data.search("second office")
    unmatched = data.ledger.check(answer)
"""

from .cards import Card, render_cards
from .chat import ChatData, QueryResult, format_passages
from .ledger import BARE, Claim, Ledger
from .sql import DataError
from .tables import Column
from .texts import Passage

__all__ = [
    "BARE",
    "Card",
    "ChatData",
    "Claim",
    "Column",
    "DataError",
    "Ledger",
    "Passage",
    "QueryResult",
    "format_passages",
    "render_cards",
]

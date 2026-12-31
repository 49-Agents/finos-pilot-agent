"""The recorded fixtures match their index and hold nothing private."""
import json
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "server" / "fixtures"
DOC = FIXTURES / "README.md"
sys.path.insert(0, str(FIXTURES / "record"))

from scrub import scrub  # noqa: E402

FOLDER_COLUMN = re.compile(r"^Fixtures? in `([^`]+)/`$")
QUOTED = re.compile(r"`([^`]+)`")

# Patterns of our own: a mistake in scrub.py must not hide itself from this check.
PRIVATE_TEXT = {
    "a signed token": re.compile(r"eyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{4,}\."),
    "a bearer token": re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    "an e-mail address": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}"),
    "a signed link": re.compile(r"(?i)x-amz-(signature|credential|security-token)=[A-Za-z0-9%]|[?&](sig|signature|token)=[A-Za-z0-9%]"),
}
PRIVATE_KEYS = {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-workspace-identity",
                "x-workspace-user", "password", "access_token", "refresh_token", "api_key", "x-api-key"}
PLACEHOLDERS = {"<token>", "<email>", "<removed>", None, ""}


def table_rows():
    """Every row of every fixture table: what it names, what it claims about those files."""
    lines = DOC.read_text().splitlines()
    header = None
    for line in lines:
        if not line.startswith("|"):
            header = None
            continue
        cells = [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
        if header is None:
            header = cells
            continue
        folders = [(index, match[1]) for index, title in enumerate(header) if (match := FOLDER_COLUMN.match(title))]
        if not folders or set(line) <= set("|-"):
            continue
        ((column, folder),) = folders
        yield {
            "kind": header[0],
            "name": QUOTED.findall(cells[0])[0],
            "folder": folder,
            "paths": [FIXTURES / folder / f"{name}.json" for name in QUOTED.findall(cells[column])],
            "keys": QUOTED.findall(cells[header.index("Keys")]),
            "parameters": ({name.rstrip("*") for name in QUOTED.findall(cells[header.index("Parameters")])}
                           if "Parameters" in header else None),
        }


def read(path: pathlib.Path):
    return json.loads(path.read_text())


def has(value, dotted: str) -> bool:
    for part in dotted.split("."):
        if isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return False
    return True


def holds(value, key: str) -> bool:
    """One name of a "Keys" cell: "a.b" is there, "a|b" one of the two is, "!a.b" is not."""
    if key.startswith("!"):
        return not has(value, key[1:])
    return any(has(value, choice) for choice in key.split("|"))


def private_entries(value, where="$"):
    """The places of a JSON value that hold something under a private key."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key.lower() in PRIVATE_KEYS and not (isinstance(item, (str, type(None))) and item in PLACEHOLDERS):
                yield f"{where}.{key}"
            yield from private_entries(item, f"{where}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from private_entries(item, f"{where}[{index}]")


class Fixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(table_rows())

    def named(self) -> set:
        return {path for row in self.rows for path in row["paths"]}

    def test_every_named_fixture_exists_and_parses(self):
        self.assertGreater(len(self.named()), 0, "no fixture table was found in the document")
        for path in sorted(self.named()):
            with self.subTest(path=path.relative_to(FIXTURES).as_posix()):
                self.assertTrue(path.is_file())
                self.assertIsInstance(read(path), dict)

    def test_every_fixture_file_is_named(self):
        stored = {path for path in FIXTURES.rglob("*.json") if "record" not in path.relative_to(FIXTURES).parts}
        self.assertEqual(sorted(p.relative_to(FIXTURES).as_posix() for p in stored - self.named()), [])

    def test_request_upload_and_behaviour_fixtures_have_their_keys(self):
        for row in (r for r in self.rows if r["kind"] not in ("Tool", "Function")):
            for path in row["paths"]:
                for key in row["keys"]:
                    with self.subTest(fixture=path.name, key=key):
                        self.assertTrue(holds(read(path), key))

    def test_tool_rows_match_the_calls_they_record(self):
        for row in (r for r in self.rows if r["kind"] in ("Tool", "Function")):
            for path in row["paths"]:
                with self.subTest(fixture=f"{row['folder']}/{path.name}"):
                    fixture = read(path)
                    self.assertEqual(fixture["role"], "tool")
                    call = fixture["input_arguments"]
                    if row["kind"] == "Function":
                        self.assertEqual(fixture["function"], row["name"])
                        sent = call
                    else:
                        self.assertEqual(fixture["function"], "execute_agent_tool")
                        # A name may carry its server's prefix, as in "Agent Tools_fetch_webpage".
                        self.assertTrue(call["tool_name"] == row["name"] or call["tool_name"].endswith("_" + row["name"]),
                                        call["tool_name"])
                        if row["folder"] == "results/workspace":
                            self.assertEqual(call["server_id"], "workspace")
                        sent = call["parameters"]
                    self.assertEqual(sorted(set(sent) - row["parameters"]), [], "parameters the row does not list")

    def test_tool_results_have_the_keys_of_their_row(self):
        for row in (r for r in self.rows if r["kind"] in ("Tool", "Function")):
            for path in row["paths"]:
                with self.subTest(fixture=f"{row['folder']}/{path.name}"):
                    data = read(path)["data"]
                    if row["kind"] == "Tool":
                        data = json.loads(data[0]["items"][0]["content"])
                    if isinstance(data, dict) and "ok" in data:  # a workspace tool's envelope
                        if not data["ok"]:
                            self.assertTrue(has(data, "error.code") and has(data, "error.message"), data)
                            continue
                        data = data["data"]
                    for key in row["keys"]:
                        self.assertTrue(holds(data, key), key)

    def test_every_workspace_tool_has_a_row_or_is_listed_as_not_run(self):
        offered = {tool["tool_name"] for tool in read(FIXTURES / "requests" / "first-turn.json")["body"]["tools"]
                   if tool["server_id"] == "workspace"}
        rows = {row["name"] for row in self.rows if row["folder"] == "results/workspace"}
        not_run = set(QUOTED.findall("".join(line for line in DOC.read_text().splitlines() if line.startswith("Not run:"))))
        self.assertEqual(sorted(offered - rows - not_run), [])
        self.assertEqual(sorted(rows - offered), [])


def rows_of(name: str) -> list:
    """The rows of a recorded native read, by the name of its fixture."""
    return json.loads(read(FIXTURES / "results" / "native" / f"{name}.json")["data"][0]["items"][0]["content"])


class PlainUser(unittest.TestCase):
    """What the document says of a plain user holds in the recordings."""

    # The tools their server keeps for the types Admin and Developer.
    KEPT = {"manage_backends", "save_mcp_server", "remove_mcp_servers", "save_skill", "delete_skills",
            "save_prompt", "delete_prompts"}

    @staticmethod
    def tools(fixture: str) -> set:
        return {(tool["server_id"], tool["tool_name"])
                for tool in read(FIXTURES / "requests" / f"{fixture}.json")["body"]["tools"]}

    def test_the_tools_are_the_admins_without_those_kept_for_them(self):
        admin, plain = self.tools("first-turn"), self.tools("plain-user-first-turn")
        self.assertEqual(admin - plain, {("workspace", name) for name in self.KEPT})
        self.assertEqual(plain - admin, set())

    def test_a_tool_that_is_not_offered_is_refused(self):
        offered = {name for _, name in self.tools("plain-user-first-turn")}
        refused = sorted((FIXTURES / "results" / "workspace").glob("*--plain-user-refused.json"))
        self.assertEqual(len(refused), 2)
        for path in refused:
            with self.subTest(path=path.name):
                fixture = read(path)
                self.assertNotIn(fixture["input_arguments"]["tool_name"], offered)
                answer = json.loads(fixture["data"][0]["items"][0]["content"])
                self.assertFalse(answer["ok"])
                self.assertIn("needs an Admin or Developer account", answer["error"]["message"])

    def test_no_way_to_a_custom_agent(self):
        api = {entry["request"].split("/")[-1]: entry for entry in read(FIXTURES / "behaviour" / "plain-user-agent.json")["api"]}
        self.assertEqual({name: entry["status"] for name, entry in api.items() if entry["status"] != 200},
                         {"discover": 403, "custom-copilot": 403, "relay": 404})

    def test_a_granted_source_answers_only_to_its_shared_name(self):
        fixture = read(FIXTURES / "results" / "native" / "get_widget_data--plain-user-granted.json")
        shared, plain = (source["origin"] for source in fixture["input_arguments"]["data_sources"])
        self.assertEqual(shared, "shared-" + plain)
        self.assertEqual(rows_of("get_widget_data--plain-user-granted"), rows_of("get_widget_data--kit-table-open"))
        self.assertEqual(fixture["data"][1]["error_type"], "not_found")


class KitTableReads(unittest.TestCase):
    def test_sorting_and_scrolling_change_nothing(self):
        untouched = rows_of("get_widget_data--kit-table-open")
        self.assertEqual(len(untouched), 35)
        self.assertEqual(rows_of("get_widget_data--kit-table-sorted"), untouched)
        self.assertEqual([row["value"] for row in rows_of("get_widget_data--kit-table-long-scrolled")], list(range(1, 451)))

    def test_what_a_filtered_widget_gives_depends_on_how_it_is_asked(self):
        untouched = rows_of("get_widget_data--kit-table-open")
        short = [row for row in untouched if row["side"] == "short"]
        self.assertEqual(len(short), 10)
        for name, rows in {"filtered": short, "filtered-no-args": short,
                           "filtered-other-args": untouched, "filtered-no-uuid": untouched}.items():
            with self.subTest(read=name):
                read_rows = rows_of(f"get_widget_data--kit-table-{name}")
                self.assertEqual(sorted(read_rows, key=lambda row: row["ticker"]), sorted(rows, key=lambda row: row["ticker"]))


class NothingPrivate(unittest.TestCase):
    def test_no_token_cookie_or_address_in_any_file(self):
        files = [path for path in FIXTURES.rglob("*") if path.is_file() and "__pycache__" not in path.parts]
        for path in sorted([*files, DOC]):
            text = path.read_text()
            for what, pattern in PRIVATE_TEXT.items():
                with self.subTest(path=path.name, what=what):
                    self.assertIsNone(pattern.search(text))
            if path.suffix == ".json":
                with self.subTest(path=path.name, what="private keys"):
                    self.assertEqual(list(private_entries(json.loads(text))), [])

    def test_the_scrubber_removes_what_the_check_above_forbids(self):
        token = ".".join(["eyJ" + "a" * 20, "b" * 20, "c" * 20])  # built here so that no file holds one
        address = "someone" + "@" + "example.org"
        raw = {
            "headers": {"X-Workspace-Identity": token, "x-workspace-user": address, "Cookie": "session=abc"},
            "body": [f"Authorization: Bearer {token}", f"mail {address}",
                     "https://files.example/a?X-Amz-Signature=0123abc&x=1", {"api_key": "k-123", "widget_id": "kept"}],
        }
        clean = scrub(raw)
        self.assertEqual(list(private_entries(clean)), [])
        text = json.dumps(clean)
        for what, pattern in PRIVATE_TEXT.items():
            self.assertIsNone(pattern.search(text), what)
        self.assertNotIn("session=abc", text)
        self.assertNotIn("k-123", text)
        self.assertIn("kept", text)


if __name__ == "__main__":
    unittest.main()

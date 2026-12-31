"""Who may ask."""

import asyncio
import unittest
from dataclasses import replace
from unittest import mock

import jwt
from fake_browser import ANN, BOB, ORIGIN, Rig, Workspace, until

from server import identity
from server.app import create_app
from server.config import Config, ConfigError
from server.identity import Identity, NotAllowed


class Tokens(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.workspace = Workspace()
        self.identity = Identity(ORIGIN, self.workspace.keys)

    async def refused(self, headers):
        with self.assertRaises(NotAllowed) as caught, self.assertLogs("agent.identity", "WARNING"):
            await self.identity.user(headers)
        self.assertEqual(caught.exception.status, 401)
        return caught.exception.code

    async def test_a_token_of_the_workspace_names_the_user(self):
        for _ in range(3):
            self.assertEqual(await self.identity.user(_lower(self.workspace.headers(ANN))), ANN)
        self.assertEqual(self.workspace.keys_asked, 1)

    async def test_what_is_refused(self):
        token = self.workspace.token
        stranger = Workspace()
        stranger._kid = self.workspace._kid
        none = jwt.encode({"email": ANN, "sub": "1", "aud": ORIGIN, "exp": 9e9}, "", algorithm="none")
        shared = jwt.encode({"email": ANN, "sub": "1", "aud": ORIGIN, "exp": 9e9}, "x" * 32, algorithm="HS256",
                            headers={"kid": self.workspace._kid})
        for name, bad in {
            "another agent's address": token(ANN, audience="http://other:6070"),
            "too old": token(ANN, seconds=-60),
            "another key under the same name": stranger.token(ANN),
            "no signature": none,
            "a shared secret": shared,
            "no token at all": "abc",
        }.items():
            with self.subTest(name):
                self.assertEqual(await self.refused({identity.TOKEN_HEADER: bad}), "bad_identity")

    async def test_the_plain_user_header_is_not_believed(self):
        with self.assertRaises(NotAllowed) as caught:
            await self.identity.user({identity.USER_HEADER: ANN})
        self.assertEqual((caught.exception.status, caught.exception.code), (401, "no_identity"))

    async def test_a_new_key_of_the_workspace_is_fetched_and_a_made_up_one_not_again_and_again(self):
        await self.identity.user(_lower(self.workspace.headers(ANN)))
        self.workspace.new_key()
        headers = _lower(self.workspace.headers(ANN))
        # Asked a moment ago, so the server does not ask at once.
        self.assertEqual(await self.refused(headers), "bad_identity")
        self.assertEqual(self.workspace.keys_asked, 1)
        self.identity._asked -= identity.KEYS_RETRY_SECONDS
        self.assertEqual(await self.identity.user(headers), ANN)
        self.assertEqual(self.workspace.keys_asked, 2)

    async def test_known_keys_stay_good_while_the_api_is_away(self):
        headers = _lower(self.workspace.headers(ANN))
        await self.identity.user(headers)
        self.workspace.keys_down = True
        self.identity._loaded -= identity.KEYS_FRESH_SECONDS + 1
        self.identity._asked -= identity.KEYS_FRESH_SECONDS + 1
        with self.assertLogs("agent.identity", "WARNING"):
            self.assertEqual(await self.identity.user(headers), ANN)
            await until(self.identity._loading.done)
        self.assertEqual(self.workspace.keys_asked, 2)

    async def test_known_keys_have_an_end_when_the_api_stays_away(self):
        headers = _lower(self.workspace.headers(ANN))
        await self.identity.user(headers)
        self.workspace.keys_down = True
        two_hours = 2 * 60 * 60
        self.identity._loaded -= two_hours
        self.identity._asked -= two_hours
        self.assertEqual(await self.refused(headers), "no_keys")
        # Back again, the API is asked within a second or so.
        self.workspace.keys_down = False
        self.identity._asked -= 1
        self.assertEqual(await self.identity.user(headers), ANN)

    async def test_without_any_key_nobody_is_let_in(self):
        self.workspace.keys_down = True
        self.assertEqual(await self.refused(_lower(self.workspace.headers(ANN))), "no_keys")

    async def test_a_slow_api_holds_nobody_whose_key_is_known(self):
        known = _lower(self.workspace.headers(ANN))
        await self.identity.user(known)
        self.workspace.keys_seconds = 30
        self.identity._loaded -= identity.KEYS_FRESH_SECONDS + 1
        self.identity._asked -= identity.KEYS_FRESH_SECONDS + 1
        self.addCleanup(self.identity.close)

        async with asyncio.timeout(0.5):
            self.assertEqual(await self.identity.user(known), ANN)
        self.assertFalse(self.identity._loading.done())

        # Who comes with a new key waits for it, but not for as long as the API may take, and alone.
        self.workspace.new_key()
        with mock.patch.object(identity, "KEYS_WAIT_SECONDS", 0.3):
            waiting = asyncio.create_task(self.refused(_lower(self.workspace.headers(BOB))))
            await asyncio.sleep(0.05)
            self.assertEqual(await self.identity.user(known), ANN)
            self.assertFalse(waiting.done())
            async with asyncio.timeout(2):
                self.assertEqual(await waiting, "bad_identity")
        self.assertEqual(self.workspace.keys_asked, 2)


class Doors(unittest.IsolatedAsyncioTestCase):
    async def test_the_server_reads_the_keys_before_anybody_asks_and_again_in_time(self):
        async def brain(ctx):
            ctx.text(ctx.run.user)

        with mock.patch("server.app.SWEEP_SECONDS", 0.02), mock.patch.object(identity, "KEYS_FRESH_SECONDS", 0.05), \
                mock.patch.object(identity, "KEYS_RETRY_SECONDS", 0.05):
            async with Rig(brain) as rig:
                await until(lambda: rig.workspace.keys_asked >= 3)
                async with rig.browser() as browser:
                    self.assertEqual((await browser.ask("Who am I?")).text, ANN)

    async def test_every_route_with_data_asks_who_is_there(self):
        async def brain(ctx):
            self.fail("nobody asked")

        async with Rig(brain) as rig, rig.browser() as browser:
            browser._headers = dict
            for method, path in (
                ("POST", "/v1/query"),
                ("POST", "/v1/screen"),
                ("POST", "/v1/files"),
                ("GET", "/v1/runs"),
                ("GET", "/v1/runs/r_1"),
                ("GET", "/v1/runs/r_1/events"),
                ("POST", "/v1/runs/r_1/stop"),
                ("POST", "/v1/runs/r_1/resume"),
            ):
                answer = await browser.call(method, path)
                self.assertEqual((answer.status_code, answer.json()["ok"]), (401, False), path)
            for path in ("/agents.json", "/v1/health"):
                self.assertEqual((await browser.call("GET", path)).status_code, 200, path)

    async def test_the_check_can_be_switched_off_for_development(self):
        async def brain(ctx):
            ctx.text(ctx.run.user)

        with self.assertLogs("agent.app", "WARNING"):
            async with Rig(brain, check_identity=False, agent_origin="", workspace_api_url="") as rig:
                async with rig.browser() as browser:
                    browser._workspace = None
                    self.assertEqual((await browser.ask("Who am I?")).text, ANN)


class Settings(unittest.TestCase):
    def test_a_server_that_cannot_check_does_not_start(self):
        with self.assertRaisesRegex(ConfigError, "WORKSPACE_API_URL.* and AGENT_ORIGIN.*IDENTITY_CHECK=off"):
            Config.from_env({}).check()
        Config.from_env({"IDENTITY_CHECK": "off"}).check()
        Config.from_env({"WORKSPACE_API_URL": "http://api:8000/", "AGENT_ORIGIN": "http://Agent:6070/"}).check()

    def test_values(self):
        config = Config.from_env({
            "WORKSPACE_API_URL": "http://api:8000/", "AGENT_ORIGIN": " http://Agent:6070/ ",
            "DEBUG_COMMANDS": "1", "AGENT_ID": "firm-agent", "MODEL": "script", "BRAIN": "server.loop:answer",
        })
        self.assertEqual((config.workspace_api_url, config.agent_origin), ("http://api:8000", ORIGIN))
        self.assertEqual((config.debug_commands, config.model, config.brain), (True, "script", "server.loop:answer"))
        self.assertEqual((config.agent_id, Config.from_env({}).agent_id), ("firm-agent", "agent49"))
        self.assertEqual(Config.from_env({"AGENT_NAME": "  Northgate \n Desk "}).agent_name, "Northgate Desk")
        self.assertEqual((Config.from_env({"AGENT_NAME": " "}).agent_name, Config().agent_name), ("49 Pilot", "49 Pilot"))
        with mock.patch("server.config.AGENT_NAME", "49 Pilot (scripted)"):  # as the join fixture sets it
            self.assertEqual({Config.from_env({}).agent_name, Config().agent_name}, {"49 Pilot (scripted)"})
        self.assertTrue(Config.from_env({"DEBUG_COMMANDS": ""}).check_identity)
        with self.assertRaisesRegex(ConfigError, "IDENTITY_CHECK"):
            Config.from_env({"IDENTITY_CHECK": "maybe"})

    def test_limits_a_firm_can_set(self):
        for name, limit, usual in (("BROWSER_CALLS", "round_trips", 40), ("CHATS", "chats", 200)):
            self.assertEqual(getattr(Config.from_env({}).limits, limit), usual)
            limits = Config.from_env({name: " 25 "}).limits
            self.assertEqual(limits, replace(Config().limits, **{limit: 25}))
            for wrong in ("0", "-3", "many", "2.5"):
                with self.assertRaisesRegex(ConfigError, name):
                    Config.from_env({name: wrong})

    def test_building_the_app_needs_no_settings(self):
        create_app(Config())


def _lower(headers):
    return {name.lower(): value for name, value in headers.items()}


if __name__ == "__main__":
    unittest.main()

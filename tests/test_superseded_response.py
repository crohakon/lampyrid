"""Review: a direct command replaced by a newer one returns success with a 'superseded' flag."""
import asyncio

from tests.conftest import configure, http_client, make_profile, run, write_profiles


def setup(monkeypatch):
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    write_profiles([make_profile("joe", "Joe", pin="1234")])
    c2 = configure()
    c2.state["office"].update({"on": True, "brightness": 50, "mode": "white", "rgb": None})
    c2._save_state()
    return c2, real


def slow_lock(c2):
    gate, entered = asyncio.Event(), asyncio.Event()
    orig = c2._connect

    async def slow():
        entered.set()
        await gate.wait()
        await orig()

    c2._connect = slow
    return gate, entered


async def unlock(http):
    r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
    return {"X-Lampyrid-Token": (await r.json())["token"]}


def test_direct_command_is_not_dropped_and_reports_no_superseded_flag(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        async with http_client(c2) as http:
            headers = await unlock(http)
            warm = asyncio.create_task(c2.warm_up())
            await entered.wait()
            first = asyncio.create_task(http.post(
                "/api/command", headers=headers,
                json={"bulb": "office", "action": "rgb", "value": [255, 0, 0]}))
            for _ in range(100):
                await real(0.005)
                if "office" in c2._last_change:
                    break
            newer = asyncio.create_task(http.post(
                "/api/command", headers=headers,
                json={"bulb": "office", "action": "off"}))
            for _ in range(20):
                await real(0.005)
            gate.set()
            r1 = await asyncio.wait_for(first, 3)
            r2 = await asyncio.wait_for(newer, 3)
            await asyncio.wait_for(warm, 3)
            j1, j2 = await r1.json(), await r2.json()
            assert r1.status == 200 and j1.get("ok") is True, j1
            assert j1.get("superseded") is False, f"direct command flagged superseded: {j1}"
            assert r2.status == 200 and j2.get("ok") is True, j2
            assert j2.get("superseded") is False, j2
            assert fake.actions() == [("rgb", 1, [255, 0, 0]), ("off", 1, None)], \
                f"direct commands were dropped or reordered: {fake.actions()}"
            assert c2.state["office"]["on"] is False
    run(go())


def test_group_command_with_one_superseded_bulb_still_succeeds_with_flag(ctrl, fake, monkeypatch):
    from tests.conftest import write_groups
    c2, real = setup(monkeypatch)
    write_groups({"groups": [{"id": "g1", "name": "Living",
                              "bulbs": ["office", "hallway"]}], "ungrouped": []})
    c2.state["hallway"].update({"on": True})
    c2._save_state()
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        async with http_client(c2) as http:
            headers = await unlock(http)
            warm = asyncio.create_task(c2.warm_up())
            await entered.wait()
            group = asyncio.create_task(http.post(
                "/api/command", headers=headers,
                json={"bulb": "group:g1", "action": "off"}))
            for _ in range(100):
                await real(0.005)
                if "office" in c2._last_change:
                    break
            newer = asyncio.create_task(http.post(
                "/api/command", headers=headers,
                json={"bulb": "hallway", "action": "on"}))
            for _ in range(20):
                await real(0.005)
            gate.set()
            r1 = await asyncio.wait_for(group, 3)
            await asyncio.wait_for(newer, 3)
            await asyncio.wait_for(warm, 3)
            j1 = await r1.json()
            assert r1.status == 200 and j1.get("ok") is True, j1
            assert j1.get("superseded") is True, f"no superseded flag: {j1}"
            assert c2.state["office"]["on"] is False
            assert c2.state["hallway"]["on"] is True
    run(go())

"""실제 Unity와 Ollama를 호출하지 않는 모의 테스트."""
import asyncio
import json
import unittest
from types import SimpleNamespace
import agent


def message(**changes):
    args = dict(name="AgentCube", shape="Cube", x=0, y=0, z=0)
    args.update(changes)
    return {"tool_calls": [{"function": {"name": "create_primitive", "arguments": args}}]}


class MockUnity:
    def __init__(self, exists=False, x=0):
        self.exists, self.x, self.writes = exists, x, 0

    async def call_tool(self, tool, args):
        if tool == "find_gameobjects":
            data = {"instanceIDs": [45] if self.exists else []}
        else:
            assert tool == "manage_gameobject" and args["action"] == "create"
            self.writes += 1
            self.exists = True
            data = {"instanceID": 45}
        return SimpleNamespace(isError=False, structuredContent={"success": True, "data": data})

    async def read_resource(self, uri):
        assert uri == "mcpforunity://scene/gameobject/45"
        obj = dict(name="AgentCube", parent=None, transform=dict(position=dict(x=self.x, y=0, z=0)))
        return SimpleNamespace(contents=[SimpleNamespace(text=json.dumps({"data": obj}))])


class AgentTest(unittest.TestCase):
    def test_create(self):
        unity = MockUnity()
        asyncio.run(agent.create(unity, agent.plan(message())))
        self.assertEqual(unity.writes, 1)

    def test_duplicate(self):
        unity = MockUnity(True)
        with self.assertRaisesRegex(RuntimeError, "같은 이름"):
            asyncio.run(agent.create(unity, agent.plan(message())))
        self.assertEqual(unity.writes, 0)

    def test_mismatch(self):
        with self.assertRaisesRegex(RuntimeError, "다릅니다"):
            asyncio.run(agent.create(MockUnity(x=1), agent.plan(message())))

    def test_invalid(self):
        for bad in [message(x=float("nan")), message(shape="bad"), message(name="../bad"),
                    message(action="delete"), {}, {"tool_calls": [1, 2]}]:
            with self.assertRaises(ValueError):
                agent.plan(bad)


if __name__ == "__main__":
    print("[모의 테스트] Unity와 Ollama에 연결하지 않습니다.")
    unittest.main(verbosity=2)

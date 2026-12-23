"""Ollama → 제한된 도구 호출 → Unity MCP → Transform 재조회."""
import argparse
import asyncio
import json
import math
import re
import sys
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler

MODEL = "qwen2.5:latest"
EXAMPLE = "원점에 이름이 AgentCube인 Cube 하나 만들어 줘."
SHAPES = ["Cube", "Sphere", "Capsule", "Cylinder", "Plane"]
TOOL = {
    "type": "function",
    "function": {
        "name": "create_primitive",
        "description": "Create one primitive at world coordinates in the active Unity scene.",
        "parameters": {
            "type": "object",
            "properties": {
                "shape": {"type": "string", "enum": SHAPES},
                "name": {"type": "string"},
                **{axis: {"type": "number"} for axis in "xyz"}
            },
            "required": ["shape", "name", "x", "y", "z"]
        }
    }
}


def ask(prompt):
    """모델은 호출을 제안할 뿐, Unity나 파일에 직접 접근하지 않는다."""
    body = dict(model=MODEL, stream=False, tools=[TOOL], options={"temperature": 0},
                messages=[
                    {"role": "system", "content":
                     "Call create_primitive exactly once for a single supported primitive creation. "
                     "Default position (0,0,0), default name Agent + shape e.g. AgentCube. "
                     "For other tasks do not call tools. Never claim execution."},
                    {"role": "user", "content": prompt}])
    request = Request("http://127.0.0.1:11434/api/chat", json.dumps(body).encode(),
                      {"Content-Type": "application/json"})
    with build_opener(ProxyHandler({})).open(request, timeout=60) as response:
        return json.load(response)["message"]


def plan(message):
    calls = message.get("tool_calls") or []
    if len(calls) != 1 or calls[0]["function"]["name"] != "create_primitive":
        raise ValueError("단일 생성 요청만 지원합니다. " + str(message.get("content", "")))
    args = calls[0]["function"]["arguments"]
    if not isinstance(args, dict) or set(args) != {"shape", "name", "x", "y", "z"}:
        raise ValueError("함수 인자가 잘못되었습니다.")
    name = args["name"]
    if args["shape"] not in SHAPES or not isinstance(name, str) or not re.fullmatch(r"[\w-]{1,48}", name):
        raise ValueError("도형 또는 이름 오류. 이름에는 한글, 영숫자, _, - 만 사용하세요.")
    pos = [args[k] for k in "xyz"]
    if not all(type(v) in (int, float) and -10000 <= v <= 10000 for v in pos):
        raise ValueError("좌표는 -10000~10000 사이의 숫자여야 합니다.")
    return dict(action="create", primitive_type=args["shape"], name=name, position=pos)


def unpack(payload):
    if isinstance(payload, str):
        payload = json.loads(payload)
    if payload.get("success") is False or payload.get("error"):
        raise RuntimeError(str(payload))
    return payload.get("data", payload)


async def read(session, uri):
    result = await session.read_resource("mcpforunity://" + uri)
    return unpack(result.contents[0].text)


async def call(session, tool, args):
    result = await session.call_tool(tool, args)
    if result.isError:
        raise RuntimeError(str(result.content))
    return unpack(result.structuredContent or result.content[0].text)


async def scene(session):
    state = await read(session, "editor/state")
    if not state.get("advice", {}).get("ready_for_tools") or state["editor"]["play_mode"]["is_playing"] is not False:
        raise RuntimeError("Unity Play 모드를 종료하고 컴파일 완료 후 다시 시도하세요.")
    active = await call(session, "manage_scene", {"action": "get_active"})
    return active["name"], active.get("path", "")


async def create(session, command):
    async def find():
        result = await call(session, "find_gameobjects", dict(
            search_method="by_name", search_term=command["name"], include_inactive=True))
        return result["instanceIDs"] if isinstance(result, dict) else list(result)

    if await find():
        raise RuntimeError("같은 이름이 검색되어 생성을 중단했습니다.")
    print("생성 요청 전송. 이후 오류가 나면 재실행 전에 Hierarchy를 확인하세요.")
    created = await call(session, "manage_gameobject", command)
    ids = await find()
    if len(ids) != 1 or str(created.get("instanceID", ids[0])) != str(ids[0]):
        raise RuntimeError("생성된 오브젝트를 고유하게 식별하지 못했습니다.")
    obj = await read(session, f"scene/gameobject/{ids[0]}")
    point = obj["transform"]["position"]
    actual = [point[k] for k in "xyz"] if isinstance(point, dict) else point
    print("Unity 조회 결과", obj["name"], ids[0], actual)
    if (obj["name"] != command["name"] or obj.get("parent") not in (None, 0)
            or len(actual) != 3 or not all(math.isclose(a, b, abs_tol=0.001)
                                           for a, b in zip(actual, command["position"]))):
        raise RuntimeError("이름, 부모 또는 위치가 요청과 다릅니다.")
    print("검증 성공. 씬은 자동 저장하지 않았습니다.")


async def connect(command):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    # uv가 준비한 현재 Python 환경에서 동일 버전의 Unity MCP 서버를 실행한다.
    exe = Path(sys.executable).with_name("mcp-for-unity.exe")
    params = StdioServerParameters(command=str(exe), args=["--transport", "stdio"])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            target = await scene(session)
            print("활성 씬", target)
            if command is None:
                return
            print("실행할 요청", command)
            if input("이 씬에 생성하시겠습니까? [y/N] ").strip().lower() != "y":
                print("취소했습니다.")
                return
            if await scene(session) != target:
                raise RuntimeError("활성 씬이 변경되었습니다.")
            await create(session, command)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("prompt", nargs="?", default=EXAMPLE)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--check", action="store_true")
    options = parser.parse_args()
    if options.check:
        asyncio.run(connect(None))
        return
    print("Qwen 입력", options.prompt)
    command = plan(ask(options.prompt))
    print("Unity MCP 요청 미리보기", json.dumps(command, ensure_ascii=False))
    if options.apply:
        asyncio.run(connect(command))
    else:
        print("미리보기만 수행했습니다. Unity는 변경하지 않았습니다.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        while isinstance(error, BaseExceptionGroup):
            error = error.exceptions[0]
        sys.exit(f"오류 [{type(error).__name__}] {error}")



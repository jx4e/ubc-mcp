"""Call the two new tools through the real server over stdio, as a client would."""

import asyncio

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main() -> None:
    params = StdioServerParameters(command="uv", args=["run", "ubc-mcp"])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = sorted(t.name for t in (await session.list_tools()).tools)
            print("tools:", names)
            for course in ("CPSC 340", "cpsc424", "STAT 302"):
                result = await session.call_tool("ubc_course_schedule", {"course": course, "kind": "due"})
                print(f"\n== {course} due ==")
                print(result.content[0].text[:1500])
            result = await session.call_tool("ubc_whats_due", {"days": 30})
            print("\n== whats_due 30 ==")
            print(result.content[0].text[:3000])


if __name__ == "__main__":
    asyncio.run(main())

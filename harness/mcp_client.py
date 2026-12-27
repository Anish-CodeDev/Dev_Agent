"""
This is a sample implementation on how tools of the mcp server(mcp_server.py) may be called
The tools belonging to this mcp server may also be called by agents built using various frameworks(langchain, langgraph, etc.)
The only thing to be kept in mind is the timeout must be extended from the 
standard 5 min to 25 min(since the answer_query tool may take good chunk of time in 
the worst case(RepoLenisification not complete: ast extraction, generation of ai summaries, vectorization of nodes not complete))
"""
import asyncio
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from datetime import timedelta
import httpx


class RepoLensMCPUnavailableError(RuntimeError):
    pass


def _contains_connection_error(error):
    if isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout)):
        return True
    if isinstance(error, BaseExceptionGroup):
        return any(_contains_connection_error(item) for item in error.exceptions)
    return False


async def call_tool(tool_name,args):
    http_client = httpx.AsyncClient(
        timeout=httpx.Timeout(30,read=1500),
        follow_redirects=True
    )
    try:
        async with http_client:

            async with streamable_http_client("http://host.docker.internal:8765/mcp",http_client=http_client) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    tools = ([t.name for t in tools.tools])
                    if tool_name not in tools:
                        return None
                    if tool_name == "answer_query":

                        result = await session.call_tool("answer_query", args,read_timeout_seconds=timedelta(minutes=25))
                    else:

                        result = await session.call_tool(tool_name,args)
                    return (result.content[0].text)
    except Exception as error:
        if _contains_connection_error(error):
            raise RepoLensMCPUnavailableError from error
        raise
                

if __name__ == "__main__":

    res = asyncio.run(call_tool("How does this agent decide which tasks require the entire harness or which ones can be solved using an llm","answer_query"))
    print(res)
"""Scripted stand-in for the model, so the agent loop can be tested without a key."""
import json

from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route


def chunk(delta):
    return "data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n\n"


async def completions(request):
    body = await request.json()
    results = []
    for message in reversed(body["messages"]):
        if message["role"] == "user":
            break
        if message["role"] == "tool":
            results.append(json.loads(message["content"]))
    if not results:
        name, args = "search_restaurants", {"max_price": 250}
    elif len(results) == 1:
        name, args = "add_to_cart", {"dish_id": results[0]["result"][0]["dishes"][0]["dish_id"]}
    else:
        return Response(chunk({"content": "Added it."}) + "data: [DONE]\n\n", media_type="text/event-stream")
    call = {"index": 0, "id": name, "function": {"name": name, "arguments": json.dumps(args)}}
    return Response(chunk({"tool_calls": [call]}) + "data: [DONE]\n\n", media_type="text/event-stream")


app = Starlette(routes=[Route("/chat/completions", completions, methods=["POST"])])

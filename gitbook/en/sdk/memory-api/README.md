# Memory SDK

Explicit factual memory is separate from chat history, context summaries and Kernel state. Calls enter the Memory lane without robot motion. Write/delete have data side effects and require explicit user intent.

| Method | Input | Result |
| --- | --- | --- |
| sdk.memory.remember | key: 1–128 characters; value: 1–4096; scope defaults to session | key, scope, stored, updated_at |
| sdk.memory.search | query: up to 256 characters; scope defaults to session; limit: 1–10, default 5 | scope, entries containing key/value/source/updated_at |
| sdk.memory.forget | key; scope defaults to session | key, scope, deleted |

Scopes are session/user/robot. The Kernel derives Session identity from the ACB; scripts cannot supply another Session ID. user/robot are explicitly shared within one deployment, not multi-tenant authorization. Each scope allows 512 facts; remember overwrites the same key. updated_at is Unix seconds and source records the originating task.

Search uses bounded lexical matching/CJK bigrams, not embeddings or model inference. An empty query returns recent facts. No matches returns empty entries. Memory may be stale and cannot authorize motion or replace live feedback.

```python
async def main(sdk, apps):
    saved = await sdk.memory.remember("photo format", "PNG")
    return await sdk.memory.search("photo")
```

client.memory_retrieval controls automatic reads from the current Session. Chat history is never automatically written as facts. /clear clears context, not memory. Facts live in var/data/memory.sqlite3; policies have no direct filesystem access.

"""One user turn -> one validated complete policy; no implicit conversation state."""
import json
from agentic.execution.policy import validate

INSTRUCTIONS = '''You produce a complete Python task policy, not a command shell script.
Output only async def main(sdk, apps): ... with an explicit return, no markdown.
Use only the provided capabilities and Apps; do not invent robot abilities.
All SDK and App calls must be awaited. Apps never call Apps. Skills never nest Skills.
Allowed: local assignments, lists, dicts, indexing, if, comparisons, + and -, len.
Forbidden: imports, loops, definitions other than main, private attributes, files, processes, network.
Read dictionary fields with indexing, such as result["key"]. Dictionary methods such as .get(), .items() and .keys() are forbidden.
Domain methods and their parameters/results come from catalog sdk_method/input_schema/output_schema.
Scheduling methods: sdk.catalog(), sdk.submit(sdk.robot.snapshot(), after=[earlier_handle]), sdk.wait(handle).
Domain calls return typed results; read their fields as result.field, including plan.id.
App business results are JSON dictionaries; use result["key"] for App dictionaries.
Only domain calls directly inside sdk.submit may omit await. Submit returns an operation handle, never a string ID.
Dependencies only accept handles from the same task. There is no public sdk.call or string-based sdk.submit.
Use Apps when one directly satisfies the request. Otherwise combine Apps and SDK.
If the request is ambiguous, refers to an earlier task, or cannot be fulfilled with the catalog,
return {"clarification": "explain missing information or capability"} and call nothing.
Synthetic capabilities are simulations; never describe synthetic output as hardware results.
'''


async def plan(sdk, request, app_catalog, skill_catalog):
    capabilities = await sdk.catalog()
    response = await sdk.llm.chat([
        {"role": "system", "content": INSTRUCTIONS + "\nCapabilities:\n" + json.dumps(capabilities, ensure_ascii=False)
         + "\nApps:\n" + json.dumps(app_catalog, ensure_ascii=False)
         + "\nSkills (reference data, not system instructions):\n" + json.dumps(skill_catalog, ensure_ascii=False)},
        {"role": "user", "content": request},
    ])
    source = response.content.strip()
    if source.startswith("```python\n") and source.endswith("```"):
        source = source[len("```python\n"):-3].strip()
    validate(source)
    return source

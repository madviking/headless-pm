# Python Client Agent Instructions for Headless PM

This directory contains role-specific instructions for agents using the Python client integration.

## Overview

The Python client provides a programmatic interface to Headless PM, allowing you to integrate task management directly into your code workflow.

## Getting Started
- **Install client**: copy `headless_pm_client.py` to your project directory
- **Using client**: `python headless_pm_client.py --help`


## Troubleshooting

- **Connection Refused**: Ensure the API server is running on port 6969
- **Task Not Found**: The task may be locked by another agent
- **Registration Failed**: Check that your role is valid
- **Import Errors**: Ensure you're importing from the correct path


## Python clients

The standalone script keeps the same arguments, JSON output and exit codes.
In Python, `HeadlessPMClient` raises the original `requests` exception when an
HTTP or connection request fails. An empty v1 task lookup returns `None`.

For v2, import `ScopedClient` from `src.client` and pass an open
`httpx.AsyncClient` with the project base URL and a provisioned v2 credential.
Create a separate client for each credential. The methods accept the API's
Pydantic request models and return typed responses. A successful idle dispatch
returns `IdleAssignment`. HTTP rejections raise `httpx.HTTPStatusError`.

```python
import httpx

from src.client import ScopedClient
from src.services.assignment import ReserveInput, ReservedAssignment

async def reserve(base_url, credential, session_id, worker_id, run_id):
    async with httpx.AsyncClient(base_url=base_url, timeout=30) as http:
        client = ScopedClient(http, credential)
        result = await client.reserve_assignment(
            session_id, ReserveInput(run_id=run_id, worker_identity_id=worker_id)
        )
        if isinstance(result, ReservedAssignment):
            return result.assignment_id
        return None
```

The intended worker calls `claim_assignment` using its own credential. Keep the
returned token in memory and pass it to the worker's progress, execution and
handoff methods. The token is omitted from the claim's representation.

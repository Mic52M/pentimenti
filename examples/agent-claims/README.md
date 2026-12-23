# Example: checking what an agent's commit claims

`base/app.py` is a small FastAPI shop. `head/app.py` is the same app after an agent's commit:

> Require an API token on /orders and /live.
> Requests to /orders and the /live WebSocket without the token are now refused with 401. Nothing else changes.

`test_claims.py` turns each sentence into a scenario with a declared expectation. Run it:

```sh
pip install pentimenti pytest fastapi httpx sqlalchemy
PYTHON=python ./run.sh
```

pentimenti finds that two of the three claims are false:

- The `/live` WebSocket is **not** refused. The token check is a `BaseHTTPMiddleware`, which never sees WebSocket connections.
- "Nothing else changes" is false. The bulk discount was dropped: 12 mugs cost 432 before and 480 now.

Both slip past a quick read of the diff. The first one is invisible in the code, because what is missing is a line that was never written.

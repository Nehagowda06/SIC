"""One JSON POST with the standard library, so a model client adds no dependency."""

from __future__ import annotations

import json
import urllib.error
import urllib.request


class ProviderError(RuntimeError):
    """The message is safe to log and show: it never holds the key or the prompt."""


def post_json(url: str, body: dict, headers: dict[str, str], timeout_s: float) -> dict:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as e:
        raise ProviderError(f"the model service answered HTTP {e.code}") from None
    except TimeoutError:
        raise ProviderError(f"no answer within {timeout_s:g} s") from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise ProviderError(f"no answer within {timeout_s:g} s") from None
        raise ProviderError("the model service could not be reached") from None
    except json.JSONDecodeError:
        raise ProviderError("the model service did not answer with JSON") from None

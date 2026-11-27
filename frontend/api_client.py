"""HTTP communication between the frontend and RELAY backend."""

import os

import httpx


API_BASE_URL = os.getenv(
    "RELAY_API_BASE_URL",
    "http://127.0.0.1:8000",
).rstrip("/")


class RelayAPIError(Exception):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def describe_error(detail):
    if isinstance(detail, dict):
        message = detail.get("message", "The request could not be completed.")

        missing = detail.get("missing_fields")
        if missing:
            names = ", ".join(name.replace("_", " ") for name in missing)
            message += f" Missing information: {names}."

        revision = detail.get("current_revision")
        if revision is not None:
            message += f" Current revision: {revision}."

        return message

    if isinstance(detail, list):
        messages = []

        for item in detail:
            if isinstance(item, dict):
                location = item.get("loc", [])
                field = str(location[-1]) if location else "Request"
                messages.append(
                    f"{field}: {item.get('msg', 'Invalid value')}"
                )

        return "; ".join(messages) or "Some supplied values are invalid."

    return str(detail)


def api_request(method, path, payload=None):
    """Make one request. Never automatically retry a state-changing action."""

    try:
        with httpx.Client(
            timeout=httpx.Timeout(180.0, connect=5.0),
            trust_env=False,
        ) as client:
            response = client.request(
                method,
                f"{API_BASE_URL}{path}",
                json=payload,
            )

    except httpx.TimeoutException:
        raise RelayAPIError(
            "The request timed out. A save or confirmation may already "
            "have completed. Refresh the latest state before retrying."
        ) from None

    except httpx.RequestError:
        raise RelayAPIError(
            "Could not reach the RELAY backend. Check that it is running."
        ) from None

    try:
        data = response.json()
    except ValueError:
        raise RelayAPIError(
            "The backend returned an unreadable response.",
            response.status_code,
        ) from None

    if response.is_error:
        detail = (
            data.get("detail", "The request failed.")
            if isinstance(data, dict)
            else data
        )
        raise RelayAPIError(
            describe_error(detail),
            response.status_code,
        )

    return data
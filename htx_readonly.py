"""Read ETH-USDT cross-margin positions using a read-only HTX API key."""
import base64
import getpass
import hashlib
import hmac
import json
import sys
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen

HOST = "api.hbdm.com"
PATH = "/linear-swap-api/v1/swap_cross_position_info"
CONTRACT = "ETH-USDT"


def signed_query(access_key, secret, timestamp):
    parameters = {
        "AccessKeyId": access_key,
        "SignatureMethod": "HmacSHA256",
        "SignatureVersion": "2",
        "Timestamp": timestamp,
    }
    query = urlencode(sorted(parameters.items()), quote_via=quote)
    message = "\n".join(("POST", HOST, PATH, query))
    signature = hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest()
    return query + "&" + urlencode({"Signature": base64.b64encode(signature)}, quote_via=quote)


def positions(access_key, secret):
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    query = signed_query(access_key, secret, timestamp)
    request = Request(
        f"https://{HOST}{PATH}?{query}",
        data=json.dumps({"contract_code": CONTRACT}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as result:
            payload = json.load(result)
    except HTTPError as error:
        raise ValueError(f"HTX HTTP {error.code}") from None
    except URLError:
        raise ValueError("HTX connection failed") from None
    if payload.get("status") != "ok":
        code = payload.get("err_code", payload.get("err-code"))
        raise ValueError(f"HTX rejected the query (code {code if type(code) is int else 'unknown'})")
    rows = payload["data"]
    if not isinstance(rows, list):
        raise ValueError("Unexpected HTX response format")
    return [
        {name: row.get(name) for name in ("contract_code", "direction", "volume", "available", "cost_open")}
        for row in rows if row.get("contract_code") == CONTRACT
    ]


def main():
    if not sys.stdin.isatty():
        print("Run in an interactive terminal to enter credentials privately.", file=sys.stderr)
        return 1
    access_key = getpass.getpass("HTX read-only API access key: ").strip()
    secret = getpass.getpass("HTX read-only API secret: ").strip()
    if not access_key or not secret:
        print("Both credentials are required.", file=sys.stderr)
        return 1
    try:
        print(json.dumps({"contract": CONTRACT, "positions": positions(access_key, secret)}, indent=2))
    except (ValueError, KeyError, TypeError) as error:
        print(f"Position check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

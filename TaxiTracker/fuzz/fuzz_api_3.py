import json
import os
import sys

import atheris
import django

from collections import Counter

STATS = Counter()


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

os.environ["DJANGO_SETTINGS_MODULE"] = "TaxiTracker.settings"
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["FUZZING"] = "1"

django.setup()

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.test import Client

settings.ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

TOKEN_URL = "/api/v1/token/"
DETAIL_URL = "/api/v1/vehicles/{pk}/"

USERNAME = os.environ["FUZZ_USERNAME"]
PASSWORD = os.environ["FUZZ_PASSWORD"]
VEHICLE_PK = os.environ["FUZZ_VEHICLE_PK"]

client = Client()
JWT_TOKEN = None


def get_jwt_token():
    response = client.post(
        TOKEN_URL,
        data={"username": USERNAME, "password": PASSWORD},
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Failed to obtain JWT: "
            f"{response.status_code} {response.content[:1000]!r}"
        )

    return response.json()["access"]


def request_with_jwt(method, url, **kwargs):
    global JWT_TOKEN

    if JWT_TOKEN is None:
        JWT_TOKEN = get_jwt_token()

    response = getattr(client, method)(
        url,
        HTTP_AUTHORIZATION=f"Bearer {JWT_TOKEN}",
        **kwargs,
    )

    if response.status_code == 401:
        JWT_TOKEN = get_jwt_token()
        response = getattr(client, method)(
            url,
            HTTP_AUTHORIZATION=f"Bearer {JWT_TOKEN}",
            **kwargs,
        )

    return response


def check_no_server_error(response, action, payload=None):
    if response.status_code >= 500:
        raise AssertionError(
            f"{action}: HTTP {response.status_code}; "
            f"payload={payload!r}; "
            f"response={response.content[:1000]!r}"
        )


def make_payload(provider, original):
    generators = {
        "plate_number": lambda: provider.PickValueInList([
            "",
            "A123AA77",
            "B456BB777",
            "X" * 9,
            "X" * 10,
            provider.ConsumeUnicodeNoSurrogates(20),
            None,
            123,
        ]),
        "prod_date": lambda: provider.PickValueInList([
            "1958-02-13",
            "2020-02-29",
            "2023-02-29",
            "0001-01-01",
            "9999-12-31",
            "",
            provider.ConsumeUnicodeNoSurrogates(20),
            None,
        ]),
        "odometer": lambda: provider.PickValueInList([
            -1, 0, 1, 999_999, 1_000_000, 1_000_001,
            provider.ConsumeIntInRange(-2_000_000, 2_000_000),
            "100", "invalid", None,
        ]),
        "price": lambda: provider.PickValueInList([
            -1, 0, 1, 9_999_999, 10_000_000, 10_000_001,
            provider.ConsumeIntInRange(-20_000_000, 20_000_000),
            "100", "invalid", None,
        ]),
        "color": lambda: provider.PickValueInList([
            "", "Black", "Желто-зеленый",
            "X" * 100, "X" * 101,
            provider.ConsumeUnicodeNoSurrogates(120),
            None, 123,
        ]),
        "brand": lambda: provider.PickValueInList([
            original["brand"],
            -1, 0, 1_000_000,
            provider.ConsumeIntInRange(-1_000_000, 1_000_000),
            None, "invalid",
        ]),
    }

    fields = list(generators)

    # Чаще меняем одно поле, иногда проверяем взаимодействие двух-трёх.
    count = provider.PickValueInList([1, 1, 1, 2, 3])
    payload = {}

    for _ in range(count):
        field = provider.PickValueInList(fields)
        payload[field] = generators[field]()

    return payload


@atheris.instrument_func
def TestOneInput(data: bytes):
    provider = atheris.FuzzedDataProvider(data)
    url = DETAIL_URL.format(pk=VEHICLE_PK)
    cache_key = f"vehicle:resp:{VEHICLE_PK}"

    cache.delete(cache_key)

    try:
        with transaction.atomic():
            before = request_with_jwt("get", url)
            check_no_server_error(before, "GET before PATCH")

            original = before.json()
            payload = make_payload(provider, original)
            STATS["iterations"] += 1

            for field in payload:
                STATS[f"field:{field}"] += 1

            patch = request_with_jwt(
                "patch",
                url,
                data=json.dumps(payload),
                content_type="application/json",
            )
            STATS[f"PATCH:{patch.status_code}"] += 1

            if STATS["iterations"] % 1000 == 0:
                print(f"FUZZ STATS after {STATS['iterations']} inputs: {dict(STATS)}")
            check_no_server_error(patch, "PATCH", payload)

            if patch.status_code == 200:
                cache.delete(cache_key)

                get_after = request_with_jwt("get", url)
                check_no_server_error(get_after, "GET after PATCH", payload)

                if get_after.status_code != 200:
                    raise AssertionError(
                        f"GET after PATCH: {get_after.status_code}; "
                        f"payload={payload!r}"
                    )

                if get_after.json() != patch.json():
                    raise AssertionError(
                        f"PATCH and uncached GET differ:\n"
                        f"payload={payload!r}\n"
                        f"PATCH={patch.json()!r}\n"
                        f"GET={get_after.json()!r}"
                    )

            elif patch.status_code not in (400, 404):
                raise AssertionError(
                    f"Unexpected PATCH status {patch.status_code}; "
                    f"payload={payload!r}; body={patch.content[:500]!r}"
                )

            transaction.set_rollback(True)

    finally:
        cache.delete(cache_key)


def main():
    global JWT_TOKEN

    JWT_TOKEN = get_jwt_token()
    print("Obtained JWT successfully")
    print(f"Fuzzing: {DETAIL_URL.format(pk=VEHICLE_PK)}")

    url = DETAIL_URL.format(pk=VEHICLE_PK)
    cache.delete(f"vehicle:resp:{VEHICLE_PK}")
    preflight = request_with_jwt("get", url)

    if preflight.status_code != 200:
        raise SystemExit(
            f"Vehicle preflight failed: GET {url} -> "
            f"{preflight.status_code}; {preflight.content[:500]!r}"
        )

    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
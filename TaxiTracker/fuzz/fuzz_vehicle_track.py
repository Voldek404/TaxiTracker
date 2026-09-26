import atexit
import json
import os
import sys
from collections import Counter

import atheris
import django


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

os.environ["DJANGO_SETTINGS_MODULE"] = "TaxiTracker.settings"
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["FUZZING"] = "1"

django.setup()

from django.conf import settings
from django.core.cache import cache
from django.test import Client

settings.ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

TOKEN_URL = "/api/v1/token/"
TRACK_URL = "/api/v1/vehicle-track/"

USERNAME = os.environ["FUZZ_USERNAME"]
PASSWORD = os.environ["FUZZ_PASSWORD"]

# Optional: ID of a vehicle with track points accessible to this manager.
KNOWN_VEHICLE_ID = os.environ.get("FUZZ_VEHICLE_PK")

client = Client()
JWT_TOKEN = None
STATS = Counter()


def get_jwt_token():
    response = client.post(
        TOKEN_URL,
        data={"username": USERNAME, "password": PASSWORD},
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"JWT request failed: {response.status_code} "
            f"{response.content[:500]!r}"
        )

    return response.json()["access"]


def get_with_jwt(params):
    global JWT_TOKEN

    if JWT_TOKEN is None:
        JWT_TOKEN = get_jwt_token()

    response = client.get(
        TRACK_URL,
        data=params,
        HTTP_AUTHORIZATION=f"Bearer {JWT_TOKEN}",
    )

    if response.status_code == 401:
        JWT_TOKEN = get_jwt_token()
        response = client.get(
            TRACK_URL,
            data=params,
            HTTP_AUTHORIZATION=f"Bearer {JWT_TOKEN}",
        )

    return response


def make_params(provider):
    case = provider.ConsumeIntInRange(0, 9)

    if case <= 7:          # 80%: accessible car
        vehicle_id = KNOWN_VEHICLE_ID
    elif case == 8:        # 10%: missing ID
        vehicle_id = None
    else:                  # 10%: invalid ID
        vehicle_id = provider.PickValueInList(["", "abc", "-1"])

    params = {
        "type": provider.PickValueInList(["json", "geojson", "", "xml"]),
    }

    if vehicle_id is not None:
        params["vehicle_id"] = vehicle_id

    # Dates remain optional, as required by the API's business logic.
    # When supplied, start with a reasonably narrow known range.
    if provider.ConsumeBool():
        params["start"] = provider.PickValueInList([
            "2026-09-01T00:00:00Z",
            "not-a-date",
            provider.ConsumeUnicodeNoSurrogates(25),
        ])

    if provider.ConsumeBool():
        params["end"] = provider.PickValueInList([
            "2026-09-02T00:00:00Z",
            "not-a-date",
            provider.ConsumeUnicodeNoSurrogates(25),
        ])

    return params


def cache_key_for_current_user(params):
    # Matches VehicleTrackAPIView.get_cache_key().
    # Obtain the authenticated user ID once, rather than guessing it.
    return (
        f"track:{USER_ID}:"
        f"{params.get('vehicle_id')}:"
        f"{params.get('start')}:"
        f"{params.get('end')}:"
        f"{params.get('type')}"
    )


def check_response(response, params, phase):
    STATS[f"{phase}:{response.status_code}"] += 1

    vehicle_id = params.get("vehicle_id")
    valid_known_car = (
        KNOWN_VEHICLE_ID is not None
        and vehicle_id == KNOWN_VEHICLE_ID
    )

    if valid_known_car:
        allowed_statuses = {200}
    elif not vehicle_id:
        allowed_statuses = {400}
    else:
        allowed_statuses = {400, 404, 200}

    if response.status_code not in allowed_statuses:
        raise AssertionError(
            f"{phase}: unexpected HTTP {response.status_code}; "
            f"params={params!r}; body={response.content[:1000]!r}"
        )

    body = response.json()

    # Error responses have a different shape from track data.
    if response.status_code != 200:
        return body

    if params.get("type") == "geojson":
        if (
            not isinstance(body, dict)
            or body.get("type") != "FeatureCollection"
            or not isinstance(body.get("features"), list)
        ):
            raise AssertionError(
                f"{phase}: invalid GeoJSON; params={params!r}; body={body!r}"
            )
    else:
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("results"), list)
            or body.get("count") != len(body["results"])
        ):
            raise AssertionError(
                f"{phase}: invalid list; params={params!r}; body={body!r}"
            )

    return body


@atheris.instrument_func
def TestOneInput(data: bytes):
    provider = atheris.FuzzedDataProvider(data)
    params = make_params(provider)
    key = cache_key_for_current_user(params)

    STATS["iterations"] += 1
    STATS[f"type:{params.get('type', '<absent>')}"] += 1

    # Ensure the first request takes the fresh path.
    cache.delete(key)

    try:
        first = get_with_jwt(params)
        first_body = check_response(first, params, "fresh")

        # For JSON, this should exercise the cache-hit path.
        # The GeoJSON branch in your view does not cache its response.
        second = get_with_jwt(params)
        second_body = check_response(second, params, "repeat")

        if first_body != second_body:
            raise AssertionError(
                f"Repeated GET changed its response:\n"
                f"params={params!r}\n"
                f"first={first_body!r}\n"
                f"second={second_body!r}"
            )

    finally:
        cache.delete(key)

    if STATS["iterations"] % 1000 == 0:
        print(f"FUZZ STATS: {dict(STATS)}")


def main():
    global JWT_TOKEN, USER_ID

    JWT_TOKEN = get_jwt_token()

    # Resolve the real user ID through Django's authenticated user model.
    # This matches the user ID used by the view's cache key.
    from django.contrib.auth import authenticate

    user = authenticate(username=USERNAME, password=PASSWORD)
    if user is None:
        raise SystemExit("Could not resolve the authenticated test user")

    USER_ID = user.pk

    print(f"JWT obtained; fuzzing {TRACK_URL} as user {USER_ID}")
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


atexit.register(lambda: print(f"FINAL FUZZ STATS: {dict(STATS)}"))

if __name__ == "__main__":
    main()
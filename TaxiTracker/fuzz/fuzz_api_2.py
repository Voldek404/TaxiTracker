import json
import os
import sys

import atheris
import django

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

# Django settings
os.environ["DJANGO_SETTINGS_MODULE"] = "TaxiTracker.settings"
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["FUZZING"] = "1"

django.setup()

from django.conf import settings

settings.ALLOWED_HOSTS = [
    "testserver",
    "localhost",
    "127.0.0.1",
]

from django.test import Client


BASE_URL = "/api/v1/vehicles/"
TOKEN_URL = "/api/v1/token/"

USERNAME = os.environ["FUZZ_USERNAME"]
PASSWORD = os.environ["FUZZ_PASSWORD"]

client = Client()


def get_jwt_token():
    response = client.post(
        TOKEN_URL,
        data={
            "username": USERNAME,
            "password": PASSWORD,
        },
    )

    if response.status_code != 200:
        raise RuntimeError(
            f"Failed to obtain JWT: "
            f"{response.status_code} {response.content!r}"
        )

    return response.json()["access"]


JWT_TOKEN = get_jwt_token()


def fuzz_request(method, url, **kwargs):
    global JWT_TOKEN

    headers = {
        "HTTP_AUTHORIZATION": f"Bearer {JWT_TOKEN}",
    }

    response = getattr(client, method)(
        url,
        **kwargs,
        **headers,
    )

    # JWT протух — получаем новый и повторяем тот же запрос
    if response.status_code == 401:
        JWT_TOKEN = get_jwt_token()

        headers = {
            "HTTP_AUTHORIZATION": f"Bearer {JWT_TOKEN}",
        }

        response = getattr(client, method)(
            url,
            **kwargs,
            **headers,
        )

    return response


@atheris.instrument_func
def TestOneInput(data: bytes):
    provider = atheris.FuzzedDataProvider(data)

    payload = {
        "plate_number": "A123AA178",
        "prod_date": "2020-01-01",
        "odometer": 100000,
        "price": 1000000,
        "color": "black",
        "brand": 5,
    }

    field = provider.ConsumeIntInRange(0, 5)

    if field == 0:
        payload["plate_number"] = provider.ConsumeString(20)

    elif field == 1:
        payload["prod_date"] = provider.ConsumeString(20)

    elif field == 2:
        payload["odometer"] = provider.ConsumeIntInRange(
            -1_000_000,
            1_000_000,
        )

    elif field == 3:
        payload["price"] = provider.ConsumeIntInRange(
            -1_000_000_000,
            1_000_000_000,
        )

    elif field == 4:
        payload["color"] = provider.ConsumeString(50)

    elif field == 5:
        payload["brand"] = provider.ConsumeIntInRange(
            -1000,
            1000000,
        )

    response = fuzz_request(
        "post",
        BASE_URL,
        data=json.dumps(payload),
        content_type="application/json",
    )

    if response.status_code == 201:
        print("CREATED:", payload)

    if response.status_code >= 500:
        raise RuntimeError(
            f"HTTP {response.status_code}\n"
            f"payload={payload!r}\n"
            f"response={response.content[:1000]!r}"
        )


def main():
    print("Obtained JWT successfully")
    print(f"Fuzzing POST: {BASE_URL}")

    atheris.Setup(
        sys.argv,
        TestOneInput,
    )

    atheris.Fuzz()


if __name__ == "__main__":
    main()
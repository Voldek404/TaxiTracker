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


BASE_URL = "/api/v1/vehicle-track/"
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

    # JWT протух — получаем новый и повторяем запрос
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

    # Генерируем vehicle_id.
    vehicle_id = str(
        provider.ConsumeIntInRange(
            -1_000_000,
            1_000_000,
        )
    )

    # Генерируем даты.
    start = provider.ConsumeUnicodeNoSurrogates(50)
    end = provider.ConsumeUnicodeNoSurrogates(50)

    # type влияет на ветку сериализации.
    type_values = [
        "geojson",
        "json",
        "",
        "xml",
        "garbage",
        "GEOJSON",
        "JSON",
    ]

    type_value = type_values[
        provider.ConsumeIntInRange(0, len(type_values) - 1)
    ]

    response = fuzz_request(
        "get",
        BASE_URL,
        data={
            "vehicle_id": vehicle_id,
            "start": start,
            "end": end,
            "type": type_value,
        },
    )

    # HTTP 5xx считаем неожиданной ошибкой приложения.
    if response.status_code >= 500:
        raise RuntimeError(
            f"HTTP {response.status_code}\n"
            f"vehicle_id={vehicle_id!r}\n"
            f"start={start!r}\n"
            f"end={end!r}\n"
            f"type={type_value!r}\n"
            f"response={response.content[:1000]!r}"
        )


def main():
    print("Obtained JWT successfully")
    print(f"Fuzzing: {BASE_URL}")

    list_response = request_with_jwt("get", "/api/v1/vehicles/")
    print("LIST:", list_response.status_code, list_response.content[:1500])

    detail_url = DETAIL_URL.format(pk=VEHICLE_PK)
    detail_response = request_with_jwt("get", detail_url)
    print("DETAIL:", detail_url, detail_response.status_code,
          detail_response.content[:500])

    if detail_response.status_code != 200:
        raise SystemExit(
            "Укажи FUZZ_VEHICLE_PK машины, доступной этому менеджеру, "
            "и проверь DETAIL_URL в urls.py"
        )

    atheris.Setup(
        sys.argv,
        TestOneInput,
    )

    atheris.Fuzz()


if __name__ == "__main__":
    main()
from confluent_kafka import Producer
import json
import os


if os.getenv("FUZZING") == "1":
    producer = None
else:
    producer = Producer({
        "bootstrap.servers": "localhost:9092"
    })


def send_location(data):

    producer.produce(
        "vehicle.locations",
        json.dumps(data).encode()
    )

    producer.flush()
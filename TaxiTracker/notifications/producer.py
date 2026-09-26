from confluent_kafka import Producer
import os

if os.getenv("FUZZING") == "1":
    producer = None
else:
    producer = Producer({
        "bootstrap.servers": "localhost:9092"
    })

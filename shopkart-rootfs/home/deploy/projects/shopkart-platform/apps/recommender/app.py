"""ShopKart recommender - Flask. Run: flask --app app run  |  gunicorn -c gunicorn.conf.py app:app"""
import logging
import os
import random
import time

from flask import Flask, jsonify

app = Flask(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [recommender] %(message)s")
CATALOG = [{"id": i, "name": n} for i, n in enumerate(["USB-C Hub", "Air Fryer", "Yoga Mat", "4K Monitor", "Backpack"], 1)]
LATENCY_MS = int(os.getenv("CHAOS_LATENCY_MS", "0"))      # inject latency for timeout practice


@app.get("/health")
def health():
    return {"status": "UP"}


@app.get("/recommendations/<user_id>")
def recommend(user_id):
    if LATENCY_MS:
        time.sleep(LATENCY_MS / 1000)
    picks = random.sample(CATALOG, k=3)
    app.logger.info("recommendations user=%s items=%s", user_id, [p["id"] for p in picks])
    return jsonify({"userId": user_id, "items": picks})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)

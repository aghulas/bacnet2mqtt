FROM python:3.12-slim

WORKDIR /sim

RUN pip install --no-cache-dir "bacpypes3>=0.0.100"

COPY sim.py ./sim.py

CMD ["python3", "sim.py"]

FROM python:3.13-slim@sha256:57b29a7c050c4e679e4bea572e14b3965cf4b5839de2da49d55e49ffc4024f39
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /opt/trial
COPY requirements.lock.txt ./requirements.lock.txt
RUN python -m pip install --no-cache-dir --require-hashes --only-binary=:all: -r requirements.lock.txt \
 && groupadd --gid 10001 trial && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin trial
COPY runner.py ./runner.py
COPY tools/state_cli.py ./tools/state_cli.py
COPY tools/database_gate.py ./tools/database_gate.py
COPY src/app/*.py ./src/app/
COPY src/app/*.json ./src/app/
COPY web/*.html web/*.js web/*.css ./web/
COPY web/leader-mobile/*.html web/leader-mobile/*.js web/leader-mobile/*.css ./web/leader-mobile/
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["python", "runner.py"]

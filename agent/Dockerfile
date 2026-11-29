# helpai plug-agent — 젯슨(aarch64)에서 그대로 빌드된다. 빌드 위치는 저장소 맨 위(device/ 를 같이 넣기 위해):
#   docker compose build      (docker-compose.yml 의 build.context = .)
FROM python:3.12-slim

# nmcli: 공장 AP 자동 설정(PROVISION_IFACE). 데몬은 컨테이너에서 돌리지 않고 젯슨의 NetworkManager 에
# D-Bus 로 붙는다(compose 의 system_bus_socket 마운트). 다루는 것은 동글 하나와 임시 프로필 helpai-prov 뿐.
RUN apt-get update && apt-get install -y --no-install-recommends network-manager \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY agent/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY agent/plugagent ./plugagent
COPY device ./device
ENV SCRIPT_PATH=/app/device/helpai-estop.js \
    PYTHONUNBUFFERED=1

CMD ["python", "-m", "plugagent", "serve"]

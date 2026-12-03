# 스마트큐브 API — 젯슨 실험용. compose 의 api 서비스가 이 폴더를 build 한다.
# 젯슨(aarch64)에서 그대로 빌드된다. 중계기(bridge)와 같은 방식.
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# 2026-12-03 칸·높이 설정의 계산 코드(팀원 보정 스튜디오 crop_monitor 복사본, 출처는 crop_monitor/README.md)
COPY crop_monitor ./crop_monitor
ENV PYTHONPATH=/app/crop_monitor/src CROP_MONITOR_ROOT=/app/crop_monitor

# 8000 은 nginx(web) 가 내부망에서 붙는 포트. 호스트로는 내보내지 않는다.
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]

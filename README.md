# Smart Lost Found

**스마트 분실물 보관함** · 클라우드 AIoT 프로젝트 · AI소프트웨어학부 둘둘이 팀 · 2026년 9월~12월

습득자가 키오스크에서 물건을 두 방향으로 찍어 맡기면, 분실자는 웹에서 기억나는 특징으로 물건을 찾고 **처음 맡긴 칸에서 직접 수령**한다.
관리자가 물품의 특징을 일일이 기록하고 주인을 확인하는 부담을 덜기 위해 AI 사진 분석과 소유 확인 문답을 보관함 제어에 연결했다.

| 키오스크에서 두 번째 사진 촬영 | 웹에서 등록 사진 확인 | 보관함 개방을 표시하는 시제품 |
| :---: | :---: | :---: |
| <img src="docs/readme/kiosk-capture.jpg" width="300" alt="빨간 파우치의 방향을 바꿔 촬영하라는 키오스크 안내"> | <img src="docs/readme/ownership-photo.jpg" width="300" alt="파우치 등록 사진과 수령 코드 발급 버튼"> | <img src="docs/readme/locker-led.jpg" width="300" alt="보관함 Pi에 연결한 칸별 LED와 버튼"> |

## 이용 흐름

1. **등록과 보관** — 습득자는 웹 지도에서 가까운 키오스크를 찾는다. 물건의 방향을 바꿔 가며 사진 두 장을 찍으면 AI가 특징을 추출한다. 안내받은 칸에 물건을 넣고 문을 닫아 보관을 마친다.
2. **검색과 소유 확인** — 분실자는 종류·색상·장소 등 기억나는 단서를 문장으로 입력한다. 후보를 구분하는 질문마다 최대 5개의 보기 중 하나를 고른다. 후보가 하나로 좁혀지고 등록 사진까지 확인하면 **8자리 일회성 수령 코드(OTP)**를 받는다.
3. **현장 수령** — 분실자가 해당 키오스크에 코드를 입력하면 물건이 보관된 칸이 열린다. 물건을 꺼내고 문을 닫아 수령을 완료하면 그 칸을 다시 사용할 수 있다.
4. **장치 관리** — 강제 개방이나 물품 실종 경보가 발생하면 해당 키오스크의 등록·수령이 중단된다. 관리자가 현장을 확인하고 미해결 경보마다 조치 내용을 기록하면 운영을 재개한다.

## 팀원과 기여

| 팀원 | 주요 역할 | 구현한 기능과 협업 내용 | 대표 커밋 |
| --- | --- | --- | --- |
| **정건우** | 팀장 · 프론트엔드 | React로 웹 지도와 소유 확인 화면, 키오스크의 촬영·보관·수령 화면을 구현했다. 장치 연동 시험을 거쳐 수령 완료 버튼과 관리자 화면의 장치 상태 표시를 수정했다. | [웹·키오스크][web] · [장치 표시 수정][web-fix] |
| **김선재** [기여 상세](docs/kim-sunjae.md) | 백엔드 · 클라우드 | FastAPI와 PostgreSQL로 등록, S3 사진 저장, 칸 배정, 수령 코드 검증을 구현했다. EC2 자동 배포를 구성하고 MQTT 경보를 관리자 조치와 키오스크 운영 제어에 연결했다. | [칸 배정][deposit] · [자동 배포][deploy] · [관리자 조치][admin] |
| **오정민** | AI 이미지 처리 | Qwen과 Gemini를 비교하고 JPEG 두 장을 함께 전처리하는 모듈을 만들었다. 8개 특징의 JSON 형식을 검증하고, 특징은 한국어로 출력하되 브랜드와 각인은 원문을 유지하도록 했다. | [두 장 분석][photos] · [출력 규격][features] |
| **윤희성** | AI 검색 · 소유 확인 | 사진 분석 모듈을 백엔드에 연결하고, 자연어 단서로 후보를 찾는 검색과 후보별 질문을 구현했다. 답변과 사진 확인 결과에 따라 OTP 발급을 허용하거나 보류하도록 했다. | [분석 연동][inference] · [후보 검색][search] · [사진 확인·OTP][ownership] |
| **정형식** | Raspberry Pi · IoT | 촬영용과 보관함용 Pi의 통신 규약을 설계하고 카메라, LED·버튼, 가상 센서와 MQTT 발행을 구현했다. 실제 Pi 두 대로 경고 전달과 복구 동작을 시험했다. | [카메라][camera] · [LED·버튼][locker] · [MQTT 발행][mqtt] |

## 시스템 구성

![React 화면에서 EC2의 FastAPI를 통해 PostgreSQL, S3, Gemini와 두 Raspberry Pi를 연결하는 구성도. 점선은 MQTT 상태·경고 경로다.](docs/readme/architecture.png)

- **화면과 배포** — 하나의 React 앱에서 웹 포털(`/web`), 현장 키오스크(`/kiosk`), 관리자 화면(`/admin/devices`)을 분리했다. 최종 시연에서는 [Vercel 설정](frontend/vercel.json)으로 `/api` 요청을 EC2의 Nginx와 FastAPI에 전달했다. [EC2 배포 구성](deploy/README.md)은 정적 웹도 함께 제공할 수 있다.
- **사진과 데이터** — 원본은 비공개 S3에 저장한다. 백엔드가 두 사진을 전처리해 Gemini에 보내고, 종류·색상·형태·표면 질감·브랜드·보이는 글자·구조·고유 특징을 검증한다. PostgreSQL에 분석 결과와 보관함 배정, 수령 코드 해시, 경고 이력을 기록한다.
- **장치 제어** — FastAPI가 Tailscale 사설망에서 [HTTP](docs/device-protocol.md)로 촬영 Pi에 사진을 요청하고 보관함 Pi에 개방 명령을 보내거나 문 상태를 조회한다. 두 Pi는 [MQTT](docs/mqtt-protocol.md)로 연결 상태·센서 값·경고를 발행한다. 백엔드가 Mosquitto를 통해 이를 구독하고 화면은 API로 조회한다.

## 구현 과정과 검증 결과

| 시기 | 구현과 검증 |
| --- | --- |
| 9~10월 | 화면 흐름, DB 구조, 장치 통신 규약을 정하고 등록·촬영·칸 배정 API를 구현했다. 카메라 연결 제약을 고려해 [한 대로 두 방향을 촬영](raspberry-pi/docs/decisions/0001-single-camera-two-shots.md)하기로 했다. |
| 11월 초·중순 | 실제 카메라와 웹을 연결하고 [사진 두 장에서 추출한 특징](imageprocess/docs/backend-handoff.md)을 후보 검색과 문답에 활용했다. [합성 물품 100개를 이용한 소유 확인 실험](backend/app/ai_ownership_verification/experiments/results/ownership_claimant_100_20261119.md)에서 보관 중인 90개를 검색 대상으로 삼았다. 11개 시나리오 중 8개는 예상대로 동작했고 3개는 Gemini 호출 오류로 중단됐다. |
| 11월 21~25일 | [실제 Pi 두 대와 EC2 시험](raspberry-pi/docs/experiments/0002-mqtt-alert-test.md)에서 경고 6종을 API와 DB에서 확인했다. 문만 닫으면 빈 칸에도 보관이 완료되던 문제를 고치고, [같은 칸을 다시 열어 보관을 마치는 과정](raspberry-pi/docs/experiments/0003-kiosk-real-pi-test.md)을 재시험했다. |
| 11월 말~12월 1일 | [사진 분석][analysis-job]과 [검색][search-job]을 비동기로 처리해 화면에 진행 상태를 표시했다. 관리자 경보 조치와 [개별 사진 재촬영][retake]을 추가했다. 재촬영에 성공하면 해당 사진만 교체하고 이전 분석 결과를 초기화한다. |

**최종 시연**에서는 빨간 파우치를 1번 칸에 맡기고 웹 문답과 사진 확인을 거쳐 발급받은 코드로 같은 1번 칸을 다시 열었다. 등록 특징과 맞지 않는 답변으로 소유 확인에 실패한 사례에서는 코드를 발급하지 않았다.

### 보관함 경고 6종에 대한 대응

- **보관 누락·미수령** — 문을 연 뒤 수신한 센서 값이 미투입이나 미수령을 나타내면 [완료를 막고 같은 칸을 다시 열 수 있게 한다][reopen]. 유효한 센서 값이 없으면 사용자 확인과 문 닫힘을 기준으로 처리한다.
- **강제 개방·물품 실종** — 키오스크 운영을 중단한다. 물건까지 사라지면 [물품 상태를 `missing`으로 변경][missing]하고 칸 배정을 끝낸 뒤 미사용 코드를 폐기한다.
- **보관함 충격·촬영 상자 내 물품 잔류** — 장치가 감지한 상황을 경고로 기록하고 화면에 표시한다.

> **시제품 범위** · Raspberry Pi 4 두 대와 Camera Module 3를 사용했다. 칸 개방과 닫힘은 LED·버튼으로 표현하고 문·무게·충격은 가상 센서로 재현했다. 실물 잠금장치와 센서의 신뢰성, AI의 실제 분실물 식별 정확도는 별도 검증이 필요하다.

## 개발 문서

| 영역 | 안내 |
| --- | --- |
| 화면과 API | [프론트엔드 실행](frontend/README.md) · [백엔드 실행](backend/README.md) · [기능 명세와 상태 전이](backend/docs/functional-spec.md) · [API 참조](docs/api.md) |
| AI | [이미지 처리](imageprocess/README.md) · [단일 사진 10종 실험](imageprocess/docs/experiments/single-photo-10-cases.md) · [검색과 소유 확인](backend/app/ai_ownership_verification/README.md) |
| 장치와 운영 | [Pi 컨트롤러](raspberry-pi/README.md) · [하드웨어 설계와 배선](raspberry-pi/hardware/README.md) · [설치와 Tailscale 연결](raspberry-pi/deploy/setup.md) · [EC2 배포](deploy/README.md) |

역할과 시연 결과는 2026년 12월 최종보고서 5~7장, 아키텍처 명세서 v1.2, 최종 발표 자료를 바탕으로 정리했다. 구현 기준은 최종보고서에 명시된 [`main` 커밋 `1199280`][retake]이다.

## 실제 장치 연동

<details>
<summary>Tailscale로 연결한 원격 Pi 두 대로 종단 테스트 실행</summary>

두 Pi와 테스트 PC를 같은 Tailscale 네트워크에 연결한다. 아래 주소와 키를 지정하면 로컬 백엔드가 원격 Pi에 촬영과 개방 명령을 보낸다. 시험용 두 칸을 비우고 시작한다.

```bash
E2E_CAPTURE_URL=http://slf-capture:8000 E2E_LOCKER_URL=http://slf-locker:8000 \
E2E_CAPTURE_API_KEY='<촬영 Pi 키>' E2E_LOCKER_API_KEY='<보관함 Pi 키>' \
python -m pytest -q
```

PowerShell에서는 `$env:E2E_CAPTURE_URL="http://slf-capture:8000"`처럼 변수를 먼저 정한 뒤 실행한다.
MagicDNS 이름이 안 되면 Pi에서 `tailscale ip -4`로 본 `100.x.y.z` 주소를 쓴다.

| 환경 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `E2E_CAPTURE_URL`, `E2E_LOCKER_URL` | 없음 | 둘 다 주면 원격 Pi 모드로 돌린다 |
| `E2E_PI_API_KEY` | 로컬 전용 키 | 두 Pi가 같은 키를 쓸 때 |
| `E2E_CAPTURE_API_KEY`, `E2E_LOCKER_API_KEY` | `E2E_PI_API_KEY` | Pi마다 키가 다를 때 |
| `E2E_DOOR_OPEN_SECONDS` | 원격 5, 로컬 1 | Pi의 `PI_FAKE_DOOR_OPEN_SECONDS`와 맞춘다 |
| `E2E_PI_TIMEOUT_SECONDS` | 원격 20, 로컬 10 | 백엔드가 Pi 응답을 기다리는 시간 |
| `E2E_MAX_IMAGE_BYTES` | 원격 10MB, 로컬 1MB | 백엔드가 받는 사진 크기 상한 |
| `E2E_IMAGE_SIZE` | 로컬 `640x480` | 사진 크기를 검사할 값. 원격은 기본적으로 크기를 보지 않는다 |

- 보관함 장애 시험에서는 로컬 Pi 프로세스를 중지한다. 원격 모드에서는 테스트용 백엔드가 사용하지 않는 포트로 요청을 보내도록 한다.
- 원격 Pi는 테스트 사이에 문 상태와 명령 기록이 남는다. 각 테스트는 두 칸의 문이 닫힌 뒤에 시작한다.
- 주소나 키가 틀리면 테스트가 Tailscale과 `PI_API_KEY` 확인 방법을 적어 실패한다.
- Pi 쪽 준비는 [Tailscale 연결](raspberry-pi/deploy/setup.md)을 따른다.

</details>

<details>
<summary>EC2에서 MQTT 상태와 경고 수신 확인</summary>

키오스크 최초 설정 또는 `/kiosk/settings`에서 두 Pi가 연결된 키오스크를 선택한다. 팀의 시험 환경에서는 **Swagger 테스트 키오스크**를 사용했다. 등록하면서 별도 터미널에서 아래 도구로 백엔드 조회 API에 반영된 상태를 확인한다.

```powershell
python tests/manual/watch_ec2_mqtt.py --once       # 두 Pi와 보관함 상태가 이미 수신됐는지 검사
python tests/manual/watch_ec2_mqtt.py              # 등록하는 동안 상태 변경·새 경고 계속 보기
python tests/manual/watch_ec2_mqtt.py --timeout 120
```

접속할 EC2 주소는 `--base-url` 또는 `SLF_BASE_URL`로 지정한다. 여러 키오스크가 연결돼 있으면 `--kiosk`로 대상 ID를 정한다.
이 도구는 백엔드가 구독하는 장치 연결·센서 상태·경고를 보여 준다. MQTT `events` 토픽은 현재
백엔드 구독 대상이 아니므로 촬영/문 이벤트 원문까지 보려면 `raspberry-pi/tools/watch.py`를 쓴다.

</details>

<details>
<summary>실제 Pi와 S3를 연결해 등록과 수령 확인</summary>

**1. 환경 설정**

Pi를 Tailscale로 연결하고, `backend/.env`가 없으면 `backend/.env.example`을 복사한다. PostgreSQL 접속 정보와 아래 값을 설정한다. 자격증명과 API 키는 저장소에 올리지 않는다.

```dotenv
LOCAL_DEVELOPMENT=true
DEV_FAKE_DEVICE=false
COMMAND_TTL_SECONDS=30
PI_TIMEOUT_SECONDS=20
MAX_IMAGE_BYTES=10485760
PREVIEW_TTL_SECONDS=60
RETURN_CODE_TTL_SECONDS=600
S3_BUCKET=<버킷 이름>
S3_REGION=ap-northeast-2
PI_DEVICES={"00000000-0000-0000-0000-000000000001":{"capture_url":"http://100.x.x.x:8000","capture_api_key":"<촬영 Pi 키>","locker_url":"http://100.y.y.y:8000","locker_api_key":"<보관함 Pi 키>"}}
```

`PI_DEVICES`의 키는 키오스크 ID다. 시드가 만드는 개발용 키오스크는 `00000000-0000-0000-0000-000000000001`이다.
주소는 Pi에서 `tailscale ip -4`로 본 값을 쓴다. AWS 자격증명은 boto3의 환경변수나 프로필을 쓴다.

실제 사진 분석과 검색까지 확인하려면 `GEMINI_API_KEY`와 `GEMINI_MODEL`도 설정한다.

**2. 로컬 DB와 백엔드 실행**

저장소 루트에서 PostgreSQL을 먼저 시작한다. DB가 준비되면 마이그레이션과 개발용 데이터 생성을 진행한다.

```powershell
docker compose --env-file backend/.env up -d --wait db
$env:DB_HOST = "127.0.0.1"
Push-Location backend
python -m alembic upgrade head
python -m app.seed_local
Pop-Location
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

**3. 사진 저장 확인**

다른 터미널에서 아래 명령을 실행하면 촬영 Pi에 연속으로 두 번 촬영을 요청한다. S3의 크기·Content-Type을 DB 기록과 대조하고 서명 URL로 내려받은 JPEG를 확인한다. 이 단계에는 Gemini와 보관함 Pi가 필요 없다.

```powershell
python tests/manual/check_deposit_flow.py --shots-only
```

**4. 웹에서 등록부터 수령까지 확인**

저장소 루트에서 프론트엔드를 로컬 백엔드에 연결한다.

```powershell
Set-Location frontend
npm ci
$env:SLF_API_TARGET = "http://127.0.0.1:8000"
npm run dev
```

개발 서버의 `/kiosk`에서 개발용 키오스크를 선택하고 새 등록을 시작한다. 두 장을 촬영하고 분석이 끝나면 안내된 칸에 보관한다. `/web`에서 같은 물품을 찾아 발급받은 코드를 `/kiosk`에 입력해 수령한다. 개발용 칸은 두 개이므로 모두 사용 중이면 `NO_AVAILABLE_LOCKER`가 발생한다.

API를 직접 확인하려면 `http://127.0.0.1:8000/docs`와 [요청·응답 명세](docs/api.md)를 참고한다. `check_deposit_flow.py`의 전체 보관 및 `--pickup` 모드는 비동기 분석 완료를 기다리지 않는다. `--pickup`은 소유 문답을 생략하고 로컬 DB에서 시험용 코드를 직접 발급한다.

</details>

[web]: https://github.com/CloudAIoT/smart-lost-found/commit/b7d76e7e513733ccbb52a320871b4b330a2fa147
[web-fix]: https://github.com/CloudAIoT/smart-lost-found/commit/920b380664e113e63fa3b182ca3b971995403a27
[deposit]: https://github.com/CloudAIoT/smart-lost-found/commit/cfc692f9eddbf5045bb81f1efe2a447db462c44f
[deploy]: https://github.com/CloudAIoT/smart-lost-found/commit/6196e6ee5b9e921458f12475a66b64509cf72160
[admin]: https://github.com/CloudAIoT/smart-lost-found/commit/72a45e76e5a127868a1fad04a4b725fcb812b805
[photos]: https://github.com/CloudAIoT/smart-lost-found/commit/51ea1d8eee4d24aa63c570e97bff1ecdab280df6
[features]: https://github.com/CloudAIoT/smart-lost-found/commit/e9431bf637f59fc6d460c96fc0ad88e4fb71f68b
[inference]: https://github.com/CloudAIoT/smart-lost-found/commit/1e530b21d824051861c741dbd3feb89cc1b2cc06
[search]: https://github.com/CloudAIoT/smart-lost-found/commit/4e5445b9376ca0ccfc29d2811ba7b364b7392fbf
[ownership]: https://github.com/CloudAIoT/smart-lost-found/commit/c1850ca4139605f24108ffe8402dbbf8385f575f
[camera]: https://github.com/CloudAIoT/smart-lost-found/commit/f481e0607bc5079ee58b892dd111596598f742ee
[locker]: https://github.com/CloudAIoT/smart-lost-found/commit/53f33f54a8f86e1bb0f7400a12d48655a5472f92
[mqtt]: https://github.com/CloudAIoT/smart-lost-found/commit/2fb2b7280986ee20472546b6186bcec157728d0e
[analysis-job]: https://github.com/CloudAIoT/smart-lost-found/commit/5b846eddee62912744af2715fbbce2775ef61d0f
[search-job]: https://github.com/CloudAIoT/smart-lost-found/commit/66b1ad7d4090f99cca0d14934bf3e149f4232e1a
[retake]: https://github.com/CloudAIoT/smart-lost-found/commit/1199280ba65442e960f24df24aa782958eaffe2e
[reopen]: https://github.com/CloudAIoT/smart-lost-found/commit/8a918c2dd27a9d3cd6b0c725c5b3398e61c97c46
[missing]: https://github.com/CloudAIoT/smart-lost-found/commit/ca64c5b59a4287616c68863897760af521ce59bf

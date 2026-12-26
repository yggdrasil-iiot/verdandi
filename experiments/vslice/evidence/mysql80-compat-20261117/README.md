# R23 MySQL 8.0 호환 근거
- `runs/r23-mysql80-1`: core_check 출력, 파트 로그, 수집기 로그, `core-check.log`를 포함함. [관측]
- `observations/versions-and-warnings.txt`: 버전 식별값과 경고 로그 관측 내용을 기록함. [관측]
- `scripts/manifest.py`: 무결성 확인 및 매니페스트 생성용 스크립트임. [관측]
- `MANIFEST.json`: 디렉터리 내 파일들의 무결성 검증 목록임. [관측]

## 재현
1. Docker Hub에서 `mysql:8.0` 이미지를 내려받는다. [결정]
2. 실행 중인 `8.4` 컨테이너를 중지하고 이름을 변경한다. [결정]
3. `VERDANDI_MYSQL_IMAGE=mysql:8.0 python experiments/cdc/engine_mysql.py up` 명령을 실행한다. [결정]
4. `python experiments/vslice/mes_env_mysql.py up` 명령을 실행한다. [결정]
5. `python experiments/vslice/core_check.py <out-dir> --bin-dir <bin-dir> --engine mysqlmes` 명령을 실행한다. [결정]
6. `8.0` 컨테이너를 중지하고 원래 `8.4` 컨테이너 이름을 복원한다. [결정]
7. `python experiments/vslice/evidence/mysql80-compat-20261117/scripts/manifest.py --verify` 명령을 실행한다. [결정]

# Oracle 수집기 원천 연결 TLS (2026-11-13)

## 0. 문서 성격
- 작성 일자는 2026-11-13이다.
- 문서 분류는 등록 외다.
- 본 문서는 `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md` 2절 4단계 "수집기의 원천 연결 TLS 적용 및 보안 기본값 강제"의 이행 내역을 기록한다.
- 완료 기준은 "비-TLS 기본 접속 거부 확인"이다.

## 1. 요약
- `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`의 원천 연결(시작 확인용 JDBC 질의 및 Debezium 커넥터) 전반에 TCPS 기반 TLS 연결을 적용했다.
- 보안 기본값으로 `ssl_mode=verify_identity`를 강제하여 신뢰 저장소(`ssl_truststore`) 검증과 리스너 인증서의 호스트명 일치를 요구하도록 설정했다.
- Oracle thin 드라이버 특성상 신뢰 저장소 없는 TLS 모드는 지원되지 않으므로 검증 없는 "required" 모드가 없으며 일반 TCP로의 폴백도 존재하지 않는다.
- 원천 측(Oracle Free 컨테이너)은 자체 환경 내 `orapki` 실행 제약으로 인해 호스트에서 `oraclepki` 라이브러리로 지갑을 생성하여 주입하고 리스너에 TCPS 포트(2484)를 구성한 후, TCP 릴레이(`verdandi-prot-oracle-tcps`)를 통해 127.0.0.1:58241 포트로 종단 간 TLS 연결을 구성했다.
- 거부 확인(확인 2)에서 기본 모드의 비-TLS 포트 접속, 신뢰 저장소 누락, 호스트명 불일치, 타 자체 서명 인증서 사용 시 기동이 즉시 거부되고 비-TLS 세션이 수립되지 않음을 확인했다.
- TCPS 기반 수집기 전체 동작 확인(확인 1)에서 초기 적재, 프로세스 종료 및 재기동, redo GAP 동기화, 유휴 상태 등 모든 단계가 `state_equal=true`로 정상 통과했다.

## 2. 설계
- `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`는 원천으로 향하는 두 연결(시작 확인 JDBC 질의 및 Debezium 커넥터) 모두에서 TCPS를 통해 원천에 연결한다. Debezium 커넥터에는 TCPS 기술자가 포함된 `database.url`과 `driver.javax.net.ssl.trustStore*` 속성으로 전달된다.
- `ssl_mode` 설정값 및 동작 방식은 다음과 같다.
  - `verify_identity`: 기본값이다. TCPS를 사용하며, `ssl_truststore`에 대해 리스너 인증서를 검증하고 `SSL_SERVER_DN_MATCH=TRUE`를 통해 호스트명을 검증한다.
  - `verify_ca`: TCPS를 사용하며, 인증서 유효성은 검증하지만 호스트명 일치는 검증하지 않는다.
  - `disabled`: 일반 TCP를 사용하며, 로컬 컨테이너 전용의 명시적 선택지다.
- Oracle thin 드라이버는 신뢰 저장소 없는 TLS 모드를 지원하지 않으므로 검증 없는 "required" 모드가 없고 일반 TCP로의 폴백도 존재하지 않는다.
- 알 수 없는 `ssl_mode`가 지정되거나 `ssl_truststore`가 누락되거나 읽을 수 없는 경우 종료 코드 2를 반환하고 기동을 중단한다.
- 관련 설정 항목은 다음과 같다.
  - `ssl_truststore`: 설정 파일 기준 상대 경로다.
  - `ssl_truststore_type`: 기본값은 `PKCS12`다.
  - `ssl_truststore_password`: 신뢰 저장소 비밀번호다.
- 기동 시 `source_tls` 이벤트와 적용된 모드를 로그에 기록한다.

## 3. 원천 TLS 구성
- 원천 환경 구성(`experiments/vslice/mes_env_oracle.py tls`)은 멱등하게 수행된다.
  - Oracle Free 이미지에는 Java 및 PKI jar가 없어 컨테이너 내부에서 `orapki`를 실행할 수 없다.
  - 호스트에서 Maven Central의 Oracle `com.oracle.database.security:oraclepki` 23.26.1.0.0 라이브러리를 사용하여 자동 로그인 서버 지갑(자체 서명 인증서, CN=localhost, 2048비트, 3650일)을 생성한 뒤 컨테이너 내부(`/opt/oracle/oradata/verdandi-wallet`)로 복사했다.
  - 리스너에 `WALLET_LOCATION` 및 `SSL_CLIENT_AUTHENTICATION = FALSE`(계정은 TLS 내부에서 비밀번호로 인증) 설정을 갖는 포트 2484의 TCPS 주소를 추가하고 리스너를 재시작했다.
  - 데이터베이스 컨테이너는 1521 포트만 외부에 공개하며 컨테이너는 재작성하지 않으므로(컨테이너를 삭제하지 않음), 호스트에 이미 존재하는 toxiproxy 이미지를 사용한 TCP 릴레이 컨테이너 `verdandi-prot-oracle-tcps`가 127.0.0.1:58241을 2484 포트로 전달하도록 구성했다.
  - 이 릴레이는 바이트를 그대로 전달하므로 수집기와 리스너 사이에서 TLS가 종단 간(end-to-end)으로 직접 동작한다.
  - 스크립트가 리스너 인증서를 담은 클라이언트 신뢰 저장소 `experiments/vslice/tls/oracle-truststore.p12`(`PKCS12`)를 작성하며, `experiments/vslice/tls/`는 `.gitignore`에 등록되어 있다.
  - `src/intake-pg/mes-oracle.properties`의 `ssl_truststore`는 이 경로를 가리키며, `experiments/cdc/engine_oraclemes.py`는 DSN 호스트 `localhost`, 포트 `58241`을 사용한다.

## 4. 확인 방법
- 확인 1은 TCPS 기반 수집기 실행 시험으로 진행했다.
  - `experiments/vslice/m2_oracle_collector.py`를 `verify_identity` 모드로 실행하여 초기 적재(스냅샷), 강제 종료 후 재기동, redo GAP 동기화, 유휴 상태 등 전체 단계를 검증했다.
  - 결과는 `experiments/vslice/results/m2-oracle-collector-tls.json`에 저장했다.
- 확인 2는 접속 거부 및 보안 기본값 시험으로 진행했다.
  - `experiments/vslice/m2_oracle_tls.py`를 실행했다. 각 경우는 확인 1의 오프셋부터 스트리밍하는 신규 수집기 프로세스로 실행했다.
  - 각 경우 실행 전후로 리스너 로그 `alert/log.xml`을 읽어 프로토콜별로 `PROGRAM=OracleMain`에 의해 새로 인입된 연결 수를 집계했다.
  - 확인 2의 9개 검증 항목(기본 모드의 신뢰 저장소 필수 요구, 일반 TCP 폴백 부재, 호스트명 검증, 인증서 검증, `verify_ca` 기동, `verify_identity` 기동, `disabled` 기동, TLS 설정 시 일반 TCP 세션 미개설, `verify_identity`의 `tcps` 프로토콜 사용)을 모두 점검했다.
  - 결과는 `experiments/vslice/results/m2-oracle-tls.json`에 저장했다.
- 실행 환경 및 공유 자원 운영 현황은 다음과 같다.
  - 모든 실행은 공유 락 `D:/vs/measure.lock`을 획득한 상태로 진행했다.
  - 원시 로그 저장 위치는 `D:/Eidos-Reference-Archive/working/runtime/vslice/oracle-tls-1/`이다.
  - 확인 진행 중 하네스의 properties 파일 처리 결함이 발견되었다. Windows 환경 경로의 역슬래시가 이스케이프 문자로 해석되어 첫 번째 거부 시험 실행이 무효화되어(모든 경우가 손상된 경로로 실패) 제외되었으며, 하네스가 정방향 슬래시(`/`)로 경로를 기록하도록 수정한 후 재실행했고 이는 수집기 자체의 결함은 아니다.

## 5. 결과
| 경우 | 설정 | 결과 | 리스너 연결 |
| :--- | :--- | :--- | :--- |
| `no_truststore` | `ssl_mode` 미설정, 신뢰 저장소 없음 | 연결 시도 전 거부, 종료 코드 2, `verify_identity`는 `ssl_truststore`가 필요하다는 메시지 출력 | 0건 |
| `plain_port` | 기본 모드(`verify_identity`), 일반 TCP 리스너(`127.0.0.1:58240`) DSN | 기동 불가, `ORA-17002` I/O error "Connection closed" | 0건 (수립된 연결 없음) |
| `name_mismatch` | `verify_identity`, 호스트 `127.0.0.1` | 기동 불가, `ORA-17965` 호스트명 "127.0.0.1"이 인증서의 CN "localhost" 또는 SAN과 불일치 | 0건 |
| `other_ca` | `verify_identity`, 다른 자체 서명 인증서가 담긴 신뢰 저장소 | 기동 불가, `ORA-17002` IO Error (bad_certificate) PKIX path validation failed: signature check failed | 0건 |
| `verify_ca` | `verify_ca`, 호스트 `127.0.0.1` | 정상 기동 | 4건 (`tcps`) |
| `verify_identity` | `verify_identity`, 호스트 `localhost` | 정상 기동 | 4건 (`tcps`) |
| `disabled` | `disabled`(명시적 비활성화), 일반 리스너 | 정상 기동 | 4건 (`tcp`) |

확인 1(TCPS 기반 수집기 전체 동작)에서는 `verify_identity` 모드로 초기 적재(스냅샷, 감사 트랜잭션 901건, 따라잡기 22.9초), 프로세스 강제 종료(감사 트랜잭션 2,102건, 21.7초), redo GAP 동기화(`INITIAL_SNAPSHOT,GAP,GAP_RESYNCED` 범위 포괄, 23.9초), 유휴 상태(3.9초 만에 `quiet_pos` 도달)의 전 단계가 `state_equal=true`로 통과했다. 스냅샷 처리율은 최대 20,066행/초를 기록했으며 수집 계정이 소유한 객체 수는 0개였다. 확인 2의 9개 검증 항목(기본 설정의 신뢰 저장소 필수 요구, 일반 TCP 폴백 부재, 호스트명 검증, 인증서 검증, `verify_ca` 및 `verify_identity` 기동, `disabled` 기동, TLS 설정 시 일반 TCP 세션 미개설, `verify_identity`의 `tcps` 사용)과 확인 1의 전 단계가 모두 통과했으며 결과는 각각 `experiments/vslice/results/m2-oracle-tls.json`과 `experiments/vslice/results/m2-oracle-collector-tls.json`에 저장되었다.

## 6. 변경 파일
- `src/intake-pg/src/main/java/verdandi/intake/OracleMain.java`: 시작 확인 질의 및 Debezium 연결에 TCPS를 적용하고, `ssl_mode`(`verify_identity`, `verify_ca`, `disabled`) 및 신뢰 저장소(`ssl_truststore`, `ssl_truststore_type`, `ssl_truststore_password`) 설정 처리 로직을 추가했다.
- `src/intake-pg/mes-oracle.properties`: `ssl_truststore` 경로를 `experiments/vslice/tls/oracle-truststore.p12`로 지정했다.
- `experiments/vslice/mes_env_oracle.py`: 호스트 기반 지갑 생성, 컨테이너 복사, 리스너 TCPS 주소 설정, `verdandi-prot-oracle-tcps` 릴레이 컨테이너 실행, 클라이언트 신뢰 저장소 생성 등을 수행하는 `tls` 명령을 추가했다.
- `experiments/cdc/engine_oraclemes.py`: DSN 호스트를 `localhost`, 포트를 `58241`로 지정했다.
- `experiments/vslice/m2_oracle_tls.py`: 접속 거부 및 보안 기본값 확인 하네스를 추가했다(확인 1은 변경 없는 `experiments/vslice/m2_oracle_collector.py`로 실행했다).
- `experiments/vslice/results/m2-oracle-collector-tls.json`, `experiments/vslice/results/m2-oracle-tls.json`: 확인 1과 확인 2의 결과를 추가했다.
- `docs/ENGINE-ENVIRONMENT-NOTES.md`, `docs/ENGINE-PLAN-SQLSERVER-ORACLE-20261113.md`: 관측 항목과 4단계 결과를 추가했다.
- `.gitignore`: `experiments/vslice/tls/` 경로를 추가했다.
- `docs/ORACLE-COLLECTOR-TLS-20261113.md`: 본 기록 문서를 작성했다.

## 7. 한계와 후속 항목
- 자체 서명 인증서 사용: 로컬 컨테이너 환경을 위해 호스트에서 자체 서명 인증서를 생성하여 사용했다. 운영 환경 리스너는 CA 발행 인증서를 적용해야 하며, 클라이언트 신뢰 저장소에는 해당 CA 인증서가 포함되어야 한다.
- SAN(주체 대체 이름) 부재: 인증서에 SAN이 포함되지 않아 호스트명 검증이 CN(`localhost`)만을 대상으로 수행된다. 향후 다중 호스트명이나 IP 접속 검증을 지원하려면 SAN 확장이 필요하다.
- 상호 TLS(mTLS) 미적용: 클라이언트 인증서는 사용하지 않으며, 계정 인증은 암호화된 TLS 내부에서 비밀번호로 수행된다. 클라이언트 인증서 기반 인증은 향후 과제로 남는다.
- 대사기 및 모니터 연결 미변경: 대사기와 모니터의 Go 연결(`go-ora`)은 이번 단계에서 변경되지 않았으며, 본 환경에서 여전히 일반 TCP 리스너를 사용한다. 후속 작업에서 이들 연결에 대한 TCPS 적용이 필요하다.
- 연결 수립 비용 미측정: TLS 도입에 따라 핸드셰이크 등 연결 수립 비용이 추가되나, 본 시험의 부하는 초당 30트랜잭션 수준으로 지연시간 측정이 목적이 아니었으므로 해당 비용을 별도로 측정하지 않았다.

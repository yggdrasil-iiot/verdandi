# 파일럿 키트 동봉 구성 요소의 라이선스 검토 자료 (2026-11-17)

## 0. 문서 성격
- 본 문서는 법률 자문이 아니며, 대장의 `I-34`(A0/B2, 소유자 결정) 등록 건에 따라 소유자의 결정을 준비하기 위해 작성된 기술 검토 자료다. [관측]
- 대장 `I-34`에는 키트를 조직 외부에 전달하기 전에 소유자의 결정이 있어야 한다고 명시되어 있으나, 함께 제공되는 제3자 드라이버 및 라이브러리의 라이선스와 재배포 권한이 검토되지 않았고 저장소에 `LICENSE` 파일도 존재하지 않는다. [관측]
- 본 문서는 어떠한 결정도 독자적으로 내리지 않고 코드도 변경하지 않으며, 소유자의 판단을 돕기 위한 사실 관계와 선택지를 정리한다. [관측]

## 1. 요약
- 빌드된 키트 `verdandi-0.1.0-pilot.9d30a11-windows-amd64`는 `collector/lib`의 jar 파일 169개, 정적으로 링크된 Go 모듈 28개, 그리고 `bin/duckdb.exe`와 `bin/sqlite3.dll`을 동봉하고 있다. [관측]
- 키트 커밋 `6ce0fb6`부터 MySQL Connector/J는 키트에 포함되지 않으며 현장이 이를 공급한다(10절). 본 기록의 목록과 수량은 키트 `9d30a11` 기준이다. [관측]
- 키트 커밋 `9064e08`부터 키트는 최상위에 Oracle JDBC 약관 사본을 `ORACLE-JDBC-LICENSE.txt`로 유지한다(11절). [관측]
- 키트 커밋 `12d9fa0`부터 키트는 최상위에 Verdandi 자체 파일럿 이용 허락 조건(초안)을 `LICENSE.txt`로 두고, 저장소에는 `LICENSE` 파일이 존재한다(12절). [관측]
- 키트 커밋 `6ffd767`부터 키트의 `THIRD-PARTY.txt`는 각 구성 요소의 라이선스, 저작권 줄, 원본 코드 위치를 제공하고 `licenses/`는 라이선스 전문을 보관하며, Linux 전용인 두 `netty-transport-native-epoll` jar는 더 이상 배포하지 않는다(13절). [관측]
- 대다수 구성 요소는 `Apache-2.0`, `MIT`, `BSD` 계열 등 허용적 라이선스이나, `MySQL Connector/J`의 `GPL-2.0 with Universal FOSS Exception 1.0` 및 `Oracle JDBC` 제품군의 `FUTC` 라이선스는 재배포 시 별도의 조건 충족을 요구한다. [추론]
- 현재 키트의 `THIRD-PARTY.txt`는 파일명만 나열되어 있고 다수의 jar 및 Go 모듈의 라이선스 전문과 고지가 누락되어 있으며, 저장소 자체 코드의 라이선스도 지정되지 않았다. [관측]
- 예방 조치로서 소유자가 자체 원본 코드 라이선스, 특정 드라이버의 유지 여부, 고지 보완 방법을 결정할 때까지 키트의 외부 전달을 보류할 것을 본 기록에서 제안하며, 이는 여기서 내린 결정이 아니라 제안이다. [추론]

## 2. 범위와 방법
- 리허설 9의 산출물이자 커밋 `9d30a11`에서 `tools/package.ps1`로 제작된 키트 `verdandi-0.1.0-pilot.9d30a11-windows-amd64`를 대상으로 확인했다. [관측]
- 네트워크 연결 없이 `scripts/inventory.py`를 실행하여 `collector/lib` 내 각 jar의 `META-INF/MANIFEST.MF`에 적힌 `Bundle-License`, 내부 라이선스 및 고지 파일명, 로컬 Maven 저장소의 pom `<licenses>` 및 상위 pom 계통을 추적했다. [관측]
- 두 Go 바이너리 `bin/verdandi-cdc.exe`와 `bin/verdandi-fanout.exe`는 `go version -m` 명령으로 링크된 모듈을 확인하고 Go 모듈 캐시 내 `LICENSE`, `COPYING`, `NOTICE` 파일을 확인했다. [관측]
- `scripts/table.py`로 선언된 명칭을 SPDX 식별자로 변환하여 `inventory.json`과 `inventory.tsv`를 생성했고, `scripts/embedded.py`로 Oracle 및 MySQL 드라이버 내 라이선스 파일의 크기와 SHA-256 값을 기록했다. [관측]
- 2026-11-17 기준 상위 웹페이지인 `DuckDB` v1.5.6 LICENSE, `sqlite.org/copyright`, Oracle의 `Universal FOSS Exception` 페이지 내용을 확인하여 `observations/sources.txt`에 기록했다. [관측]

## 3. 구성 요소 목록
| 라이선스 | 개수 | 대표 구성 요소 |
| :--- | :--- | :--- |
| `Apache-2.0` | 117 | `debezium-connector-*`, `kafka-clients` 등 jar |
| `Apache-2.0` / `EPL-2.0` | 10 | `Jetty 12.0.34` 관련 jar |
| `EPL-2.0` / `GPL-2.0-with-classpath-exception` | 9 | `HK2`, `Jakarta annotation`, `servlet`, `ws.rs` 등 jar |
| 다중 라이선스 (`Apache-2.0`, `EPL-2.0`, `BSD` 등) | 6 | `Jersey 3.1.10` 관련 jar |
| `CDDL-1.1` / `GPL-2.0-with-classpath-exception` | 6 | `JAXB 2.3.1`, `istack`, `stax-ex`, `javax.activation-api` 등 jar |
| `MIT` | 5 | `slf4j`, `mssql-jdbc 12.4.2`, `checker-qual`, `classgraph` jar |
| `Oracle FUTC` | 4 | `ojdbc11`, `orai18n`, `xdb`, `xmlparserv2` jar |
| `BSD-3-Clause` | 3 | `protobuf`, `antlr4-runtime` jar |
| `BSD-3-Clause` (`EDL-1.0`) | 3 | `jakarta.activation`, `jakarta.xml.bind-api` jar |
| `BSD-2-Clause` | 2 | `PostgreSQL JDBC 42.7.13`, `zstd-jni` jar |
| `GPL-2.0 with Universal FOSS Exception 1.0` | 1 | `MySQL Connector/J 26.10.0` jar |
| `CDDL-1.0` | 1 | `activation 1.1.1` jar |
| `MIT-0` | 1 | `reactive-streams` jar |
| `Apache-2.0` / `LGPL-2.1` / `MPL-1.1` | 1 | `javassist` jar |
| `MIT` (Go 모듈) | 15 | `bin/verdandi-cdc.exe`, `bin/verdandi-fanout.exe` 링크 모듈 |
| `BSD` 계열 (Go 모듈) | 9 | Go 의존 모듈 |
| `Apache-2.0` (Go 모듈) | 4 | Go 의존 모듈 |
| `MPL-2.0` (Go 모듈) | 1 | `github.com/go-sql-driver/mysql` v1.10.1 |
| `MIT` (네이티브 실행 파일) | 1 | `bin/duckdb.exe` (DuckDB v1.5.6) |
| 퍼블릭 도메인 | 1 | `bin/sqlite3.dll` (SQLite 3.53.1) |

- 수집기 디렉터리 `collector/lib`에는 `src/intake-pg/pom.xml`의 런타임 의존성인 Debezium 3.7.1 커넥터 제품군 및 의존 jar 169개가 포함되어 있다. [관측]
- 두 바이너리 `bin/verdandi-cdc.exe`와 `bin/verdandi-fanout.exe`에는 28개의 Go 모듈(29개 등록분, `pgx/v5` 2개 버전)이 정적으로 링크되어 있다. [관측]
- `config/native-dependencies.json`에 정의된 `bin/duckdb.exe` 및 `bin/sqlite3.dll`이 동봉되어 있으며, Java 자체는 키트에 포함되지 않는 사전 요구 환경이다. [관측]

## 4. 주의가 필요한 구성 요소
- `debezium-connector-mysql`을 통해 유입된 `MySQL Connector/J 26.10.0`(`mysql-connector-j`)은 `GPL-2.0`에 Oracle의 추가 허가 및 `Universal FOSS Exception 1.0`이 적용된다. [관측]
- 해당 예외는 OSI 승인 라이선스 또는 FSF 자유 라이선스에 따라 완전한 원본 코드와 함께 배포되는 타 소프트웨어와의 상호 운용에만 적용되며, 그 외의 소프트웨어와의 사용에 대해서는 권리를 부여하지 않는다. [관측]
- `Verdandi`는 현재 자체 라이선스가 없으므로 해당 예외 요건을 충족하는 소프트웨어로 볼 수 없어 예외 규정이 적용되지 않는다. [추론]
- 수집기가 런타임에 동일한 JVM 안에서 해당 jar를 적재하여 실행하는 구조에서 이를 키트에 함께 동봉하여 재배포하는 행위가 수집기 자체에 `GPL-2.0` 의무를 발생시키는지 여부는 법률 자문이 필요하다. [근거 필요]
- Oracle JDBC 제품군 4개 jar(`ojdbc11`, `orai18n`, `xdb`, `xmlparserv2` 23.26.1.0.0)는 `FUTC` 버전 1.0(2022-06-28 최종 갱신)을 따르며, 각 파일의 `META-INF/license.txt` SHA-256 값은 동일하다. [관측]
- `FUTC` 라이선스는 실질적 가치를 부가하는 유료 제품 내 동봉을 포함하여 수정되지 않은 프로그램의 재배포를 허용하지만, 라이선스 사본 동봉, 추가 요금 미부과, 소유권 고지 유지, 수출 통제 법규 준수, 역공학 금지 조건을 규정한다. [관측]
- 현재 라이선스 사본은 개별 jar 내부를 통해서만 수령자에게 전달되고 있어, 이 방식이 라이선스 사본 동봉 조건을 충족하는지는 명확하지 않다. [근거 필요]
- `ojdbc11`은 `src/intake-pg/pom.xml`에 직접 선언되어 있고, `xdb`와 `xmlparserv2`는 `debezium-connector-oracle`을 통해 유입된다. [관측]
- 약한 카피레프트 또는 이중 라이선스 구성 요소(`EPL-2.0`, `CDDL-1.0`/`CDDL-1.1`, `MPL-1.1`, `LGPL-2.1`, `GPL-2.0 with Classpath Exception`과의 이중 라이선스 구성 요소, Go 실행 파일에 링크된 `MPL-2.0` 조건의 `github.com/go-sql-driver/mysql`)는 대체로 원본 코드를 제공하거나 수령자에게 위치를 고지하고 라이선스 본문을 제공하는 조건으로 바이너리 재배포를 허용하지만, 세부 의무는 라이선스마다 달라(`LGPL-2.1` 선택 시 재링크 의무 등) 개별 대응이 필요하며, 허용적 라이선스 선택지(예를 들어 `javassist` 및 Jetty jar 구성 요소의 `Apache-2.0`)가 존재하는 경우 이를 선택하면 카피레프트 의무를 피할 수 있으나, `GPL-2.0 with Classpath Exception` 대신 `EPL-2.0`을 선택하는 것은 적용되는 의무를 변경할 뿐 `EPL-2.0` 자체도 약한 카피레프트이므로 그 의무가 남는다. [추론]
- 이중 라이선스 구성 요소에 대해 어느 라이선스 조건을 적용할지는 본 문서에서 선택하지 않는다. [결정]
- 허용적 라이선스(`Apache-2.0`, `MIT`, `BSD`, DuckDB `MIT`)는 재배포 시 라이선스 본문과 저작권 고지를 함께 전달하도록 요구하며, `Apache-2.0`의 경우 상위 `NOTICE` 파일이 존재할 때 그에 포함된 귀속 고지를 함께 전달해야 하지만 이것이 반드시 `NOTICE`라는 이름의 파일 자체를 배포해야 함을 뜻하지는 않는다. [추론]
- 키트가 Windows에서만 실행됨에도 Linux 전용인 `netty-transport-native-epoll` jar 2종(`linux-x86_64`, `linux-aarch_64`)이 배포에 포함되어 있으며, 해당 환경에서는 사용되지 않으나 배포된 파일이므로 다른 jar 파일과 동일한 고지 의무가 부여된다. [관측]
- Jersey 3.1.10 jar 4종(`jersey-client`, `jersey-container-servlet`, `jersey-container-servlet-core`, `jersey-hk2`)은 W3C 문서 라이선스(`copyright-documents-19990405`) 및 jQuery 라이선스를 함께 선언하고 일부 Jersey jar는 CC0 1.0을 통한 퍼블릭 도메인을 선언하는데, 해당 문서 라이선스는 소프트웨어가 아닌 문서 대상 라이선스이므로 수정 조건을 별도로 검토해야 하며 `inventory.tsv`에는 각각 `LicenseRef-W3C-Document-19990405` 및 `CC0-1.0`으로 표기되어 있다. [관측]

## 5. 현재 키트의 고지 상태
- 키트의 `THIRD-PARTY.txt`는 파일명만 단순 나열하고 있으며, 라이선스 및 재배포 권한이 검토되지 않았다고 명시하고 있다. [관측]
- 스캔 결과 169개 jar 파일 가운데 112개에서 라이선스나 고지 파일이 발견되지 않았으나, 해당 스캔은 얕은 탐색 깊이에서 특정 파일 이름(`LICENSE`, `LICENCE`, `NOTICE`, `COPYING`, `THIRD*`, `about.html`)만 일치 여부를 파악한 것이므로 탐지되지 않았다는 의미일 뿐 파일이 전혀 존재하지 않는다는 뜻은 아니다. [관측]
- 정적으로 링크된 28개 Go 모듈 및 `DuckDB`의 라이선스 전문이나 저작권 고지가 키트에 동봉되지 않았다. [관측]
- 저장소에 `LICENSE` 파일이 존재하지 않아 수령자는 Go 바이너리, 수집기 jar, 실행 스크립트 `verdandi.ps1`, SQL, 문서 등 `Verdandi` 자체 코드에 대해 어떠한 서면 이용 권한도 부여받지 못한다. [관측]

## 6. 소유자 결정 선택지
### 6.1 Verdandi 자체 코드의 라이선스 부여
- 파일럿 현장에 평가 및 파일럿 용도로 한정하는 서면 이용 권리를 부여하는 독점 조건을 채택하는 방안이 있다. [추론]
- 원본 코드를 공개하는 OSI 승인 라이선스를 적용하여 `MySQL Connector/J`의 `Universal FOSS Exception 1.0` 적용 요건을 충족시키는 방안이 있다. [추론]
- 별도 라이선스를 부여하지 않고 키트의 활용 범위를 조직 내부 사용으로만 제한하는 방안이 있다. [추론]

### 6.2 MySQL Connector/J 처리 방안
- 키트에서 해당 jar를 제거하고 현장 관리자가 Oracle에서 직접 내려받아 `collector/lib`에 배치하도록 안내하는 방안이 있다. [추론]
- 관리자 직접 배치 방식을 선택할 경우 실행 스크립트 `verdandi.ps1`의 점검 기능과 파일럿 안내 문서의 절차를 수정해야 한다. [추론]
- 법률 자문을 거쳐 법적 위험을 확인한 후 키트 내 동봉을 유지하는 방안이 있다. [추론]
- MySQL을 사용하지 않는 현장에 한정하여 배포하도록 전용 키트 구성을 분리하는 방안이 있다. [추론]
- Oracle로부터 상용 라이선스를 별도로 취득하여 동봉하는 방안이 있다. [추론]

### 6.3 Oracle JDBC 제품군 처리 방안
- 키트 최상위 경로에 `FUTC` 라이선스 사본을 배치하고 해당 프로그램에 대해 추가 요금을 부과하지 않는다는 안내문을 추가하여 동봉을 유지하는 방안이 있다. [추론]
- 6.2의 첫 번째 방안과 동일하게 현장이 드라이버 jar를 직접 마련하여 배치하도록 키트에서 제외하는 방안이 있다. [추론]

### 6.4 고지 누락 보완 절차
- 6.1부터 6.3까지의 소유자 결정이 완료된 후 `tools/package.ps1`에서 `inventory.json`을 바탕으로 라이선스 식별자, 저작권, 원본 코드 위치가 기재된 `THIRD-PARTY.txt`를 생성하는 방안이 있다. [추론]
- 각 구성 요소의 라이선스 전문과 `Apache-2.0`의 `NOTICE` 파일을 수집하여 `licenses/` 디렉터리에 동봉하고 불필요한 Linux용 epoll jar 2종을 패키징 대상에서 제외하는 방안이 있다. [추론]

### 6.5 외부 반출 전 법률 자문 진행
- 키트가 조직 외부로 반출되기 전에 6.2의 수집기 영향 여부와 6.3의 라이선스 사본 동봉 요건 충족 여부에 대해 법률 전문가의 자문을 받는 방안이 있다. [근거 필요]

## 7. 한계
- 본 검토 결과는 법률적 자문이 아니며 법적 구속력을 갖지 않는다. [관측]
- 구성 요소의 라이선스는 pom 메타데이터 및 `LICENSE` 파일에 선언된 내용을 기준으로 확인하였으며, 파일 단위의 개별 전수 조사는 수행하지 않았다. [관측]
- `kafka-clients`나 `jersey-*` 등 jar 내부에 셰이딩(shaded)되거나 내포된 코드, 그리고 `duckdb.exe`에 컴파일된 제3자 코드는 조사 대상에 포함되지 않았다. [관측]
- exe 파일 2종에 컴파일되어 포함된 Go 런타임 및 표준 라이브러리(Go Authors, BSD 계열 라이선스)는 `go version -m` 결과 모듈만 기재하는 인벤토리에 포함되어 있지 않다. [관측]
- 열람 시점에 `Universal FOSS Exception` 웹페이지의 FAQ 본문을 확인하지 못하고 본문 규정만을 바탕으로 확인했다. [관측]
- `Debezium` 프로젝트 자체의 `MySQL Connector/J` 재배포 관행이나 배포 형태는 확인하지 않았다. [관측]
- 본 조사 결과는 커밋 `9d30a11` 키트에 국한되며, `pom.xml`, `go.mod`, 네이티브 의존성 설정이 변경될 경우 조사를 다시 수행해야 한다. [관측]

## 8. 근거
- 조사 과정에서 생성된 데이터와 실행 스크립트는 근거 폴더 `experiments/vslice/evidence/pilot-kit-third-party-20261117/`(`inventory.json`, `inventory.tsv`, `observations/embedded-licenses.txt`, `observations/sources.txt`, `scripts/`, `MANIFEST.json`)에 보관되어 있다. [관측]
- 본 작업의 발의 및 진행 기준은 대장의 `I-34` 등록 건에 명시되어 있다. [관측]
- 키트의 알려진 한계 목록은 `docs/PILOT-KIT-GUIDE.md` 8절에 있다. [관측]

## 9. 외부 검토 후 조치
- PR #92(NOT YET)에 대한 1차 외부 검토에서 P2 3건과 P3 1건이 확인되었으며, 이는 W3C 문서 라이선스가 소프트웨어 식별자인 `W3C`로 매핑된 점, epoll 관련 문구에서 법적 문제가 없다고 명시한 점, 대장 `I-34`에는 소유자의 미결 결정만 기록되어 있음에도 외부 전달 보류를 결정 태그로 분류한 점, 카피레프트 및 Apache `NOTICE` 의무에 대한 공통 요약이 지나치게 단순했던 점이다. [관측]
- `scripts/table.py`가 URL을 기준으로 W3C 문서 라이선스를 `LicenseRef-W3C-Document-19990405`로, CC0를 `CC0-1.0`으로 매핑하도록 수정하고 `inventory.tsv`를 다시 생성하였으며 집계 수량은 변동이 없다. [결정]
- 외부 전달 보류를 예방 조치 차원의 제안으로 변경하고, epoll 관련 문구에서 법적 문제 해소 표현을 제외하였으며, 의무 요약 설명에 단서 조건을 추가하였다. [결정]
- 112개라는 수치가 파일 미탐지를 뜻한다는 점과 인벤토리에 Go 런타임이 누락되었다는 검토자 A 지적을 반영하여 두 내용을 기록에 모두 추가하였다. [결정]
- PR #92(NOT YET)의 두 번째 외부 검토에서 P2 세 건은 해결되고 P3 한 건이 남은 것으로 확인되었다. 기존에는 `EPL-2.0`이 카피레프트를 피하는 방안으로 기재되어 있었으나, 현재 문장은 `Apache-2.0` 선택지만 명시하고 `EPL-2.0`을 선택하는 것은 적용되는 의무를 바꿀 뿐 약한 카피레프트가 유지된다고 서술한다. [결정]

## 10. 소유자 결정: MySQL Connector/J 현장 반입
- 2026-11-17에 소유자는 6.2의 첫 번째 선택지를 채택하여 현장이 직접 jar를 확보해 배치하기로 결정했다. [결정]
- 키트 커밋 `6ce0fb6`부터 `tools/package.ps1`은 키트의 `collector/lib`에서 `mysql-connector-j-*.jar`를 제거하며(정확히 하나가 발견되지 않으면 빌드가 중단된다), Maven 좌표 `com.mysql:mysql-connector-j:26.10.0`, 파일명, SHA-256 `cef70caf532833c9ab8f41f74773ce22c08bf503fad215c9c2ee1e9db87e759e`를 기록한 `collector/site-drivers.json`을 작성한다. 키트에는 `collector/drivers/README.txt`가 포함되어 있으며, `THIRD-PARTY.txt`와 키트 `MANIFEST.json`의 사전 조건에 드라이버를 둘 위치가 명시되어 있다. [관측]
- 6.2에 기술되었던 `collector/lib` 대신 `collector/drivers` 폴더를 사용하기로 결정하여, 배포된 `lib` 폴더는 빌드된 상태 그대로 유지되고 현장 파일은 이와 별도로 분리된다. [결정]
- 실행 스크립트 `verdandi.ps1`은 수집기의 클래스 경로에 `collector\drivers\*`를 추가한다. MySQL 설정의 경우 `check`(`start` 역시 이를 실행함)는 드라이버가 없거나 둘 이상 발견되면 중단되며, SHA-256이 다르면 경고를 출력하지만 계속 진행한다. [관측]
- 리허설 10(키트 `verdandi-0.1.0-pilot.6ce0fb6-windows-amd64.zip`, 파일 `198`개, `collector/lib`에 jar `168`개)에서 `check`의 네 가지 경우를 확인한 결과 드라이버 없음 `FAIL`, 2개 존재 `FAIL`, `mysql-connector-j-9.1.0.jar`만 존재 시 `WARN` 및 종료 코드 `0`, 빌드 버전 `ok`였다. 첫 실행들에서는 PostgreSQL 구성으로 `check`를 실행했을 때 빌드된 드라이버가 여전히 `collector\drivers`에 남아 있었으나, 첫 외부 검토 후 `collector\drivers`와 `collector\lib`에서 드라이버를 제거하자 PostgreSQL `check`가 다시 통과(종료 `0`)했다. [관측]
- 빌드된 버전을 배치한 상태에서 `approve`, `start`(`capture_started`), `status`가 성공했다. 수집기의 클래스 경로는 `collector\drivers\*`로 끝났다. 수집기 로그에는 Debezium이 `jdbc:mysql` 연결을 확인하는 내역이 나타났다. `verdandimes.lot`에 삽입된 표식 행 `R10DRV`는 싱크의 `raw_changes`와 `state_rows`에 도달했다. `stop`은 종료 코드 `0`으로 끝났다. [관측]
- 사용된 `mysql-connector-j-26.10.0.jar`는 Maven Central에서 로컬 Maven 저장소(`_remote.repositories`)로 반입된 것이며, 이 파일의 SHA-1은 저장소의 `.sha1` 파일과 일치한다. [관측]
- MySQL 자체 다운로드 압축 파일 내부의 jar가 Maven Central의 파일과 바이트 단위로 동일한지는 확인되지 않았다. 만약 다르더라도 `check`는 경고만 출력한다. [근거 필요]
- 키트가 더 이상 MySQL Connector/J를 재배포하지는 않지만, 이것으로 모든 GPL 문제가 해결되는지(수집기가 런타임에 Debezium의 MySQL 커넥터를 통해 드라이버를 호출하며 현장이 이들을 결합함)는 법적 판단이 필요한 사안이다. [근거 필요]
- 6.1, 6.3, 6.4, 6.5는 아직 해결되지 않았으므로 대장 `I-34`는 이 선택지들을 위해 계속 열려 있다. [관측]
- PR #93의 첫 외부 검토(NOT YET)에서는 P1이나 P2 없이 P3 2건이 확인되었는데, 해당 실행 시 드라이버가 제자리에 있었으므로 드라이버 없이 PostgreSQL `check`를 통과했다는 주장은 뒷받침되지 않았고, `scripts/collect.py`가 JSON 로그 줄(`runs/mysql/state/logs/collector.out.log`)에서 역슬래시로 이스케이프된 리허설 경로를 대체하지 않았다. [관측]
- 키트에 MySQL 드라이버가 없는 상태로 PostgreSQL `check`를 다시 실행하였고(`observations/pg-no-driver.txt`, `scripts/cases.ps1`의 마지막 블록), `scripts/collect.py`가 이제 각 경로의 이스케이프된 형태도 대체하며, 근거 파일들을 다시 복사하였다. [결정]
- 검토자 A는 `tools/package.ps1`이 `clean` 없이 Maven을 실행하므로 `target/lib`의 잔여 파일이 키트에 들어갈 수 있다고도 지적했으나, 이는 이번 변경 전부터 이미 그러했으므로 그대로 둔다. [결정]

## 11. 소유자 결정: Oracle JDBC 키트 유지와 약관 사본
- 2026-11-18 소유자는 6.3의 첫 번째 선택지를 선택하여 4개의 Oracle JDBC jar를 키트에 유지하고 키트 최상위에 FUTC 약관 사본을 추가하기로 결정했다. [결정]
- FUTC는 모든 배포에 약관 사본이 함께 제공되고 프로그램 배포나 사용에 추가 비용을 청구하지 않으며 Oracle의 고지를 유지하고 수출 및 제재 법규를 준수하며 역공학을 하지 않는 조건으로, 실질적인 추가 가치를 더하는 유료 제품이나 서비스의 일부로 제공하는 경우를 포함하여 변경 없는 프로그램의 재배포를 허용한다. [관측]
- 따라서 Verdandi에 비용을 청구하는 것은 허용되지만 Oracle JDBC jar에 별도 요금을 청구하거나 추가 가격을 매겨서는 안 되며, Verdandi가 실질적인 추가 가치를 더하는 것으로 인정되는지는 필요시 법률 자문을 거쳐 소유자가 확인하는 판단이다. [추론]
- 키트 커밋 `9064e08`부터 `tools/package.ps1`은 Oracle JDBC jar들의 `META-INF/license.txt`를 키트 최상위에 `ORACLE-JDBC-LICENSE.txt`로 작성하고, 커밋 `741e46e`부터 이는 `Get-OracleJdbcTerms` 함수로 구현되어 `ojdbc11`, `orai18n`, `xdb`, `xmlparserv2` 각각이 `collector/lib`에 정확히 한 번씩 존재해야 하며 각각 `META-INF/license.txt`를 포함하고 네 사본을 바이트 단위로 비교하여 그렇지 않으면 빌드가 중단되며, `THIRD-PARTY.txt`는 네 jar, 전체 제목으로 표기된 약관(커밋 `556015b`부터), 약관 사본 및 비용이 청구되지 않는다는 점을 명시한다. [관측]
- 키트 `verdandi-0.1.0-pilot.741e46e-windows-amd64.zip`(`199`개 파일)에서 `ORACLE-JDBC-LICENSE.txt`(`6551` 바이트, SHA-256 `6e2b82bc4990f8dfc8b4c64a802b6c89262e035aefc79672563db36d19b8a839`)는 네 jar 각각의 `META-INF/license.txt`와 동일하며, 각 jar는 키트 `6ce0fb6` 및 Maven Central에서 가져온 로컬 Maven 저장소의 것과 동일한 SHA-256을 가진다. [관측]
- `scripts/terms-cases.ps1`은 `tools/package.ps1`에서 `Get-OracleJdbcTerms`를 불러와 네 jar로 만든 폴더들에 대해 실행하며, 네 개가 모두 있으면 약관(SHA-256 `6e2b82bc…`)을 반환하고, `xmlparserv2`가 누락된 경우, `ojdbc11`이 두 개이고 `xmlparserv2`가 없는 경우, `xdb`에 `META-INF/license.txt`가 없는 경우, `orai18n` 약관에서 글자 하나의 대소문자가 다른 경우에는 문제를 명시한 메시지와 함께 중단된다. [관측]
- jar와 그 고지 및 실행 스크립트는 변경되지 않았으므로, 이번 변경으로 수집기 실행을 반복하지는 않았다. [관측]
- Oracle JDBC jar에 비용을 부과하지 않고 수출 및 제재 법규를 따르는 것은 키트가 외부로 나갈 때 소유자가 지는 의무이며, 키트 자체가 이를 강제할 수는 없다. [결정]
- 6.1, 6.4, 6.5가 여전히 열려 있으므로 대장 `I-34`는 이를 위해 열린 상태를 유지한다. [관측]
- PR #94의 첫 번째 외부 검토(NOT YET)에서 P2 하나와 P3 하나가 발견되었으며, 대소문자를 무시하는 `-ne`로 사본들을 Base64 문자열 비교하여 서로 다른 두 사본이 통과할 수 있었고, 예를 들어 `ojdbc11` 두 개에 `xmlparserv2`가 없는 경우처럼 일치하는 임의의 네 jar가 통과했다. [관측]
- 커밋 `741e46e`는 바이트를 비교하고 각 아티팩트가 정확히 한 번씩 존재하도록 요구하며, 해당 커밋에서 키트를 다시 빌드하고 실패 사례들을 실행했다(`observations/terms-cases.txt`). [관측]

## 12. 소유자 결정: Verdandi 자체 코드의 파일럿 한정 독점 조건
- 2026-11-18에 소유자는 파일럿 현장이 평가 및 파일럿 목적으로만 키트를 사용하도록 허용하고 원본 코드는 비공개로 유지하는 독점 이용 허락 조건인 6.1의 첫 번째 선택지를 결정하였다. [결정]
- 이번 변경 전까지 저장소는 비공개였으며 `LICENSE` 파일이 없었다. [관측]
- 신규 `pilot/LICENSE-PILOT.txt`(한국어, "Verdandi 파일럿 이용 허락 조건 (초안)")는 허락자, 이용자, 현장, 기간, 키트 버전, 책임 한도, 관할 법원을 위한 공란과, 키트에는 공란 서식을 유지하고 작성된 사본은 별도로 서명한다는 고지문 및 10개 조를 포함한다. 해당 10개 조는 정의(기재 여부와 관계없이 실행 파일에 컴파일된 소프트웨어를 포함하는 제3자 구성 요소), 평가 및 합의된 파일럿을 위해 기간 동안 현장에서 키트를 설치하고 실행할 수 있는 비독점적·양도 불가 허락(설정 및 계정 SQL은 변경 가능), 금지 규정(재배포, 실행 파일 및 jar 변경, 법률에서 허용하는 범위를 제외한 역공학, 현장 및 기간 외 사용, 고지 제거), 자체 라이선스가 적용되는 제3자 구성 요소(이용자가 구비하는 MySQL Connector/J, Oracle JDBC 대가 청구 금지, 수출 및 제재 법률), 허락자에게 권리가 유지되며 실행 파일과 jar의 원본 코드는 제공되지 않고 스크립트, 서식, SQL, 문서는 열람 가능하나 본 이용 허락 조건을 따른다는 규정, 이용자 데이터의 독자적 보유를 보장하는 비밀유지, 보증 부인, 책임 제한, 삭제를 수반하는 계약 종료, 한국법 준거로 구성된다. [관측]
- 저장소의 신규 `LICENSE`는 모든 권리가 유보되어 있으며 별도의 서면 합의 없이는 어떠한 이용도 허락되지 않고, 공란을 채우고 합의를 완료한 파일럿 이용 허락 조건에 의해서만 키트가 제공됨을 한국어와 영어로 밝힌다. [관측]
- `tools/package.ps1`은 `pilot/LICENSE-PILOT.txt`를 키트 최상위에 `LICENSE.txt`로 복사하며, `verdandi.ps1 check`는 `LICENSE.txt`가 없을 때 `missing`을 출력하고 중단된다. [관측]
- 키트 `verdandi-0.1.0-pilot.2fe3643-windows-amd64.zip`(`200`개 파일 및 `MANIFEST.json`) 내부의 `LICENSE.txt`는 `pilot/LICENSE-PILOT.txt`와 동일한 SHA-256(`8ac52060…`)을 가지며, PostgreSQL 설정에서 `check` 실행이 성공하였고, `LICENSE.txt`를 옮겨 둔 뒤에는 `FAIL  missing: …LICENSE.txt`와 함께 exit `1`로 중단되었다. [관측]
- 해당 이용 허락 조건은 변호사 없이 작성된 초안이므로, 최초 전달 이전에 집행 가능성 및 완전성(예를 들어 책임 한도, 비밀유지, 데이터 보호, 이용 허락 법인 명칭)에 대한 법률 검토가 필요하다. [근거 필요]
- 독점 이용 허락 조건에서는 MySQL Universal FOSS Exception이 여전히 적용되지 않으므로, MySQL Connector/J는 현장이 직접 공급하는 방식을 유지한다(10절). [추론]
- 6.4(고지 생성) 및 6.5(법률 자문)가 여전히 미결 상태이므로, 대장 `I-34`는 이를 위해 열린 상태를 유지한다. [관측]
- PR #95에 대한 검토자 A의 1차 검토(NOT YET)에서는 스크립트 변경에서 결함이 없음을 확인하고 문안에서 세 가지 점을 지적했다. 첫 번째 P2에서는 제3자 구성 요소의 정의가 `THIRD-PARTY.txt` 및 현장 드라이버만 다루고 Go 실행 파일에 컴파일된 제3자 모듈을 포함하지 못했다고 보았다. 두 번째 P3에서는 키트가 열람 가능한 스크립트, SQL, 서식을 제공하므로 "원본 코드는 제공되지 않는다"라는 문구가 지나치게 포괄적이라고 지적했다. 세 번째 P3에서는 키트 내 `LICENSE.txt`의 공란을 채우면 `MANIFEST.json`이 갱신되지 않은 과거 상태로 남게 된다고 짚었다. [관측]
- 정의는 이제 목록 기재 여부와 관계없이 키트에 포함되거나 실행 파일에 컴파일된 제3자 소프트웨어를 포괄하도록 수정했고, 제5조에서는 오직 실행 파일과 jar의 원본 코드만 제공되지 않는다고 규정한다. 또한 키트의 `LICENSE.txt`는 공란 서식으로 유지하고 공란을 작성한 사본은 별도로 서명하도록 하여 `MANIFEST.json`이 계속 유효하도록 결정했다. 안내서와 본 절 및 `tools/package.ps1` 주석에도 동일한 내용을 명시한다. [결정]

## 13. 소유자 결정: 제3자 고지 생성
- 2026-11-18에 소유자는 6.4를 선택하고, 라이선스 파일이 없는 jar의 `-sources.jar`를 Maven Central에서 내려받는 것과 GitHub에서 DuckDB v1.5.6 `LICENSE`를 내려받는 것을 허용하였다. [결정]
- 키트 `2fe3643`에 대한 오프라인 스캔 결과, 168개 jar 중 112개는 어떤 깊이에도 라이선스, notice, copying, copyright 또는 `about.html`과 같은 이름의 엔트리가 없었으며, 로컬 Maven 저장소에는 이들의 `-sources.jar`가 전혀 없었고, 29개 Go 모듈은 모두 모듈 캐시에 LICENSE 파일이 있었으며, DuckDB 라이선스 전문은 해당 머신에 없었다. [관측]
- `repo1.maven.org`에서 112개 jar 중 111개에 대해 110개의 `-sources.jar` 파일(`23,487,099` 바이트)을 내려받았고(서로 다른 플랫폼의 두 `netty-transport-native-epoll` jar는 하나를 공유함), `listenablefuture-9999.0-empty-to-avoid-conflict-with-guava`는 존재하지 않았으며(HTTP 404; 해당 jar는 `META-INF/MANIFEST.MF`와 pom만 담고 있음), `mssql-jdbc`는 첫 시도에서 `12.4.2`를 사용한 후 전체 버전인 `12.4.2.jre8`로 다시 가져왔고, DuckDB `LICENSE`는 `1072` 바이트이다. URL, 크기, SHA-256은 `observations/fetch.tsv`에 있으며, 해당 파일들은 저장소 외부에 유지되고 zip 아카이브로만 읽혔으며 결코 실행되지 않았다. [관측]
- 이들 `-sources.jar`의 대부분 역시 LICENSE나 NOTICE 파일을 담고 있지 않으므로, 이러한 jar의 저작권 줄은 해당 `.java` 파일의 파일 헤더에서 가져온다. [관측]
- 데이터 파일 `pilot/third-party/components.json`(166개 jar, 29개 Go 모듈, DuckDB, SQLite) 및 `pilot/third-party/texts/`의 9개 라이선스 전문을 사용하는 새 생성기 `tools/third_party.py`가 도입되었으며, 이 전문들은 키트의 jar, Go 모듈 캐시, Git for Windows(`LGPL-2.1`), DuckDB `LICENSE`에서 바이트 단위로 동일하게 복사되었고, 저작권 줄이 구성 요소별로 나열되므로 `BSD-2-Clause`, `BSD-3-Clause`, `MIT`는 저작권 줄을 제외한 라이선스 본문이다. [관측]
- 키트의 `THIRD-PARTY.txt`는 각 구성 요소별로 라이선스 식별자, 저작권 줄, 원본 코드 위치(Maven Central의 `-sources.jar` URL, `proxy.golang.org` zip URL, DuckDB 태그, `sqlite.org`), 참조하는 전문을 제공한다. 저작권 줄은 구성 요소가 담고 있는 라이선스 및 고지 파일을 변경 없이 `licenses/jars/` 또는 `licenses/go/`로 복사한 것이며, 그렇지 않은 경우 가장 빈번한 헤더 줄 중 최대 3개이다. Go 툴체인의 `LICENSE` 및 `PATENTS`가 포함된다. [관측]
- 빌드 스크립트는 키트의 jar, Go 모듈 또는 네이티브 파일이 `components.json`과 다를 때 중단되며, `pom.xml`, `go.mod` 또는 `config/native-dependencies.json`이 변경되면 근거 폴더의 `scripts/components.py`로 데이터 파일을 다시 생성한다. [결정]
- 키트는 Windows에서만 실행되므로 Linux 전용인 두 `netty-transport-native-epoll` jar(`linux-x86_64`, `linux-aarch_64`)는 더 이상 배포하지 않으며, 이에 따라 `collector/lib`에는 166개의 jar가 있다. [결정]
- 키트 `verdandi-0.1.0-pilot.6ffd767-windows-amd64.zip`(339개 파일 및 `MANIFEST.json`): `scripts/check.py`가 12가지 점검을 모두 통과하였다(jar 및 Go 모듈당 1개 등록, 참조된 모든 전문 존재 및 `licenses/` 내 모든 파일 참조됨, 전문이 저장소 사본과 동일함, `licenses/jars/` 하위 파일이 해당 jar 내 내용과 동일함, `MANIFEST.json` 해시). [관측]
- 생성기 사례: 빌드된 상태의 키트에서는 `0`으로 종료되고, jar 하나를 추가하거나 나열된 jar 하나를 제거하면 `1`로 종료되며 `THIRD-PARTY.txt`를 작성하지 않는다. [관측]
- 실험실 PostgreSQL을 사용한 리허설 11: `check`, `approve`, `start`, `status`가 성공하였고, 표식 행 `R11NTC`가 싱크 테이블 `raw_changes` 및 `state_rows`에 도달하였으며, `stop`이 성공하였고, 수집기 로그에 Netty 또는 epoll 메시지가 없었으며, 그 후 표식 행을 삭제하고 슬롯 `verdandi_notices`를 삭제하였다. [관측]
- 13개 jar에는 여전히 저작권 줄이 없다. 12개는 공개된 원본 코드의 파일 헤더에 저작권 줄이 없으며, `listenablefuture`는 공개된 원본 코드가 없다. 이들 중 `zstd-jni`(`BSD-2-Clause`)만 저작권 줄이 필요하므로, 해당 프로젝트의 저작권 고지가 키트에서 누락되어 있다. [근거 필요]
- `javassist`는 `MPL-1.1`, `LGPL-2.1` 또는 `Apache-2.0` 조건으로 제공되며, 키트에는 `Apache-2.0` 및 `LGPL-2.1` 전문이 포함되어 있으나 `MPL-1.1`은 포함되지 않았다. [관측]
- 헤더 저작권 줄은 jar당 최대 3개이며 완전한 목록이 아니다. jar 내부에 셰이딩된 코드 및 `duckdb.exe`에 컴파일되어 포함된 제3자 코드는 여전히 다루어지지 않았으며(7절), 이러한 고지가 각 라이선스를 충족하는지는 법률 자문이 필요하다. [근거 필요]
- 6.5(법률 자문)가 여전히 미결 상태이므로 대장 `I-34`는 미결 상태로 유지된다. [관측]
- PR #96의 첫 번째 외부 검토(NOT YET)에서 다음이 확인되었다: P2, 생성기가 네이티브 파일의 파일 이름만 비교하여 `config/native-dependencies.json`에 고정된 새로운 버전이나 SHA-256이 있어도 이전 DuckDB 고지를 그대로 내보낸다; P2, `go version -m`의 모듈 대체(`=>`)를 무시하여 대체된 코드가 원래 모듈로 기술된다; P3, 근거 폴더에 기록이 없음에도 표식 행 삭제와 슬롯 삭제가 `[관측]`으로 표시되었다. [관측]
- 변경 내용: `components.json`은 각 네이티브 파일의 고정된 버전과 SHA-256을 기록하며 `config/native-dependencies.json`과 다를 경우 생성기가 중단된다; 모듈 대체 시에도 중단된다; 두 가지 새로운 생성기 사례(또 다른 DuckDB 고정, 모듈 대체)는 둘 다 `THIRD-PARTY.txt`를 작성하지 않고 `1`로 종료된다; `runs/pg/cleanup.txt`는 정리 명령과 그 출력 및 재확인(표식 행 0개, 슬롯 `standby1`만 남음)을 담고 있다; `3f920dd`에서 다시 빌드된 키트는 12개 점검을 통과하였고 이 키트의 `THIRD-PARTY.txt` 및 `licenses/`는 키트 `6ffd767`의 것과 바이트 단위까지 동일하다(`observations/rebuild-3f920dd.txt`). [관측]
- PR #96의 두 번째 외부 검토(NOT YET)에서는 모듈 대체와 정리 기록이 해결되었음을 확인하였고, `scripts/components.py`가 DuckDB v1.5.6 설명과 라이선스 본문을 유지한 채 `config/native-dependencies.json`의 고정값을 데이터 파일로 복사하여 새 고정값 지정 후 다시 생성하면 빌드가 오래된 고지를 수용하게 되는 P2 한 건을 발견하였다. [관측]
- `scripts/components.py`는 이제 DuckDB 및 SQLite 고지를 직접 검토한 버전과 SHA-256을 보관하며, `config/native-dependencies.json`이 그 외의 다른 값을 고정할 때 데이터 파일을 작성하지 않고 중단하므로(`observations/components-case.txt`의 사례 F: exit `1`, `components.json` 작성되지 않음), 새로운 네이티브 고정값에는 고지 표와 `DuckDB-MIT.txt`를 직접 검토하는 작업이 필요하다. 데이터 파일과 `tools/third_party.py`는 이에 의해 변경되지 않았으므로 키트를 다시 빌드하지 않았다. [결정]

## 14. PR #96 고지 공백 보완
- 2026-11-18에 소유자는 13절이 남긴 두 공백을 보완하기로 결정하였으며, GitHub에서 태그 `v1.5.0-2`인 `zstd-jni`의 `LICENSE`와 태그 `rel_3_30_2_ga`인 `javassist`의 `License.html`을 내려받도록 허용하였다. [결정]
- 두 파일은 모두 `raw.githubusercontent.com`에서 내려받았으며(`1360` 및 `26255` 바이트), URL, 크기, SHA-256은 새 근거 폴더 `experiments/vslice/evidence/pilot-kit-notice-gaps-20261118`의 `observations/fetch.tsv`에 기록되어 있다. 이 파일들은 `License.html`이 변경 없이 `pilot/third-party/texts/Javassist-License.html`로 저장된 것을 제외하고 저장소 외부에 보관된다. [관측]
- `THIRD-PARTY.txt`의 `zstd-jni`(`BSD-2-Clause`) 기록은 이제 해당 `LICENSE`에서 가져온 해당 프로젝트의 저작권 줄인 `Copyright (c) 2015-present, Luben Karavelov/ All rights reserved`를 담고 있으며, 비고에는 URL이 명시되어 있다. [관측]
- `javassist` 기록은 이제 변경 없이 보존된 프로젝트 자체의 `License.html`인 `licenses/Javassist-License.html`도 참조하며, 여기에는 `MPL-1.1` 전문과 `MPL-1.1`, `LGPL-2.1`, `Apache-2.0` 중 하나를 선택할 수 있는 조건이 담겨 있다. `tools/third_party.py`는 이러한 프로젝트 `.html` 파일을 본래 이름으로 복사하며, 다른 전문들은 `<id>.txt`로 유지된다. [관측]
- 데이터 파일은 새 근거 폴더의 `scripts/components.py`로 다시 생성하기로 하였으며, 이는 직접 검토한 두 기록을 유지하고 `zstd-jni-1.5.0-2.jar`나 `javassist-3.30.2-GA.jar`가 키트에서 제외되거나 다른 jar가 `MPL-1.1`을 제공하면 데이터 파일을 작성하지 않고 중단한다(`observations/components-case.txt`, 사례 G 및 H: 종료 `1`, `components.json` 미작성). [결정]
- 키트 `verdandi-0.1.0-pilot.9ccf005-windows-amd64.zip`(340개 파일 및 `MANIFEST.json`)은 새 `scripts/check.py`의 14개 점검을 모두 통과하였다. 이는 13절의 12개 점검에 `zstd-jni` 저작권 줄 점검 하나와 `javassist`의 `MPL-1.1` 전문 참조 점검 하나를 더한 것이다. 첫 실행에서는 새 점검이 파일의 마지막 기록과 일치하지 않아 1건의 실패가 보고되었으나, 해당 패턴을 수정한 후 동일한 키트가 통과하였다(`observations/check-first.txt`, `observations/check.txt`). 키트 `3f920dd`와 비교할 때 유일한 차이는 새로운 `licenses/Javassist-License.html`과 `THIRD-PARTY.txt`의 두 기록뿐이며(`observations/kit-compare-3f920dd.txt`), jar, 실행 파일 또는 기타 파일은 변경되지 않았으므로 새로운 리허설은 실행하지 않았다. [관측]
- Windows 키트가 적재하는 `zstd-jni` jar 내부의 네이티브 라이브러리인 `win/amd64/libzstd-jni-1.5.0-2.dll`에서, PE 가져오기 표는 `KERNEL32.dll`과 `msvcrt.dll`만을 명시하고, 내보내기 표에는 모두 `Java_`로 시작하는 `107`개의 이름만 존재하며(`ZSTD_`로 시작하는 이름은 없음), COFF 기호 표에는 DLL 자체의 `.text` 절에 정의된 `ZSTD_*` 함수 기록 `359`개(서로 다른 이름 `358`개, `ZSTD_compress`, `ZSTD_decompress`, `ZSTD_versionNumber` 등)가 나열되어 있고, DLL에는 `Copyright` 문구가 들어 있지 않다(`observations/zstd-jni-native.txt`). 따라서 Zstandard 라이브러리는 다른 파일에서 불러오는 방식이 아니라 이 DLL 안에 직접 컴파일되어 있다. [관측]
- 해당 jar의 다른 `13`개 네이티브 라이브러리(Linux, FreeBSD, macOS, 32비트 Windows)는 바이트 문자열(각각의 Zstandard 함수 이름 및 `1.5.0` 문자열) 개수를 세는 방식으로만 확인하였으므로, 이들 역시 Zstandard 라이브러리를 담고 있다는 판단은 추론이다. [추론]
- Zstandard 프로젝트의 저작권 고지는 키트에 들어 있지 않다. `zstd-jni` 기재 내용의 설명에도 그렇게 적혀 있으며, 이를 추가하려면 GitHub에서 추가 내려받기가 필요하다. [근거 필요]
- 13절의 다른 한계는 그대로 유지된다. 파일 헤더에서 가져온 저작권 줄은 jar당 최대 3개이며, jar 내부로 셰이딩된 코드와 `duckdb.exe`로 컴파일된 제3자 코드는 다루지 않고, 이러한 고지가 각 라이선스를 충족하는지는 법률 자문이 필요하므로(6.5, 미결), 대장 `I-34`는 미결로 남는다. [관측]
- PR #97에 대한 1차 읽기 전용 외부 검토(NOT YET)에서는 Zstandard 관련 주장이 바이트 문자열 개수에만 근거하고 있음을 지적하였다. 이에 따라 앞서 기술한 DLL의 PE 및 COFF 표 확인 작업이 추가되었고, `THIRD-PARTY.txt`의 `zstd-jni` 설명에는 해당 Windows amd64 네이티브 라이브러리가 Zstandard 함수를 자체적으로 정의하고 있다는 내용이 반영되었으며, 다시 빌드된 키트는 14개 점검을 다시 통과하였다. [관측]

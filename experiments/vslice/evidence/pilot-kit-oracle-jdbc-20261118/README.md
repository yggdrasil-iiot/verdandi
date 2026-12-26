# pilot-kit-oracle-jdbc-20261118

- 대상은 Oracle JDBC 약관 사본을 포함하여 커밋 `741e46e`에서 빌드된 키트이다(대장 `I-34`, `docs/PILOT-KIT-THIRD-PARTY-20261117.md` 11절). [관측]
- `observations/oracle-license-check.txt`는 키트 zip으로부터 `scripts/check.py`에 의해 작성되며, 사본의 SHA-256과 크기, 각 Oracle JDBC jar의 `META-INF/license.txt`, 키트 `6ce0fb6` 및 로컬 Maven 저장소와 비교한 각 jar의 SHA-256, `THIRD-PARTY.txt`의 Oracle JDBC 단락을 포함한다. [관측]
- 근거 폴더의 `observations/terms-cases.txt`는 `tools/package.ps1`에서 `Get-OracleJdbcTerms`를 불러와 키트 `9064e08`의 네 jar(키트 `741e46e`와 동일한 파일들)로 만든 폴더들에 대해 다섯 가지 사례를 실행하는 `scripts/terms-cases.ps1`에 의해 작성된다. [관측]
- `observations/package.log`(빌드 출력, 키트 경로는 `<dist>`), `kit-THIRD-PARTY.txt`, `kit-MANIFEST.json`은 키트에서 가져온 사본이며, `scripts/manifest.py`가 `MANIFEST.json`을 작성하고 확인한다. [관측]

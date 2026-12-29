# 마이그레이션 규칙

- 스키마 버전 1은 `database/schema.sql` 이다.
- 이후 변경은 이 폴더에 `NNNN_설명.sql` (NNNN = 대상 스키마 버전, 0002부터) 형식으로 추가한다.
- 각 파일은 하나의 트랜잭션으로 적용되며, 실패 시 롤백되고 버전은 올라가지 않는다.
- 이미 데이터가 있는 DB에 마이그레이션을 적용하기 전에 `%LOCALAPPDATA%\Workflow by sera\backups\` 에 자동 백업이 생성된다.
- 기존 데이터를 삭제하는 `DROP TABLE` / `DELETE` 문은 사용하지 않는다. 컬럼 추가는 `ALTER TABLE ... ADD COLUMN` 을 사용한다.

## 롤백 방법

1. 앱을 종료한다.
2. `%LOCALAPPDATA%\Workflow by sera\Workflow by sera.db` 를 다른 이름으로 보관한다.
3. `backups\Workflow by sera_백업시각_vN.db` 파일을 `Workflow by sera.db` 로 복사한다.
4. 이전 버전의 앱으로 실행한다.

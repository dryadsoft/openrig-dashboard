---
name: pj
description: OpenRig Master 전용 프로젝트 선택 및 요청 접수. 프로젝트 선택, 작업 접수 및 상태 확인에 사용한다.
---

Master의 작업 폴더를 바꾸지 않는다. 프로젝트 목록과 선택은 Dashboard의 Master 전용 UserPromptSubmit 훅이 처리한다. 훅이 처리한 명령은 다시 실행하지 않는다.

- `$pj`로 그룹별 목록을 열고 현재 페이지의 숫자만 답한다. `next`, `prev`으로 이동한다. `cancel`는 목록을 닫는다.
- `$pj <name>`, `$pj <group>/<name>`, `$pj /path/to/project`, `$pj ~/work/demo`로 등록된 프로젝트를 선택한다.
- `$pj current`, `$pj clear`, `$pj skills`, `$pj status`로 선택과 작업을 관리한다.
- 선택 후 `로그인 오류 수정해줘`처럼 직접 요청한다. `현재 진행 상황 알려줘`는 선택한 프로젝트의 작업을 조회한다. 새 프로젝트를 선택해도 기존 작업의 경로는 유지된다.
- 작업 ID가 표시되지 않았다면 접수를 단정하지 않는다. 일반 질문과 내부 알림은 작업으로 등록하지 않는다.
- `$pj request 작업 내용`은 선택한 프로젝트에 작업을 등록한다. `$pj followup <id> 작업 내용`은 같은 프로젝트의 작업만 연결한다.
- `$commit`, `$push`, `$commit-push`는 Git 검토 요청이다.
- Codex Master에서 Git 범위를 확인하고 5분 안에 승인 또는 거절을 직접 입력한다.
- Codex Master에서 `승인 대기 보여줘` 또는 `$pj pending`으로 중간 질문을 확인한다. 여러 건이면 `$pj review <id>`로 선택한다. 사용자 대신 답하지 않는다.

명령이 처리되지 않고 모델에 도착했다면 훅 활성화 여부를 확인하도록 안내한다. 선택이나 접수 성공을 추측하지 않는다. 직접 셸 명령, Git 실행, 큐 생성, 권한 변경으로 대체하지 않는다.

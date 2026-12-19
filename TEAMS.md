# 동적 작업 팀 · 실험 기능

기존 팀과 분리된 로컬 Codex 팀을 사용합니다. 설치만으로 좌석을 기동하거나 기존 팀을 종료하지 않습니다. Master 활성화 전에는 기존 Q 동작을 유지합니다. 작업은 같은 macOS 또는 Linux 사용자 계정과 로컬 OpenRig 데몬을 공유합니다. 신뢰할 수 있는 프로젝트에서만 사용하세요. Git 작업 공간 분리는 보안 격리를 보장하지 않습니다.

## 교훈 승계

무인 모드는 기존 7개 작업 큐를 활용합니다. Master는 계획, Lead는 구현 지시, Build·Review·QA는 각자 결과에 선택적으로 교훈 하나를 제출합니다. 별도 모델 호출이나 추가 좌석 권한은 필요하지 않습니다. 재사용할 교훈이 없으면 생략합니다.

1. 교훈에는 같은 문제를 식별할 짧은 `topic`, 상황과 다음 행동을 담은 `advice`, 적용 범위 `scope`를 넣습니다. 적용 범위는 `role`, `project`, `master`입니다. 제출자의 역할과 프로젝트 경로는 관리자가 실제 작업에서 가져옵니다.
2. Lead는 취합 단계에서 근거가 있는 후보만 `recommend_lessons`로 추천합니다. Master는 최종 판정에서 `approve_lessons`에 후보 키와 통과한 검사명을 연결합니다. 예를 들어 Build가 제출한 교훈에 대한 응답은 `{"approve_lessons":{"build":"test"}}`를 기존 판정에 추가합니다.
3. 관리자는 독립 검증과 최종 승인, 동일 digest, 정상 종료와 보관을 확인한 뒤 채택합니다. 반려된 차수의 제안이나 검증이 빠진 제안은 후보로만 남깁니다. 취소된 작업은 자동 채택하지 않습니다.
4. 다음 작업에는 전체 공통, Master, 역할, 해당 프로젝트의 활성 교훈을 선별합니다. 작업별 제안과 출처는 별도로 남습니다. 요청 키워드와 역할을 고려해 메시지마다 최대 5건, 본문 합계 1,200자를 전달합니다. 작업 중에는 동일한 큐 본문을 재현하도록 배정 당시 선택을 고정합니다.
5. 무인 자동 채택분은 프로젝트 경로와 Codex 버전, 설정한 모델·effort 및 알려진 모델 버전에 묶입니다. 실행 구성이 달라지면 기존 자동 교훈을 새 구성에 주입하지 않습니다. 새 구성의 독립 근거와 재승인이 필요합니다. 공개되지 않은 모델 내부 변경은 감지할 수 없습니다. 일반 모드는 별도 검토한 공통·프로젝트 교훈을 계획과 새 역할 지침에서 참조하며, 자동 심사는 무인 모드에서 수행합니다.

동일 범위·구성의 같은 주제와 동일한 조언은 중복 저장하지 않습니다. 같은 주제에 서로 다른 조언이 채택되면 충돌로 보류합니다. 표현이 다른 유사 주제의 의미 검토는 Lead와 Master가 담당합니다. 90일간 전달·확인이 없거나 마지막 확인 후 180일이 지난 교훈은 다음 선별 시 만료됩니다. 전달 횟수는 실제 효과를 증명하지 않습니다. 교훈은 참고 자료이며 명령 권한이나 필수 검사 근거가 되지 않습니다. 인증 정보와 사적인 경로를 넣지 마세요.

```sh
python3 team_lessons.py list
python3 team_lessons.py history LESSON_ID
python3 team_lessons.py import-starter /absolute/project
python3 team_lessons.py curate SOURCE_ID build '주제' '검증된 상황과 다음 행동'
python3 team_lessons.py accept LESSON_ID
python3 team_lessons.py retire LESSON_ID
python3 team_lessons.py export
```

`import-starter`는 지정한 프로젝트의 후보만 추가합니다. 기존 위임 절차와 원본 파일을 변경하지 않습니다. `curate`는 검토한 starter 후보에서 새 요약을 작성합니다. 명시적으로 `--global-scope`를 추가하면 모든 프로젝트에 적용합니다. 공통 역할은 따옴표로 감싼 `'*'`입니다. `accept`는 해당 항목을 채택하고 같은 범위와 구성의 충돌 항목을 보관 처리합니다. `retire`는 전달 대상에서 제외합니다. 작업 중인 팀은 기존 배정 내용을 유지합니다.

저장 위치는 `~/.local/state/openrig-dashboard/teams/master/tasks.sqlite`입니다. `learned/global`, `learned/projects/<경로 해시>`, `learned/tasks/<작업 ID>/<차수>` 아래에 역할별 LEARNED.md를 생성합니다. 이 파일은 열람용입니다. 목록과 이력은 DB가 기준이며 내보내기 실패 시 export로 다시 생성합니다. 원래 OpenRig topology의 LEARNED.md는 유지합니다. 같은 계정의 로컬 서비스와 데몬을 신뢰할 수 있는 환경에서만 사용하세요.

## 런타임 호환성

Herdr의 M → 업데이트 관리 → 런타임 호환성에서 설치 버전과 전용 Codex 패키지 검증 상태를 구분합니다. AGY와 Claude Code는 PATH의 설치 버전 변경만 추적합니다. 두 런타임은 동적 팀의 무인 검증 및 자동 전환 대상에서 제외합니다.

```sh
python3 runtime_compat.py status
python3 runtime_compat.py test --version 0.178.0
python3 runtime_compat.py watch
```

- 현재 전용 Codex의 실제 버전을 확인하고 예시 버전을 바꾸세요. 무인 팀 기동 전에 해당 버전이 VERIFIED여야 합니다. 전용 실행기를 사용하는 로컬 데몬, 파일 기반 Codex 로그인, 기존 큐 허용 규칙이 필요합니다. CLI와 데몬의 OpenRig 설치를 일치시키세요.
- test는 버전이 지정되면 그 버전을 명시적으로 재시험합니다. 버전을 생략하면 전용 버전과 로컬 Homebrew 또는 npm의 설치 버전 중 높은 쪽을 검사합니다. Linux에서 미보관 후보를 준비하면 패키지 다운로드가 발생할 수 있습니다. 전역 CLI를 설치하거나 업그레이드하지 않습니다.
- 실제 모델 사용량이 발생합니다. 임시 HOME(동일 OS 계정)에 현재 auth.json을 0600으로 복사하고 기존 규칙 중 일치하는 rig 허용 규칙만 사용합니다. 별도 로컬 데몬, tmux, 임시 Git 저장소를 사용합니다. 시험 종료 시 임시 인증 사본과 환경을 정리합니다. 강제 종료나 전원 장애 후에는 /tmp/rigtest-* 잔여물을 확인하세요.
- Master, Lead, Build, Review, QA의 모델·effort, 권한과 실제 바이너리 버전, 7개 큐 완료, 테스트 및 독립 판정, 동적 4석의 복원 전후 대화 ID를 확인합니다. 샘플 작업 하나의 호환성 증거입니다. 다른 모델의 성능 보증이나 실제 프로젝트의 품질 표본으로 쓰지 않습니다.
- watch는 즉시 검사한 뒤 한 시간 간격으로 반복합니다. macOS에서 설치 버전보다 높은 Codex 앱 캐시는 추가 시험하며, 캐시만으로 자동 전환하지 않습니다. 별도로 실행하는 동안만 동작합니다. `python3 team_service.py --runtime`은 사용자 서비스 정의만 출력합니다. 자동 전환 정의는 여기에 `--promote`를 추가합니다. 등록과 시작은 별도입니다. 같은 식별자의 FAILED 또는 중단된 TESTING은 원인을 확인한 후 test로 재시도하세요. 검증 이력과 설치 버전 변경 기록은 ~/.local/share/openrig-codex/compatibility/에 남습니다.
- 자동 전환은 `python3 runtime_compat.py watch --promote`로 선택합니다. 현재 버전과 신규 후보가 모두 검증되고 동적 팀이 실행 중이지 않을 때 전용 실행기 대상을 전환합니다. 기존 프로세스를 재시작하지 않습니다. M의 미적용 좌석 업데이트는 유휴 좌석을 우선하고 Master를 마지막에 처리합니다. 전환 이후에는 수동 버전 변경에도 검증 조건이 유지됩니다.
- 바이너리, OpenRig CLI 빌드, 실행기 또는 정책 버전 변경은 재시험 대상입니다. 해당 버전을 사용한 팀의 검증 이후 실적에 중대 결함 또는 롤백 1건, 서로 다른 회귀 2건이 기록되면 QUARANTINED로 보류합니다. 자동 전환 모드는 활성 버전이 FAILED 또는 QUARANTINED인 경우 검증된 직전 버전으로만 복귀합니다. 대체 버전이 없거나 팀이 실행 중이면 전환을 보류합니다. 실행 중인 팀은 같은 버전에 고정되며 버전 불일치 시 새 좌석 기동과 복원을 차단합니다.

## 무인 모드 선택

새로 생성하는 로컬 Codex 팀에 적용합니다. 기존 Master를 덮어쓰거나 전역 설정을 변경하지 않습니다. 기존 정의와 다른 모드를 지정하면 시작을 중단합니다. 미리보기 역시 선택한 모드의 로컬 정의를 만드므로 처음부터 같은 옵션을 사용하세요.

```sh
python3 team_manager.py preview --unattended
python3 team_manager.py bootstrap --unattended
python3 team_manager.py serve --teams 2 --seats 9
```

Q 또는 T → N으로 등록한 작업을 처리합니다. T에서 무인 표시와 현재 단계, 대기 사유, 최종 판정을 읽을 수 있습니다. 원래 방식의 Master 직접 CLI 조작은 이 모드에서 사용하지 않습니다. 이 모드에서는 서비스가 큐를 통해 계획 → Lead 지시 → 구현 → 독립 리뷰와 QA → Lead 취합 → Master 판정을 진행합니다. 승인 보고는 로컬 대시보드에 기록합니다. 무인 모드의 기본 관리 한도는 9개이며 Master 하나와 팀별 4개 좌석을 확보합니다. 3개 팀 동시 실행에는 13개가 필요합니다.

- 전 좌석의 Codex approval은 never입니다. Master, Lead, Review, QA는 read-only이고 Build는 workspace-write입니다. Build의 일반 네트워크 접근과 임시 폴더 기본 쓰기를 끕니다. OpenRig가 추가하는 Git 메타데이터 및 관리 폴더는 별도로 존재합니다.
- 기존 Codex 규칙으로 rig whoami --json, rig queue list/show/claim/update가 허용돼야 합니다. 시작 전 현재 계정의 규칙을 검사합니다. 비어 있거나 충돌하면 차단합니다. 기존 allow가 샌드박스 밖에서 명령을 실행할 수 있으므로 신뢰하는 로컬 프로젝트와 계정에서만 사용하세요. 무인 모드는 기존에 허용된 다른 명령을 취소하지 않습니다. 사용자 전체 rules, 계정, 신뢰 설정을 자동 편집하지 않습니다.
- 관리 서비스만 작업을 분배합니다. 응답마다 원래 요청 본문, 발신·수신 좌석, 실제 종료 처리자, 작업 차수와 동결한 콘텐츠 해시를 확인합니다. 필수 검사가 누락되거나 PASS가 아니면 승인하지 않습니다. 권한 부족·형식 오류는 T에서 확인하며 자동으로 권한을 늘리지 않습니다. 세 번째 반려 시 추가 반복을 보류합니다.
- 서비스 중단은 `python3 team_manager.py disable`입니다. 작업·세션을 삭제하지 않습니다. 기존 수동 모드는 별도 환경에서 원래 절차를 그대로 사용할 수 있습니다. 이 옵션은 설치된 기존 팀이나 운영 서버를 자동 전환하지 않습니다.

## 일반 모드 실행 순서

1. P에서 이미 초기화된 Git 저장소 루트를 등록합니다. 원본의 커밋되지 않은 변경은 새 작업에 포함되지 않습니다. 필요한 하위 모듈은 먼저 초기화해야 합니다.
2. 사용할 고정 체크아웃에서 `python3 team_manager.py preview`로 Master 실행 계획을 확인합니다. 경로, 계정, 모델, 네트워크, 권한과 기존 이름 충돌을 확인합니다. 미리보기는 로컬 정의와 빈 DB를 만들며 좌석은 실행하지 않습니다.
3. 실제 사용을 시작할 때 `python3 team_manager.py bootstrap`을 실행합니다. 새 Master 한 명이 실행되며 사용량이 발생할 수 있습니다. 이미 기동을 시도한 좌석은 대화 확인 없이 새로 만들지 않습니다. 기존 starter는 유지합니다.
4. 별도 터미널에서 `python3 team_manager.py serve --teams 3 --seats 8`을 실행합니다. Master를 포함한 관리자 기동 한도이며 외부의 수동 호출과 기존 휴면 관리자에 의한 기동까지 제한하지는 않습니다. 처음에는 작은 테스트 저장소를 사용하세요.
5. Herdr에서 T로 상태를 확인하고 N으로 접수합니다. 활성화 후 메인 Q는 선택한 프로젝트의 요청을 Master에 등록합니다. 일반 팀 직접 배정은 동적 관리가 꺼진 상태에서 가능합니다. T에서 서비스 비활성 중 미리 접수한 요청도 서비스 시작 시 처리됩니다.
6. 관리 중단에는 `python3 team_manager.py disable`을 사용합니다. 진행 중인 관리 주기는 끝까지 실행될 수 있습니다. 기존 세션과 큐, 파일은 보존합니다. 재개 시 같은 코드와 경로에서 bootstrap과 serve를 실행합니다.

서비스 등록이 필요하면 `python3 team_service.py`로 현재 호스트용 정의를 출력합니다. Mac에서는 사용자 LaunchAgent로 20초 주기의 단일 실행, Linux에서는 사용자 systemd 서비스로 상시 실행합니다. 도구는 등록하지 않습니다. 출력에 고정된 체크아웃과 실행 파일 경로가 들어 있으므로 이동 후 다시 생성하세요. 타이머와 직접 실행을 동시에 사용하지 마세요. 프로세스 잠금이 중복 실행을 차단합니다.

## 작업 검토

- T → Enter에서 요청 원문, 팀, 시도, 프로필, 완료 기준, 경과와 대기 사유를 확인합니다. C는 취소 요청입니다. 실행 중인 작업은 Lead에게 중단을 요청하며 손실 가능성이 있는 상태에서 강제 종료하지 않습니다.
- Master가 직접 받은 요청은 `request PROJECT EVENT_ID`로 원문을 표준 입력에 전달합니다. 재시도는 원래 이벤트 ID를 사용합니다. 후속 요청은 `--parent TASK`로 연결합니다.
- Master가 `plan TASK ui normal '완료 조건' --check android --resource device1 --recommend '선정 근거'`로 제안하면 T에서 Y로 승인합니다. 추천 모드를 지정하지 않은 계획은 저장된 정책에 따라 바로 대기열로 갑니다. `--after TASK`는 먼저 등록한 선행 작업을 지정합니다. 기기·포트 등 공유 자원은 동일한 이름을 명시해야 직렬화됩니다.
- P는 T 화면 안에서 향후 역할별 모델을 고정하거나 해제합니다. 프로필 예시는 `{"runtime":"codex","model":"gpt-6.2-sol","effort":"medium"}`입니다. S는 선택 작업의 실적과 후보를 비교합니다. 설정 변경은 기존 실행 프로세스를 교체하지 않습니다.
- 작업별 Lead는 위임 큐에 포함된 명령을 따릅니다. 최초 팀원 호출은 Lead가 대상에 on-demand 태그를 붙여 등록한 대기 큐를 관리자가 확인합니다. 기존 휴면 팀원은 호스트의 기존 관리자가 복구합니다. 종료된 좌석을 무조건 새로 시작하지 않습니다.
- Master는 결과 큐 ID를 receive로 확인하고 증거를 읽은 뒤 decide로 판정합니다. 반려 시 같은 팀의 다음 차수를 사용합니다. 사용자 보고 후 reported에 근거를 남깁니다. 보고·승인 명령은 실제 Master 좌석에서만 실행합니다. 큐 발신 주소는 단독 인증 수단이 아닙니다. 동일 로컬 계정과 데몬을 신뢰하는 환경에서만 사용합니다.
- 검증 대상은 HEAD, Git 인덱스, 추적 파일, 무시되지 않은 신규 파일과 하위 모듈 내용입니다. 기기와 빌드 환경은 별도 근거를 요구하세요. 리뷰·QA 제출은 작업 ID와 동일한 digest가 있는 개별 JSON 큐가 필요합니다. 코드가 바뀌면 다시 검증합니다.
- 관리는 자동 커밋·병합·푸시·배포·worktree 삭제를 수행하지 않습니다. 보관 후 `python3 team_manager.py restore TASK`는 보관 스냅샷에서 기존 팀을 명시적으로 복원합니다. 원래 판정은 유지되며 이 동작만으로 새 작업이 배정되지 않습니다.

## 기록과 제한

상태 디렉터리는 `~/.local/state/openrig-dashboard/teams`입니다. master 아래에 작업·성과 DB, rigs 아래에 팀 정의와 소유권, jobs 아래에 작업별 브랜치와 worktree를 보존합니다. 백업 시 원본 저장소의 Git 메타데이터도 보존하세요. 요청 원문과 증거에 인증 정보를 넣지 마세요.

성과 CLI는 `python3 team_profiles.py --root ~/.local/state/openrig-dashboard/teams/master settings`로 확인합니다. record, report, recommend는 각 함수 인자를 JSON으로 받습니다. 자동 배정은 configure의 auto 모드에 정확한 버전의 baseline, candidates, ready_until이 필요합니다. 90일 이내 완료, 14일 이상 관찰, 후보 50건과 기준 20건 이상, 품질 검사와 신뢰구간 조건을 만족해야 합니다. 초기 팀 완료 기록은 관측 모델 버전과 사후 증거를 확인하기 전까지 검증 표본에서 제외합니다. 역할별 독립 근거는 별도 입력합니다.

동적 팀은 현재 Codex만 기동합니다. 검증되지 않은 계정·권한 변경은 차단합니다. team_switch.py는 기존 일반 유휴 좌석의 런타임 전환용 별도 도구입니다. preview와 명시적인 승인 해시를 받은 apply를 구분합니다. 실제 관측된 대상 모델, 실행 파일, 안전한 유휴 상태가 필요합니다. Claude Code는 환경 검증이 필요하고 AGY는 effort 검증 전까지 전환이 차단됩니다. 동적 팀과 Master는 이 도구의 대상에서 제외됩니다.

실패 시 강제 재시작에 앞서 T의 작업 이력, 실제 큐, 좌석 상태, 소유권 기록과 스냅샷을 대조합니다. 관리 중단 후에도 기존 수동 복구·업데이트 메뉴를 이용할 수 있습니다. 재부팅 후 Master가 중지돼 있으면 자동 기동을 가정하지 말고 기존 대화 복구를 확인하세요.

## 실환경 복원 확인

- Codex 0.178.0과 0.179.0의 workspace-write 좌석은 기본 실행기로 재개할 때 `Cannot confirm --add-dir in the current workspace before resuming.` 오류가 발생할 수 있습니다. 이 Mac에서는 기존 OpenRig 전용 Codex 실행기를 데몬 경로에서 우선해 원래 허용 경로를 유지한 채 복원했습니다. 관리 서비스의 PATH만 바꿔서는 이미 구동 중인 데몬의 경로가 바뀌지 않습니다.
- restore는 진행 중인 시도 번호를 저장합니다. 완료 이벤트가 늦으면 같은 번호를 조회합니다. 시간 초과 후 같은 명령을 다시 실행해도 저장된 시도가 있으면 상태만 확인합니다. 부분 복원 시 정상 좌석을 유지하고 실패한 좌석만 확인하세요. 대화 보존 여부는 원래 ID와 비교해 확인합니다.
- Mac 격리 시험은 관리 좌석 9개를 허용했습니다. 4인 팀 2개와 Master가 동시에 모두 실행되는 구성입니다. 테스트에서는 일부 명령을 개별 승인했습니다. 사용 환경의 승인 정책에 따라 추가 입력이 필요할 수 있습니다.

## 2.15 무인 운영

macOS 팀 서비스는 Master 1석과 독립 팀 최대 3개(팀당 4석)를 합쳐 13석까지 사용합니다. 등록된 프로젝트에서만 작업을 요청하세요. 결과는 별도 worktree에 보관합니다. 병합, 배포 또는 푸시를 자동으로 수행하지 않습니다.

프로젝트 또는 작업 범위에서만 research와 architect 보조 자문을 수동 지정할 수 있습니다. 기본값은 꺼짐입니다. 예시 설정은 `{"runtime":"agy-plain","model":"gemini-4-neon-high","effort":"high","runtime_version":"1.6.0"}`입니다. 설정하면 해당 범위의 무인 작업 요청 원문을 외부 CLI에 보냅니다. 기밀 요청에는 사용하지 마세요. AGY는 샌드박스 계획 모드에서, Claude Code는 로그인한 경우 도구 없이 호출합니다. 버전 변경, 로그인 실패, 응답 검증 실패 시 자문 없이 진행하며 작업 상세에 표시합니다. 직접 파일을 수정하거나 검증을 승인할 권한은 주지 않습니다. 필수 좌석은 Codex를 유지합니다.

무인 팀의 큐 대기·처리 시간은 작업 ID와 시도 차수별로 기록합니다. 같은 큐를 다시 읽어도 중복 계산하지 않습니다. 아래 예시의 ID와 증거는 실제 확인한 값으로 바꾸세요. followup은 검토 시각을 기록합니다. 확인한 결함은 지울 수 없습니다. 별도 근거로 확인한 모델 리비전만 model_versions에 역할별로 추가합니다. 14일 경과만으로 결함이 없다고 간주하지 않습니다.

```sh
root="$HOME/.local/state/openrig-dashboard/teams/master"
python3 team_profiles.py --root "$root" timings '{"task_id":"TASK_ID"}'
python3 team_profiles.py --root "$root" followup '{"task_id":"TASK_ID","proof":"검증 기록 경로","omission":false,"regression":false,"rollback":false,"serious_defect":false}'
```

## macOS 로그인 복구

GitHub 설치본의 검증된 서비스 진입점과 기존 인증 데몬 시작 도구를 사용하는 Mac 전용입니다. 무인 Master를 이미 활성화한 계정에서만 사용하세요. 데몬과 Kernel의 준비를 확인하고, 이전 부팅에서 실행 중이던 Master와 미완료 작업의 기존 좌석만 복원합니다. 작업을 새로 등록하거나 명령을 재전송하지 않습니다. 수동 중지한 좌석과 보관한 팀은 유지합니다.

최초 등록 전에 같은 이름의 파일과 서비스가 없는지 확인합니다. 서비스 진입점은 기동 시 Herdr가 관리하는 공식 GitHub 설치본을 검증하고 그 버전의 복구 로직을 불러옵니다.

```sh
install -m 600 login_entry.py "$HOME/.config/openrig-dashboard/login_entry.py"
agent="$HOME/Library/LaunchAgents/local.openrig.dashboard.login.plist"
python3 team_service.py --login > "$agent"
plutil -lint "$agent" && launchctl bootstrap "gui/$(id -u)" "$agent"
```

로그인 후 실패 시 launchd가 30초 간격으로 재시도합니다. 같은 부팅에서 최대 20회 확인하며, 응답이 불확실한 좌석은 재실행하지 않습니다. 완료 시 프로세스가 종료되는 것이 정상입니다. 상태는 `~/.local/state/openrig-dashboard/teams/login-recovery.json`과 `~/Library/Logs/local.openrig.dashboard.login.*.log`에서 확인합니다. 복원 보류 시 Dashboard M의 복구 메뉴를 사용하세요. 자동 복구만 해제하려면 `launchctl bootout "gui/$(id -u)" "$agent"` 실행 후 해당 plist를 LaunchAgents 밖으로 옮기세요.

## Ubuntu 부팅 복구

기존 openrig-daemon.service, rig-leads.service와 openrig-dashboard-teams.service를 사용하는 호스트에서는 로그인 복구를 팀 관리자의 시작 전 단계로 연결합니다. 기존 팀 관리 서비스의 Restart=on-failure와 RestartSec=30s를 사용합니다. 진행 중인 작업이 없는지 확인하고 설정을 백업한 뒤 최초 등록합니다.

```sh
install -m 600 login_entry.py "$HOME/.config/openrig-dashboard/login_entry.py"
dir="$HOME/.config/systemd/user/openrig-dashboard-teams.service.d"
mkdir -p "$dir"
python3 team_service.py --login > "$dir/30-login.conf"
systemctl --user daemon-reload
systemctl --user restart openrig-dashboard-teams.service
```

복원은 기존 Lead 관리기와 잠금을 공유합니다. 수동 중지한 좌석은 그대로 두며 현재 부팅에서 이미 확인한 대화는 다시 실행하지 않습니다. 해제할 때는 추가한 30-login.conf만 제거한 후 daemon-reload를 실행합니다.

### Codex 좌석 적용 기록

업데이트 관리 → Codex → 좌석 적용 및 복구에서 좌석별 적용 기록을 확인하고 대기 중인 자동 재시도를 일괄 취소할 수 있습니다. 기록에는 최근 200건을 보관하며 화면에는 최근 30건이 표시됩니다.

관리 서비스가 활성화된 상태에서 적용을 승인하면, 작업 중인 좌석은 최대 24시간 동안 유휴 상태를 기다립니다. 서비스는 한 주기에 한 좌석만 재시작합니다. 대상 버전, 프로세스, 대화가 달라지거나 재시작 결과가 불확실하면 자동으로 다시 실행하지 않습니다. 이전 플러그인에서 보류된 좌석은 다시 적용해야 합니다.

Master는 다른 일반 좌석의 보류와 관계없이 마지막에 검사합니다. 실행 중인 동적 팀이나 Master의 미완료 작업이 있으면 기다립니다. 실행 중인 동적 팀은 자동 재시작 대상에서 제외합니다.

## Master 작업 분류

v2.16.0부터 무인 관리 서비스를 사용하는 경우 Q 또는 T → N에서 새 요청을 등록합니다. T에서 처리 방식과 결과를 확인하고 Enter로 근거, 격리 작업 경로, 팀 승격 사유를 봅니다. 이미 발송한 계획 큐에는 이전 형식을 유지합니다. 개별 좌석에 직접 입력하는 채팅은 이 등록 경로를 거치지 않습니다.

| 요청 | 동작 |
| --- | --- |
| 읽기 전용 질문 | Master가 답변과 확인 근거를 남깁니다. |
| 짧은 문구 수정 | Master가 기존 Markdown 또는 텍스트 파일 한 곳의 변경 전후 문구를 제안합니다. 서비스가 격리 worktree에 적용한 뒤 Master가 diff와 필수 검사를 검증합니다. |
| 저위험 단일 파일 수정 | 팀 정의만 준비하고 Build 한 명을 실행합니다. Master가 동일한 변경본을 검토하고 QA와 모든 지정 검사의 결과를 남깁니다. |
| 그 밖의 구현 | 기존 Lead, Build, Review, QA 절차와 Master 판정을 유지합니다. |
| 커밋, 푸시, 커밋 푸시 | 아래 Git 승인 절차를 사용합니다. |

저위험 판단에 확신이 없거나 독립 리뷰, 실기기 검증, 지정 자문이 필요한 작업은 처음부터 전체 팀에 맡깁니다. Build 단독 작업은 한 파일에서 추가·삭제 합계 80줄 이내로 제한합니다. 범위 초과, 검증 실패, 증거 누락, Master 반려 시 같은 작업 경로를 보존하고 새 시도 번호로 전체 팀에 넘깁니다. 승격 시 검증 인원이 부족하지 않도록 팀 정원은 미리 확보합니다. 경량 작업에서 제안한 교훈은 후보로만 저장하며 전체 팀의 검증된 조합 통계에 넣지 않습니다.

### Git 승인

- `커밋`과 `커밋 푸시`는 선택한 원본 프로젝트의 스테이징된 파일만 대상으로 합니다. `푸시`는 미푸시 커밋만 보냅니다. 격리된 worktree 결과는 자동 병합하지 않습니다.
- `변경된파일 모두 commit push 진행해` 또는 `변경사항 전부 커밋해줘`는 무시되지 않은 미추적 파일과 변경된 하위 저장소까지 검토합니다. Master가 전체 작업을 제안하면 **Git 범위 확인**에서 G로 먼저 범위를 확인합니다. 실행 권한은 부여되지 않습니다.
- Master는 파일을 저장소·논리 단위로 나누고 필수 검사 근거를 제출합니다. 프로젝트 지침에 명시된 scope:audit, quality:delivery, Production Loop, docs:verify 결과도 확인합니다. 읽기 전용 환경에서 실행할 수 없고 해당 변경본의 기존 근거가 없으면 검토가 보류됩니다.
- T → Git 승인 대기 → Y에서 파일, 커밋 제목, 원격과 검증 근거를 검토합니다. 마지막 페이지에서 Y를 누르면 표시한 파일만 스테이징하고 커밋합니다. 푸시 요청은 각 하위 저장소의 원격 커밋을 먼저 확인한 뒤 상위 저장소의 참조를 커밋합니다. 현재 브랜치와 이름이 같은 origin 추적 브랜치만 지원합니다. 기존 미푸시 커밋은 별도 푸시로 처리합니다.
- 부분 스테이징, 민감 파일 의심, 바이너리, 링크, 이미 기준 커밋이 바뀐 하위 저장소는 직접 확인이 필요합니다. 배포와 강제 푸시는 지원하지 않습니다.

### Git 보류와 재개

T에서 이전 버전의 차단된 요청을 선택하고 **G**로 재검토합니다. 작업 ID는 유지하고 시도 번호를 올립니다. 대상이 바뀌면 이전 승인을 사용할 수 없습니다. 중간 실패 시 Enter로 완료 기록과 인덱스·원격을 확인하세요. 확인된 커밋이 있으면 **Y**로 남은 작업을 검토하고 재승인합니다. 기록과 HEAD가 다르면 중지합니다. 이미 완료된 커밋이나 푸시를 자동으로 되돌리거나 반복하지 않습니다.

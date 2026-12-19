**사람용 사용 설명서** · [한국어](README.md) · [English](README.en.md)

**AI용 운영 설명서** · [한국어](AI.md) · [English](AI.en.md)

# OpenRig Dashboard

**Linux 및 Mac 지원** · Herdr TUI · v2.20.13

무인 팀에서 [AGY 관리 좌석](TEAMS.md#agy-관리-좌석)을 선택할 수 있습니다. T → P에서 프로젝트별로 Lead를 먼저 설정하세요. 여러 소스 파일 편집, 신규 파일 작성, 코드 검토, 격리 테스트·빌드 및 Git 검토를 지원합니다. 기존 Codex Master와 일반 AGY 세션은 유지합니다.

프로젝트별 빌드와 검사는 [저장소 스크립트 연결 방법](TEAMS.md#프로젝트별-실행과-추가-작업)을 참고하세요. 추가 설치 없이 기존 검증 절차를 연결할 수 있습니다.

공식 GitHub 설치본은 무인 Master에 `$pj`를 자동으로 연결합니다. Master에서 `/hooks` 신뢰 상태를 확인한 뒤 `$pj`를 입력하고 번호로 프로젝트를 선택할 수 있습니다. 선택 후 `로그인 오류 수정해줘`처럼 요청하면 접수 ID와 프로젝트 경로가 표시됩니다. 직접 접수할 때는 `$pj request 작업 내용`도 사용할 수 있습니다. [설치 및 사용법](TEAMS.md#master-프로젝트-선택)

AGY와 Claude Code에서 프로젝트 요청을 접수하려면 [전용 세션 안내](TEAMS.md#외부-세션과-단계별-검토)를 확인하세요. 훅이 실행되지 않으면 Dashboard **T → J**에서 번호를 선택하고 `로그인 오류 수정해줘`처럼 요청하세요. 외부 모델의 단계별 자문은 기본적으로 꺼져 있습니다.

무인 서비스에서 Q 또는 T → N으로 접수하면 Master가 직접 답변, 문서 수정, Build 단독 작업, 독립 팀을 선택합니다. 전체 파일은 `변경된파일 모두 commit push 진행해`로 요청하세요. Master 대화창에서 범위를 읽고 `승인` 또는 `거절`을 입력하세요. 승인한 범위는 검증 통과 후 추가 입력 없이 실행합니다. [작업 분류와 Git 승인](TEAMS.md#master-작업-분류)

무인 팀은 Lead와 Master의 검토를 통과한 교훈을 다음 작업에 전달합니다. `python3 team_lessons.py list`와 [교훈 승계](TEAMS.md#교훈-승계)에서 범위와 근거를 확인하세요.

M → 업데이트 관리 → 런타임 호환성에서 설치 버전과 Codex 검증 결과를 확인합니다. [격리 시험과 자동 전환](TEAMS.md#런타임-호환성)은 별도로 실행합니다.

대시보드는 Kernel을 제외한 일반 좌석을, 복구·업데이트 화면은 Kernel을 포함한 Codex 좌석을 집계합니다. 휴면은 자동 호출 등록이 확인된 좌석, 수동 중지는 직접 다시 호출해야 하는 좌석입니다. 예기치 않게 끊긴 좌석은 오프라인으로, 등록 정보를 확인할 수 없는 좌석은 확인 필요로 표시합니다. Linux idle-bridge의 status는 자동 호출 등록 여부를 읽기 전용으로 조회합니다.

Herdr에서 로컬 OpenRig 팀의 상태와 작업 큐를 확인하고, Lead에게 작업을 맡기거나 팀원을 호출할 수 있는 팝업입니다. 새 워크스페이스를 만들지 않습니다.

**AGY 지원** · Mac의 `agy-plain`과 Linux의 `antigravity`는 AGY로 표시됩니다. `W`는 저장된 대화를 확인한 뒤 호출합니다. `S`와 `A`는 기존 자동 호출 연동, 실행 대화, 빈 입력창과 작업 상태를 검증한 팀원만 휴면 처리합니다. AGY 터미널은 먼저 분리하세요. Mac에서는 기존 자동 호출 기록이 필요합니다. 미지원 런타임의 직접 호출과 중지는 잠깁니다.

재부팅 후 **M → 고급 설정 → 복구만 실행**에서 연결이 끊긴 Codex Lead를 점검합니다. 이전 부팅에서 시작된 세션이고 저장 대화가 있으며 기존 터미널·작업·입력 검사를 통과한 경우에만 복구합니다. Linux 유휴 관리 서비스는 Kernel 준비 후 타이머 실행 시에도 재시도합니다. 수동으로 중지한 좌석은 그대로 둡니다.

## 동적 팀 관리 (선택 기능)

메인 화면에서 T를 누르면 작업 이력, 실행 프로필, 성과를 확인합니다. Master와 관리 서비스는 별도 활성화합니다. [실행 절차 및 제한](TEAMS.md)을 먼저 확인하세요.

## AGY 관리

- AGY 좌석이 있으면 **M → 업데이트 관리 → AGY → 설치·배포 버전 확인**에서 로컬 CLI와 공식 배포 버전을 비교합니다. 조회에 실패하면 미확인으로 표시합니다. 실행 중인 좌석의 버전은 설치 버전과 다를 수 있습니다.
- **AGY 업데이트**를 실행하기 전에 작업을 마치고 AGY를 휴면 처리하세요. 현재 버전과 대상 버전을 검토하고 Y로 승인하면 공식 배포 파일을 내려받아 검증하고 기존 실행 파일을 백업한 뒤 교체합니다. 대상은 이 장비의 `~/.local/bin/agy`입니다. Codex 업데이트와 별도로 실행합니다.
- **AGY 이전 버전 복원**에서 백업이 없으면 이전 공식 버전 번호(`x.y.z`)를 입력합니다. Esc로 취소할 수 있습니다. 복원 후 설치 버전을 다시 확인하세요. 다음 실행 시 AGY 자체 업데이트로 버전이 바뀔 수 있습니다. 작업이 필요할 때 W로 호출한 뒤 기존 대화가 이어지는지 확인하세요.
- **고급 설정 → AGY 연결 점검·복구**에서 실행 대화와 저장 ID를 점검합니다. 의도적으로 중지한 좌석은 그대로 둡니다. 비정상 종료된 좌석은 작업·보류 입력·기존 터미널이 없는 경우에만 개별 확인 후 복원하고 대화를 다시 검증합니다. **재부팅 전 대화 점검**에는 실행 중인 AGY가 포함됩니다.
- 자동 호출 결과가 불분명하면 기존 큐 항목과 실제 세션부터 확인하세요. 대화가 확인되지 않을 때 새 대화로 강제 실행하지 마세요. 정기 스냅샷은 OpenRig가 자동으로 선택할 때만 휴면 전 대화를 이어받을 수 있습니다. Mac 관리자 또는 Linux 휴면 연동을 유지하세요. Claude 등 미지원 런타임은 휴면·복구 대상에서 제외됩니다.

## 처음 사용하는 순서

처음 설치한다면 [직접 따라 하기](#manual) 또는 [AI 설치 지침](#ai-install)부터 확인하세요. 좌석이 실행되는 장비에서 팝업을 엽니다.

1. 단축키를 등록했다면 Herdr 접두키(기본 `Ctrl+B`)를 눌렀다 놓고 소문자 `d`를 누르세요. `herdr plugin action invoke local.openrig.open`으로도 열 수 있습니다. 좌석 조작에는 가로 48칸, 세로 10줄 이상이 필요합니다.
2. 상단의 장비명과 팀을 확인하고 `R`로 갱신하세요. `Tab`으로 작업 큐를 열고 작업을 골라 `Enter`로 상세를 읽습니다. 상세를 닫은 뒤 `Tab`으로 좌석 목록에 돌아옵니다. 좌석에서 `Enter`를 누르면 실제 터미널에 연결됩니다. `Ctrl+]`로 분리하세요.
3. `P`에서 이름을 검색하거나 `+`로 폴더를 등록하세요. 하단 경로를 확인하고 `Enter`로 선택합니다. 선택은 다른 팀에도 유지됩니다. 경로 없이 요청하려면 `P`에서 `Ctrl+D`로 해제하세요.
4. 원하는 Lead(★) 행에서 `Q`를 누르고 요청을 입력하세요. `Enter`로 대상·경로·본문을 검토합니다. 연습할 때는 `N`으로 돌아가세요. 실제로 보낼 때만 `Y`를 누르고 팝업을 다시 열어 `Tab`으로 큐를 확인하세요.
5. 메인 화면의 `X`는 팝업만 닫습니다. 여러 팀의 유휴 팀원을 한꺼번에 종료하려면 `A`에서 전체 대상과 자동 호출 가능 여부를 먼저 확인하세요.

**상태 읽기** · 대기는 실행 중인 좌석입니다. 휴면은 자동 호출이 등록된 상태입니다. 수동 중지는 필요할 때 `W`로 호출하세요. 오프라인·확인 필요는 `R`로 갱신한 뒤 `M`에서 원인을 확인하세요. 두 화면의 집계 범위가 다르므로 좌석명과 런타임을 먼저 비교하세요.

[단축키](#사용법) · [프로젝트](#프로젝트-선택) · [복구](#복구와-버전-관리) · [플러그인 업데이트](#업데이트-및-제거)

## 복구와 버전 관리

기본 선택인 **점검 및 자동 복구**에서 Enter로 계획을 확인하고 Y로 시작하세요. 로컬 복구 후 설치된 최신 버전이 더 높으면 전용 버전을 변경하고 유휴 좌석에 적용합니다. 마지막으로 실행 버전과 대화 연결을 확인합니다. 연결이 끊길 수 있는 데몬 재시작은 별도로 묻습니다.

**업데이트 관리**는 항상 두 번째 메뉴입니다. 설치 기준 최신은 이 장비의 Homebrew 또는 npm 설치 버전과 일치한다는 뜻입니다. 더 높은 버전이 설치되면 전용 버전 → 설치 버전이 표시됩니다. 대상을 먼저 고르세요. Codex → 버전 관리에서 업데이트·새로고침·복원을 선택합니다. 적용할 좌석이나 데몬 문제가 있으면 Codex → 좌석 적용 및 복구가 표시됩니다. Esc로 한 단계씩 돌아갑니다.

문제가 있으면 다음 작업이 자동으로 선택됩니다. 보류 항목 처리나 세션 확인을 마치고 돌아오면 Enter로 다시 점검하세요. 보류 해제·종료와 세션 종료는 자동으로 실행하지 않습니다. **세션 및 보류 관리**에서 개별 항목을 처리하고 **고급 설정**에서 대화 점검이나 업데이트 없는 복구를 실행할 수 있습니다.

**세션 종료·정리**에서 좌석을 선택하고 Enter로 검사한 뒤 Y로 확인합니다. 유휴 좌석은 Codex와 tmux를 종료하고, 끊긴 좌석은 남은 연결 기록을 정리합니다. 대화 기록은 보존합니다. 종료한 좌석은 `rig launch <rig> <node>`로 다시 시작해야 할 수 있습니다. 연결된 터미널, 작업, 입력 대기 또는 실행 신원 불일치가 있으면 종료를 보류합니다.

**재부팅 전 대화 점검**은 실행 중인 Codex·AGY 좌석의 관리 상태와 저장 대화 연결을 읽기 전용으로 확인합니다. 의도적으로 중지한 좌석은 제외하며 실제 재부팅 시험과는 별개입니다. 0.178.0의 지원되는 workspace-write 복원은 기존 추가 경로를 쓰기 허용 목록으로 전달합니다. 권한 모드와 승인 설정은 유지하고 사용자 지정 경로 목록은 덮어쓰지 않습니다.

대시보드와 복구 메뉴에서 **B**를 누르면 Kernel을 포함한 로컬 보류 항목을 확인합니다. Enter로 상세를 열고 ↑↓로 처리 방법을 고르세요. 보류 해제는 진행 중으로 전환하고 담당자에게 알림을 요청합니다. 후속 작업이 없는 경우에만 종료하세요. 사유를 입력한 뒤 Y로 확인합니다. 확인된 요청은 이 장비의 operator-human@kernel 세션에서 실행됩니다. 운영 좌석 신원을 확인할 수 없으면 변경을 중단합니다. Hook 승인과 데몬 재시작은 별도입니다.

좌석 업데이트도 단순 대기와 진행 중인 작업을 구분합니다. macOS에서 전용 경로 적용 후에도 CODEX_HOME 불일치가 나타나면 **다음  데몬 재시작 후 좌석 적용**을 선택하세요. 기본 홈으로 확인된 경로를 시작 명령에 명시합니다. 재시작 후 검사를 통과한 좌석에만 자동으로 적용합니다. 개별 계정 설정이나 OpenRig의 재시작 거부를 무시하지 않습니다.

데몬 재시작 전 전체 로컬 큐와 좌석을 검사합니다. 단순 대기 항목은 그대로 보존하며 재시작을 막지 않습니다. 진행 중인 작업, 승인·입력 대기, 보류된 작업, 상태가 불분명한 좌석은 사유를 표시하고 재시작을 보류합니다. 확인 화면에서 Y를 누르면 상태를 다시 검사합니다.

대시보드에서 **M**을 누르세요. 좌석 조회가 실패해도 관리 화면을 열 수 있습니다. 설치 폴더에서는 `sh start.sh manage`로 같은 화면을 바로 실행합니다. **R**은 다시 조회하고, **Enter**는 선택한 메뉴를 엽니다. 변경은 검토 화면에서 **Y**로 확인합니다. 좁은 화면에서는 PgUp과 PgDn으로 결과를 읽으세요.

상단의 적용 목표는 이 장비에서 선택한 Codex 버전입니다. Kernel과 일반 좌석의 적용률은 **목표 버전과 일치하는 실행 좌석 수 / 전체 실행 좌석 수**입니다. 중지 좌석은 분모에서 제외하며 미확인 좌석은 완료로 계산하지 않습니다. R로 새로고침하세요.

**미적용 좌석 원인 확인**은 재시작 계획만 조회합니다. 데몬이 전용 경로를 사용하지 않으면 **데몬 재시작 및 좌석 복구**에서 연결 중단 안내를 확인하세요. 작업과 세션 검사를 통과해야 진행됩니다. 이후에도 이전 버전으로 실행 중인 좌석은 **미적용 좌석 업데이트**를 선택해 적용하세요. `settings_drift`가 표시되면 실행 설정을 점검하세요. 강제 전환하지 않습니다.

- **OpenRig 복구**는 로컬 Kernel과 팀별 Lead를 확인합니다. Linux에서는 설치된 사용자 서비스 `openrig-daemon.service`와 `rig-leads.service`를 이용합니다. 실행 중이거나 수동으로 중지한 좌석은 강제로 재시작하지 않습니다. 개별 복원에서는 스냅샷과 다른 좌석에 미치는 영향을 확인합니다.
- **Codex 업데이트**는 이 장비에 설치된 Homebrew(macOS) 또는 npm 전역 패키지(Linux x86_64)와 전용 버전을 비교합니다. 더 높은 설치 버전이 있을 때만 표시됩니다. macOS는 같은 버전의 Codex 캐시가 있으면 우선 사용하고 없으면 Homebrew에서 복사합니다. macOS는 서명을, Linux는 같은 버전의 공식 npm 아카이브의 SHA-512를 확인합니다. 두 환경 모두 버전 전환 전에 Codex와 보조 실행 파일을 각각 실행합니다. 실행이 실패하거나 파일별로 10초를 넘기면 기존 버전을 유지합니다. 오프라인에서는 이미 준비한 버전을 사용할 수 있습니다. 무결성 확인만으로 좌석 호환성을 보장할 수 없습니다.
- 전용 저장소는 `~/.local/share/openrig-codex`입니다. 초기 버전은 `python3 versions.py stage`로 준비하고 `python3 versions.py activate VERSION`으로 선택합니다. 데몬을 시작하는 환경의 PATH 맨 앞에 `$HOME/.local/share/openrig-codex/bin`을 넣으세요. 기존 PATH와 인증 설정을 유지하세요. 일반 셸의 PATH는 바꿀 필요가 없습니다. 데몬에 이 경로가 아직 적용되지 않았으면 버전 선택만 저장합니다.
- 전용 경로를 쓰는 데몬에서는 Kernel과 일반 좌석 중 유휴 상태를 확인한 Codex 좌석만 대화를 유지해 순서대로 재시작합니다. 중지된 좌석은 다음 실행에 반영됩니다. 작업 중이거나 확인이 필요한 좌석은 보류됩니다. 이전 버전이 있으면 복원할 수 있습니다. 실제 버전을 확인할 수 없으면 미확인으로 표시합니다.
- **OpenRig CLI 업데이트 확인**은 npm 레지스트리를 조회합니다. 더 높은 버전 설치는 별도 확인이 필요합니다. 현재 npm 전역 설치인지 검사하고 데몬 실행 정보가 남아 있으면 설치를 보류합니다. Herdr 플러그인 업데이트는 아래 GitHub 명령으로 따로 진행합니다.
- macOS는 선택적으로 사용자 소유의 실행 파일 `~/.config/openrig-dashboard/recover`를 호출합니다. 인자 없이 실행하면 데몬 준비, `after`는 복구 후 처리, `show`는 에이전트 표시입니다. 직접 검토한 파일만 사용하세요. 플러그인은 개인 설정이나 서비스 파일을 저장소에서 배포하지 않습니다.

## 추천 설치 방법 · AI에게 맡기기

**가장 쉬운 방법은 아래 요청을 복사해 설치할 컴퓨터의 코딩 AI에 붙여넣는 것입니다.** 터미널과 파일에 접근할 수 있고 링크를 읽을 수 있는 AI를 사용하세요. 설치부터 단축키 등록까지 한 번에 요청할 수 있습니다.

```text
https://raw.githubusercontent.com/dryadsoft/openrig-dashboard/main/README.md

위 README를 읽고 “AI 설치 지침”에 따라 이 컴퓨터의 Herdr에 OpenRig Dashboard를 GitHub 방식으로 설치해 줘.
단축키는 기본 prefix인 Ctrl+B를 누른 뒤 소문자 d를 누르는 방식으로 설정해 줘. 기존 prefix를 바꾸거나 다른 단축키를 덮어쓰지 마.
기존 설정을 백업하고 설치, 설정 검사, 다시 불러오기, 팝업 실행까지 직접 진행해 줘.
기존 세션을 종료하거나 실제 작업을 배정하지 말고, 확인한 결과와 내가 직접 확인할 항목을 구분해서 알려 줘.
```

직접 설치하려면 [아래 6단계 안내](#manual)를 따라 하세요.

## 준비 사항

- **Herdr TUI 0.9.5+**와 **OpenRig CLI**가 같은 컴퓨터에서 실행 중이어야 합니다. OpenRig 0.7.30을 기준으로 작성했습니다.
- **Git, tmux, Python 3.9+** 및 Python의 `curses` 모듈이 필요합니다. 공개 저장소이므로 GitHub 로그인은 필요 없습니다.

<a id="ai-install"></a>

<details>
<summary><strong>AI 설치 지침</strong></summary>

설치 요청을 받은 AI는 아래 순서로 진행하세요. 명령은 설치 대상 컴퓨터의 일반 사용자 터미널에서 실행합니다.

### 1. 환경 확인

```sh
herdr --version
herdr status server
rig --version
rig host ls
git --version
tmux -V
python3 -c 'import curses, sys; print(sys.version); assert sys.version_info >= (3, 9)'
herdr plugin list
herdr --help 2>&1 | grep '^Config:'
```

- 원격 호스트가 선택돼 있으면 자동으로 변경하지 마세요. 로컬 선택을 확인한 뒤 `rig ps --nodes -A`로 좌석을 확인하세요. 필요한 프로그램이 없으면 누락된 항목을 알려 주세요.

### 2. 설치 방식 확인

[플러그인 명세](https://github.com/dryadsoft/openrig-dashboard/blob/main/herdr-plugin.toml) · [실행 스크립트](https://github.com/dryadsoft/openrig-dashboard/blob/main/start.sh) · [Dashboard](https://github.com/dryadsoft/openrig-dashboard/blob/main/dashboard.py) · [OpenRig adapter](https://github.com/dryadsoft/openrig-dashboard/blob/main/localrig.py)

소스와 설치 미리보기를 확인하고 현재 상태에 맞는 작업을 선택하세요.

| 현재 상태 | 실행할 작업 |
|---|---|
| 처음 설치 | `herdr plugin install dryadsoft/openrig-dashboard` |
| 같은 GitHub 저장소에서 설치됨 | 업데이트가 필요할 때만 `herdr plugin update local.openrig` |
| 비활성화됨 | 출처 확인 후 `herdr plugin enable local.openrig` |
| 로컬 연결 또는 다른 출처 | 기존 경로와 변경 사항을 보존하고 전환 전에 사용자에게 확인하세요. |

로컬 연결을 GitHub 설치로 전환하기로 했다면 기존 경로를 기록하고 `herdr plugin unlink local.openrig`을 실행한 뒤 새로 설치하세요. 실패하면 `herdr plugin link "<기존 경로>" --enabled`로 복원하세요.

### 3. 단축키 등록

`herdr --help`의 `Config:` 경로를 사용하세요. 파일이 있으면 먼저 백업하세요. `HERDR_CONFIG_PATH` 지정과 기존 prefix를 존중합니다.

- 이미 `local.openrig.open`에 연결된 단축키가 있으면 중복 등록하지 마세요. `prefix+d`가 다른 기능에 배정돼 있으면 유지하고 대체 키를 제안하세요. 사용 가능한 경우 아래 설정을 한 번만 추가하세요.

```toml
[[keys.command]]
key = "prefix+d"
type = "plugin_action"
command = "local.openrig.open"
```

### 4. 검증 및 보고

```sh
herdr config check && herdr server reload-config
herdr plugin list
herdr plugin action list --plugin local.openrig
herdr plugin action invoke local.openrig.open
```

- 설정 검사나 적용에 실패하면 변경 전 파일을 복원하고 다시 검사하세요. 기존 세션을 종료하지 마세요.
- 팝업에 표시된 팀을 `rig ps --nodes -A`와 비교하세요. Kernel은 제외됩니다. 좌석 호출·종료나 실제 작업 배정은 테스트에 사용하지 마세요.
- 설치 버전, 설정 및 백업 경로, 실제 단축키, 검증 결과를 보고하세요. 명령으로 팝업을 열었더라도 키 입력을 직접 시험하지 못했다면 그렇게 알려 주세요.

</details>

## 사용법

| 키 | 동작 |
|---|---|
| `Ctrl+B`, `d` | 기본 단축키로 팝업 열기 |
| ↑ ↓ 또는 `k` `j` | 좌석이나 작업 선택 |
| `Enter` | 좌석 목록에서 실제 터미널에 접속하거나 큐에서 작업 상세 보기 |
| `Esc` 또는 `Ctrl+C` | 좌석 터미널 접속 중에는 좌석에 키를 보내지 않고 팝업 닫기 |
| `Ctrl+]` | 접속을 분리하고 팝업으로 복귀 |
| `W` | 복원 계획을 확인하고 좌석 호출 |
| `A` | 로컬 팀의 유휴 Codex·AGY 팀원 일괄 휴면 · 목록 검토 후 Y |
| `S` | 연결이나 작업이 없는 유휴 팀원 휴면 |
| `M` | 복구 및 런타임 업데이트 관리 |
| `B` | Kernel을 포함한 보류 항목 확인 |
| `P` | 등록 프로젝트 검색, 선택 및 폴더 탐색 |
| `Q` | Master 대화에서 요청 등록. 일반 Lead는 Enter로 검토 후 Y로 등록 |
| ← → | 긴 확인 내용 페이지 이동 |
| `Tab` | 좌석과 활성 작업 큐 전환 |
| `R` | 바로 갱신 |
| `Esc` 또는 `X` | 메인 화면, 좌석·큐 조회 중 또는 작업 등록 중에 팝업 닫기 |

연결된 작업이 없는 Codex 좌석의 짧은 활동 신호는 처음에 확인 중으로 표시합니다. 종료 검사는 원본 상태를 사용합니다. 일괄 종료는 Lead와 Kernel을 제외하고 각 좌석의 작업, 입력, 대화 및 복원 가능 여부를 실행 직전에 다시 확인합니다. 일반 접속은 보호하며 15분 이상 입력 없는 단일 Herdr OpenRig 타일은 연결 종료를 표시한 뒤 포함합니다. 이 Mac과 같이 on-demand 관리자가 설치된 환경에서 A는 등록된 좌석의 복원 스냅샷을 저장하고, 종료 확인 후 새 Lead 작업에 자동으로 응답하도록 휴면 처리합니다. Lead는 on-demand 태그와 --no-nudge를 사용합니다. 관리자가 없으면 확인창에 수동 호출을 안내합니다. 이 경우 W로 복원하세요.

Linux에서는 사용자가 설치한 실행 파일 ~/.config/openrig-dashboard/idle-bridge가 있으면 기존 rig-idle 잠금 안에서 prepare와 register를 호출합니다. 서버에서 세션과 종료 이벤트를 검증한 뒤 자동 호출을 등록합니다. 연동 로직은 플러그인에 포함되며 기존 서비스와 연결하는 절차는 아래에 있습니다.

좌석 목록에서 `Q`를 누르면 Lead에게 보낼 작업을 작성합니다. `Enter`로 좌석 터미널에 직접 접속하면 일반 입력은 해당 좌석으로 전달됩니다. 이때 `X`도 문자로 입력됩니다. 작업을 중단하지 않고 팝업을 닫으려면 `Esc`를 단독으로 누르거나 `Ctrl+C`를 누르세요. 좌석 목록으로만 돌아가려면 `Ctrl+]`를 사용하세요.

모바일에서 한글 조합이 끊길 때는 작업 입력창에서 `Tab`을 누르세요. 입력이 0.35초 멈추면 본문과 최근 수신키 12개를 표시합니다. `<`는 삭제, `_`는 공백을 나타냅니다. 본문에서 공백은 `·`로 표시하고 윗줄에는 끝 8글자의 유니코드 값을 표시합니다. 검토 화면에는 원문이 나옵니다. 지운 글자도 잠시 보입니다. `Ctrl+U`는 본문과 수신키를 지우고, `Tab`은 본문을 유지하며 일반 입력으로 돌아갑니다. 수신키 표시는 파일에 저장하거나 Lead에게 보내지 않습니다.

일반 Lead로 보낼 때는 입력한 작업을 `Enter`로 검토한 뒤 `Y`를 눌러 등록하세요. 검토 화면에서 `Enter`를 반복해도 좌석 터미널이 열리지 않습니다. 검토 또는 오류 화면에서 `N`은 목록으로 돌아가고 `Esc`나 `X`는 팝업을 닫습니다. 등록 결과를 확인할 수 없으면 `Tab`으로 작업 큐를 확인하세요.

### 작업 등록이 오래 걸릴 때

`Y`로 확정하면 작업 ID가 표시됩니다. 응답을 기다리는 중에도 `Esc` 또는 `X`로 닫을 수 있습니다. 창을 닫아도 이미 접수된 작업은 남습니다. 다시 보내기 전에 같은 컴퓨터에서 아래 명령으로 완료된 작업까지 확인하세요.

```sh
rig queue list -a -A --tag dashboard --limit 10
```

터미널이 키 입력을 받지 못하면 같은 컴퓨터와 계정으로 새 터미널이나 SSH 탭을 여세요. 기본 Herdr 세션에 열린 팝업이 대시보드인지 확인한 후 아래 명령으로 해당 팝업을 닫을 수 있습니다.

```sh
echo '{"id":"close","method":"popup.close","params":{}}' | nc -w 2 -U "$HOME/.config/herdr/herdr.sock"
```

## 프로젝트 선택

`P`를 누르면 등록된 프로젝트가 터미널 너비에 따라 1열, 80칸부터 2열, 120칸부터 3열로 표시됩니다. 커서가 있는 항목의 경로만 하단에 보입니다. `?`로 관리 메뉴를 열 수 있습니다.

| 키 | 동작 |
|---|---|
| 입력, Ctrl+U | 이름·초성·경로 검색, 검색 초기화 |
| 방향키, Tab / Shift+Tab | 항목 이동, 다음 / 이전 그룹 이동 |
| Enter, Ctrl+D, Esc | 선택, 선택 해제, 돌아가기 |
| + | 폴더 탐색. Enter 또는 →로 열고 ←로 상위 이동. 첫 줄에서 Enter를 누르거나 Ctrl+L로 절대 경로 또는 `~/` 경로를 입력하면 바로 등록하고 선택합니다. |
| Ctrl+F | 탐색 범위를 정한 뒤 첫 줄의 Enter 또는 Ctrl+F로 검색합니다. Git, Node.js, Python, Rust, Go 프로젝트를 찾습니다. |
| Space, Ctrl+T | 목록에서 여러 항목 체크. 검색 중에는 Ctrl+T를 씁니다. |
| Ctrl+G, Ctrl+N | 체크한 항목 또는 현재 항목에 그룹 지정, 현재 그룹 이름 변경 |
| Ctrl+R, Ctrl+S, Ctrl+E | 그룹 안 순서 변경, 그룹 색상 설정, 현재 프로젝트 이름 변경 |
| Ctrl+X | 체크한 항목 또는 현재 항목의 등록 해제. Y로 확인하며 실제 폴더는 그대로 둡니다. |

폴더 탐색과 검색 결과에서 Space로 여러 폴더를 체크하고 Tab으로 확인합니다. Ctrl+A/D는 필터에 맞는 항목을 일괄 체크하거나 해제합니다. F2 또는 Ctrl+S로 저장하고 Esc로 저장 전 변경을 취소합니다. 등록 해제는 확인이 필요합니다. 자동 검색은 직접 시작할 때만 최대 3,000개 폴더와 50,000개 항목, 깊이 15까지 확인합니다.

**저장 범위** · `pj` 또는 `$XDG_CONFIG_HOME/my-tui/config.json`(기본 `~/.config/my-tui/config.json`)이 있으면 목록·그룹·순서·색상을 공유합니다. 편집과 등록 해제는 이 기기의 `pj`에도 반영됩니다. 기존 Dashboard 전용 항목은 첫 목록 편집 시 백업 후 병합합니다. 프로젝트를 선택하는 것만으로는 `pj` 설정이나 방문 기록이 바뀌지 않습니다. `pj`가 없어도 Node.js 없이 `~/.config/openrig-dashboard/projects.json`으로 동작합니다.

선택은 이 기기의 모든 팀에 공통입니다. 일반 Lead의 좌석 화면에서 `Q`로 작업을 입력하고 Enter로 Lead, 절대 경로와 요청을 검토한 뒤 Y로 확정합니다. 경로는 작업 본문에 포함되며 Lead의 실행 폴더는 유지됩니다. 선택을 해제하면 요청만 보냅니다.

## 운영 참고

- 5초마다 갱신합니다. Linux에서는 PSS와 직전 측정 이후의 CPU 사용량, macOS에서는 `ps`의 RSS와 %CPU 합계를 표시합니다. tmux 서버에 접근할 수 없으면 사용량이 비거나 휴면 전환이 차단될 수 있습니다.

- Lead가 여러 명이면 원하는 Lead 행에서 `Q`를 누르세요. Lead가 감지되지 않으면 배정과 종료가 잠깁니다. 예외는 `~/.config/openrig-dashboard/leads.json`에 팀 이름과 논리 ID로 지정합니다.

```json
{"example": ["ops.coordinator"]}
```

- 작업은 로컬 사용자명에 `@external`을 붙여 등록합니다. 재시도 전 작업 ID와 큐를 확인하고 비밀값은 입력하지 마세요.

- 기존 `rig-idle`과 잠금 및 휴면 표시를 공유합니다. 설치 과정에서 새 좌석이나 부팅·유휴 자동화 서비스를 만들지 않습니다. 자동화가 없다면 `W`로 직접 복원하세요.

## 업데이트 및 제거

### GitHub 설치본 한 번에 업데이트

대상 컴퓨터에서 Dashboard 팝업을 닫고 아래 명령을 실행하세요. `--yes`는 이 플러그인의 업데이트 확인을 자동으로 승인합니다.

```sh
herdr plugin update --yes local.openrig && herdr plugin list --plugin local.openrig
```

다른 컴퓨터에서 SSH로 업데이트하려면 아래 `HOST`를 SSH 별칭으로 바꾸세요. 두 명령 중 하나만 실행하면 됩니다.

```sh
ssh HOST 'herdr plugin update --yes local.openrig && herdr plugin list --plugin local.openrig'
```

출력의 `github:dryadsoft/openrig-dashboard@` 뒤 커밋이 아래 명령의 첫 번째 값과 일치하는지 확인하고 팝업을 다시 여세요. 별도 작업 폴더에서 `git pull`을 해도 Herdr가 관리하는 GitHub 설치본은 갱신되지 않습니다.

```sh
git ls-remote https://github.com/dryadsoft/openrig-dashboard.git refs/heads/main
```

### 기존 자동화 연결

GitHub 설치본에서 기존 자동화를 한 번 연결하면 이후에는 Herdr 플러그인 업데이트로 복구·휴면·호출 코드를 함께 관리합니다. 새 장비의 서비스나 계정을 생성하지 않습니다. 아래 명령은 jq와 Git을 사용합니다. 첫 실행에서 대상 경로를 확인하고 기존 자동화를 전환하려는 경우에만 마지막 줄을 실행하세요.

- macOS는 기존 launchd가 호출하는 on-demand/manager.py와 복구 진입점 recover를 연결합니다. Mac 전용 인증 데몬 시작 파일, 상태 기록, 스냅샷과 30초 주기는 유지합니다.
- Linux는 기존 systemd와 rig-flow가 사용하는 ops/idle.py 및 idle-bridge를 연결합니다. 기존 1분 타이머, 팀 정책, 보호 대상, 인증, 작업 기록은 장비에 남습니다. 기존 ops 모듈과 서비스가 필요합니다.

```sh
root=$(jq -er '.[] | select(.plugin_id=="local.openrig" and .enabled==true) | .plugin_root' "$HOME/.config/herdr/plugins.json")
python3 "$root/service_setup.py"
python3 "$root/service_setup.py" --apply
```

서비스는 실행할 때 활성화된 GitHub 설치 경로와 커밋, Python 파일을 검증합니다. 검증이 실패하면 좌석을 변경하지 않습니다. 플러그인을 비활성화하거나 제거하기 전에 위 명령에서 출력한 백업 경로를 사용해 `python3 "$root/service_setup.py" --rollback BACKUP`으로 원래 진입점을 복원하세요. 확인은 Mac에서 `python3 ~/.local/share/openrig/on-demand/manager.py inspect`, Linux에서 `rig-idle inspect`로 합니다.

### 로컬 설치 및 제거

- 로컬 소스로 설치하려면 압축을 푼 폴더에서 `sh install.sh`를 실행하세요. 설치 경로는 `~/.local/share/openrig-dashboard`, 백업 경로는 `~/.config/openrig-dashboard/backup-*`입니다.
- 제거하려면 설정에서 이 플러그인의 단축키 블록만 삭제하고 `herdr config check && herdr server reload-config`를 실행하세요. GitHub 설치본은 `herdr plugin uninstall local.openrig`, 로컬 연결은 `herdr plugin unlink local.openrig`을 사용하세요.

<a id="manual"></a>

## 직접 따라 하기

처음 설치하는 분을 위한 안내입니다. **Mac에서는 터미널 앱**, **Linux에서는 터미널**을 열고 아래 명령을 한 단계씩 실행하세요. 각 단계는 같은 터미널에서 진행합니다.

### 1. 준비 확인

```sh
herdr status server
rig host ls
herdr plugin list
```

Herdr에 `running`이 표시되고 로컬 OpenRig가 선택돼 있어야 합니다. 이미 `local.openrig`이 활성화돼 있으면 3단계로 넘어가세요. `command not found`가 뜨면 맨 위의 AI 요청문을 사용해 누락된 프로그램부터 확인하세요.

### 2. 플러그인 설치

```sh
herdr plugin install dryadsoft/openrig-dashboard
```

미리보기에 `dryadsoft/openrig-dashboard`와 `local.openrig`이 맞는지 보고 설치를 승인하세요.

### 3. 먼저 열어 보기

```sh
herdr plugin action invoke local.openrig.open
```

Herdr에 팝업이 뜨면 성공입니다. `Esc`를 눌러 닫으세요. 아래 4~6단계에서 단축키를 추가합니다.

### 4. 설정 파일 백업

```sh
cfg="$(herdr --help 2>&1 | sed -n 's/^Config: *//p' | head -n 1)"
printf '%s\n' "$cfg"
```

`config.toml`로 끝나는 경로가 보여야 합니다. 경로가 비어 있으면 여기서 멈추고 AI 요청문을 사용하세요. 경로가 맞으면 아래 명령으로 백업하고 편집기를 여세요.

```sh
if [ -n "$cfg" ]; then
  backup="$cfg.backup-$(date +%Y%m%d-%H%M%S)"
  if [ -f "$cfg" ]; then cp -p "$cfg" "$backup"; else touch "$backup"; fi && nano "$cfg"
fi
```

### 5. 단축키 추가

편집기에서 `Ctrl+W`(일부 버전은 `Ctrl+F`)로 `local.openrig.open`과 `prefix+d`를 각각 검색하세요. 이미 등록돼 있거나 다른 기능이 쓰는 키라면 추가하지 말고 `Ctrl+X`로 닫으세요. 둘 다 없으면 **파일 맨 아래**에 다음 네 줄을 붙여넣으세요.

```toml
[[keys.command]]
key = "prefix+d"
type = "plugin_action"
command = "local.openrig.open"
```

**저장하고 닫기** `Ctrl+O` → `Enter` → `Ctrl+X`

### 6. 적용하고 열기

```sh
herdr config check && herdr server reload-config
```

설정 검사를 통과하면 Herdr로 돌아가 **Ctrl+B를 누른 뒤 두 키에서 손을 떼고 소문자 d**를 누르세요. Mac에서도 Command 대신 Control을 씁니다. prefix를 바꿨다면 그 키를 먼저 누르세요.

**오류가 났을 때**

같은 터미널에서 아래 명령으로 4단계 백업을 복원하세요. 이후 3단계 명령으로 단축키 없이도 열 수 있습니다.

```sh
cp -p "$backup" "$cfg" && herdr config check && herdr server reload-config
```

Codex 0.178.0에서 기존 대화를 재개할 때 명시적으로 전체 접근을 사용 중인 OpenRig 좌석만 중복된 절대 경로 `--add-dir` 옵션을 생략합니다. 변환이 지원되지 않는 좌석에서 이 옵션이 감지되면 업데이트를 보류합니다. 실행 파일 자체를 시작할 수 없을 때만 위 호환 처리를 거친 호출에 한해 이전 전용 버전 0.177.4가 있으면 원래 인자로 한 번 실행합니다. 이미 시작된 프로세스나 셸에는 재시도 입력을 보내지 않습니다.

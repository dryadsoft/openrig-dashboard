# OpenRig Dashboard 2.0.0

Linux와 macOS용 로컬 Herdr 터미널 플러그인. 각 컴퓨터의 OpenRig에서 Kernel을 제외한 좌석을 조회한다. SSH와 홈서버 연결이 필요 없다.

## 설치

Herdr TUI 0.9.5 이상과 OpenRig CLI(0.7.30 기준), Python 3.9 이상(curses 포함), tmux가 필요하다. 먼저 로컬 Herdr와 OpenRig를 실행한다. 터미널에서 herdr, rig, tmux, python3 명령을 사용할 수 있어야 한다.

### GitHub에서 설치

공개 저장소이므로 GitHub 로그인 없이 설치할 수 있다. 각 기기의 로컬 Herdr에서 실행한다.

    herdr plugin install dryadsoft/openrig-dashboard
    herdr plugin action invoke local.openrig.open

GitHub에서 설치한 버전은 다음 명령으로 업데이트한다.

    herdr plugin update local.openrig

기존 로컬 설치를 전환할 때는 먼저 herdr plugin list에서 설치 경로를 기록하고 herdr plugin unlink local.openrig을 실행한다. 설치에 실패하면 herdr plugin link <기존경로> --enabled 로 되돌릴 수 있다.

단축키를 원하면 Herdr config.toml에 다음 블록을 한 번만 추가하고 herdr config check와 herdr server reload-config를 실행한다. prefix+d를 다른 기능이 사용하고 있으면 다른 키로 지정한다.

```toml
[[keys.command]]
key = "prefix+d"
type = "plugin_action"
command = "local.openrig.open"
```

### 로컬 설치

GitHub 플러그인 설치 대신 다운로드한 소스로 설치할 때는 압축을 푼 폴더에서 실행한다. 이 방법은 단축키를 함께 설정하고 로컬 파일을 연결한다.

    sh install.sh

설치기는 ~/.local/share/openrig-dashboard 에 파일을 복사하고 로컬 Herdr에 등록한다. 기존 설정과 플러그인 백업은 ~/.config/openrig-dashboard/backup-* 에 저장한다. 실행 파일 검색 경로는 같은 설정 폴더의 paths에 기록한다. Node나 Python의 설치 위치가 바뀌면 설치기를 다시 실행한다. 기존 prefix+d 지정이 있으면 덮어쓰지 않는다.

Herdr에서 Ctrl+B를 누르고 놓은 뒤 소문자 d를 누른다. prefix를 변경했다면 해당 키를 쓴다. 명령으로도 열 수 있다.

    herdr plugin action invoke local.openrig.open

## 사용

| 키 | 동작 |
|---|---|
| ↑ ↓ 또는 k j | 좌석 또는 작업 선택 |
| Enter | 실행 중인 좌석에 접속하거나 큐 항목 확인 |
| Ctrl+] | 접속을 분리하고 팝업으로 복귀 |
| W | 확인 후 복원 계획이 있는 좌석 호출 |
| S | 확인 후 다른 연결이나 작업이 없는 유휴 팀원 휴면 |
| Q | 팀 Lead에게 한 줄 작업 배정. Enter로 검토하고 Y로 등록. Esc로 취소 |
| ← → | 긴 확인 내용 페이지 이동 |
| Tab | 활성 작업 큐와 좌석 목록 전환 |
| R | 즉시 갱신 |
| X 또는 Esc | 팝업 닫기 |

5초마다 갱신한다. Linux에서는 좌석의 tmux 프로세스와 자식들의 PSS와 직전 측정 이후 CPU를 표시한다. macOS에서는 ps의 RSS와 %CPU를 합한다. 공유 메모리와 CPU 표본 기간이 다르므로 기기 간 숫자를 직접 비교하지 않는다. 같은 tmux 서버에 접근할 수 없으면 사용량이 비거나 종료가 차단될 수 있다.

## 로컬 운영

rig host ls에서 원격 대상이 선택되어 있으면 조회를 중단한다. 로컬로 돌아가려면 현재 선택을 확인하고 rig host select local을 사용한다. 플러그인 자체는 호스트 선택을 바꾸지 않는다.

논리 ID에 lead가 독립 단어로 포함된 좌석을 Lead로 인식한다. Lead가 여러 명이면 원하는 Lead 행에서 Q를 누른다. 판별되지 않은 팀은 배정과 종료를 잠근다. 예외는 ~/.config/openrig-dashboard/leads.json에 아래 형식으로 적는다. 키는 rig 이름, 값은 정확한 논리 ID 배열이다.

    {"example": ["ops.coordinator"]}

작업은 로컬 사용자명@external 발신자로 OpenRig 큐에 등록한다. 등록은 완료나 수신을 보장하지 않는다. 오류 시 재등록 전 큐와 작업 ID를 확인한다. 비밀값을 입력하지 않는다.

Ubuntu에서 이미 운영 중인 rig-idle과 잠금 및 휴면 표시를 공유한다. 이 설치기는 부팅 서비스, 10분 유휴 자동화, 새 좌석을 생성하지 않는다. 자동화 없는 기기에서는 W로 직접 복원한다.

## 제거

Herdr config.toml의 local.openrig.open 단축키 블록만 제거하고 다음 명령을 실행한다.

    herdr config check
    herdr server reload-config

GitHub로 설치했다면 `herdr plugin uninstall local.openrig`, 로컬 연결이라면 `herdr plugin unlink local.openrig`을 실행한다.

로컬 설치 파일과 백업은 남는다. 독립적인 OpenRig 서비스에는 영향이 없다.

# OpenRig Dashboard 3.0.0 전환

3.0.0부터 기존 좌석을 관리합니다. Master Lead, 요청별 팀 생성, 작업 배정과 자동 재시도, Master 전용 `$pj` 훅과 호환성 감시 기능을 제거했습니다. `T`와 `Q`는 동작하지 않습니다. `Tab`과 `B`에서는 큐와 보류 사유를 조회합니다. 일반 Lead는 좌석 목록에서 `Enter`로 접속합니다. `P`의 프로젝트 목록과 독립 실행형 `pj` 설정은 유지됩니다.

## 이전 무인 서비스를 설치한 장비

각 장비에서 따로 진행합니다. 새 설치에는 이 절차가 필요 없습니다. **플러그인 업데이트만으로는 운영체제에 등록한 서비스를 해제할 수 없습니다.**

1. 기존 버전에서 작업 상태를 확인합니다. `rig host ls`로 로컬 선택을 확인하고 `rig ps --nodes -A`, `rig queue list -A`에서 진행 중인 작업, 미인수 요청, 승인 대기와 연결된 터미널을 확인합니다. 작업을 마치거나 인계한 뒤 전환합니다. 이전 요청은 3.0.0에서 재개되지 않습니다.
2. 이전 설치의 커밋, 활성 서비스와 시작 설정을 기록합니다. 아래에서 실제 설치돼 있고 Dashboard 전용으로 확인한 항목만 중지합니다. 일반 좌석과 OpenRig 데몬은 종료하지 않습니다.
3. 서비스가 중지된 뒤 사용자 전용 백업에 Herdr 설정, 이전 서비스 정의와 `~/.local/state/openrig-dashboard/teams/` 전체를 보존합니다. 작업 DB, 소유 기록, 워크트리, 미커밋 변경, 세션 및 스냅샷을 지우지 마세요. 기존 등록을 정리할 경우 반드시 `rigs/<이름>/owner.json`의 `rigId`와 실제 ID를 대조합니다. 이름만으로 좌석을 중지하거나 제거하지 마세요.
4. [설치 방식에 맞게 업데이트](README.md#업데이트-및-제거)합니다. 기존 자동화 진입점을 연결했던 GitHub 설치는 활성 설치본에서 `service_setup.py`로 대상 경로를 확인한 뒤 `--apply`로 갱신합니다. 기존 서비스 연결만 교체하며 별도 스케줄러를 등록하지 않습니다.
5. 팝업을 다시 열고 일반 Lead와 팀원, 수동 중지 표시, `P`, `Tab`, `B`, `M`을 확인합니다. 이전 소유 기록과 동일한 ID의 좌석은 자동 복구·업데이트 및 일반 좌석 목록에서 제외됩니다. 전체 보류 조회에는 이전 기록이 보일 수 있습니다. 큐를 변경할 필요는 없습니다.

### macOS

`~/Library/LaunchAgents/`에서 다음 파일의 실행 경로를 확인합니다. 설치된 항목에 한해 `launchctl bootout` 후 plist를 LaunchAgents 밖의 백업으로 옮깁니다. 등록 해제가 실패하면 서비스 상태를 확인합니다.

```sh
launchctl bootout "gui/$(id -u)/local.openrig.dashboard.teams"
launchctl bootout "gui/$(id -u)/local.openrig.dashboard.login"
launchctl bootout "gui/$(id -u)/local.openrig.dashboard.compatibility"
```

`local.openrig.on-demand`는 유지합니다. 이전 로그인 서비스는 무인 팀 전용입니다. 재부팅 후 기존 좌석 복구는 `M → 고급 설정 → 복구만 실행`에서 확인합니다.

### Linux

아래 두 사용자 서비스의 정의와 추가 설정을 `systemctl --user cat`으로 확인합니다. 이전 로그인 복구가 팀 서비스의 `ExecStartPre`로 등록된 경우도 함께 중지됩니다.

```sh
systemctl --user disable --now openrig-dashboard-teams.service openrig-dashboard-compatibility.service
systemctl --user is-active openrig-dashboard-teams.service openrig-dashboard-compatibility.service
```

두 항목이 비활성이면 두 번째 명령은 0 이외의 상태로 종료됩니다. 별도의 로그인 서비스가 있으면 실행 경로를 확인한 후 같은 방식으로 해제합니다. `openrig-daemon.service`, `rig-leads.service`, `rig-idle.timer`는 유지합니다.

### 기존 입력 훅과 복원

이전 Master 전용 폴더의 `.codex/hooks.json`과 `.agents/skills/pj/`는 이력과 함께 보존합니다. 공용 설정에 따로 연결했다면 `openrig-pj.py`를 가리키는 이전 설치의 항목만 백업 후 해제합니다. 사용자 정의 훅과 독립 실행형 `pj`는 유지합니다.

복원이 필요하면 먼저 이전 버전과 자동화 진입점 백업을 복원하고, 큐와 작업 DB의 상태를 대조한 뒤 원래 활성 상태였던 서비스만 다시 켭니다. 이전 서비스와 새 작업을 동시에 실행하면 중복 처리될 수 있습니다.

## English

Version 3 manages existing seats. It removes the Master Lead, dynamic teams, task assignment, retries and the Master-only `$pj` hook. Use Enter for a regular Lead, P for the project catalog, Tab for the queue, B for blocked items and M for recovery and updates. Queue views are read-only.

Before upgrading each host, finish or hand off pending work. Check the selected host, queue, active terminals and rig IDs. Record the installed revision and enabled services. Use the matching commands above only for confirmed legacy services. Move unloaded macOS plists out of LaunchAgents. Keep ordinary on-demand, daemon, Lead and idle services. Back up the stopped services, configuration, working trees and the entire `~/.local/state/openrig-dashboard/teams/` directory privately. Leave ownership records in place. Matching rig IDs are excluded from ordinary management. Do not remove seats by name or discard old sessions.

Upgrade using the [installation guide](README.en.md). Refresh previously connected service entries with `service_setup.py` and verify regular seats, manual stops and queue views. For rollback, restore the previous revision and entry points, reconcile the queue with saved work, then re-enable only previously active services.

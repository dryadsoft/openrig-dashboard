# OpenRig Dashboard

Herdr에서 Ctrl+B를 누르고 놓은 뒤 소문자 d를 누른다. 명령으로도 열 수 있다.

    herdr plugin action invoke local.openrig.open

| 키 | 동작 |
|---|---|
| ↑ ↓ 또는 k j | 좌석 또는 작업 선택 |
| Enter | 실행 중인 좌석에 접속하거나 큐 항목 확인 |
| Ctrl+] | 좌석은 계속 실행하고 팝업으로 복귀 |
| W | 확인 후 선택 좌석 호출 |
| S | 확인 후 작업과 외부 연결이 없는 유휴 팀원을 휴면으로 전환 |
| Q | 선택한 팀의 Lead에게 한 줄 작업 배정. Enter로 검토하고 Y로 등록. Esc로 취소 |
| ← → | 긴 확인 내용 페이지 이동 |
| Tab | 세 팀의 활성 작업 큐와 좌석 목록 전환 |
| R | 즉시 갱신 |
| X 또는 Esc | 팝업 닫기 |

대시보드가 열린 동안 5초마다 갱신한다. CPU는 직전 측정과의 차이로 계산하며 한 코어가 100%다. 메모리는 tmux 좌석 하위 프로세스의 PSS 합계다. 첫 CPU 측정과 누락된 값은 점으로 표시한다. Kernel, 종료된 작업, 초기 roster-ready 알림은 표시하지 않는다.

작업은 사용자명@external 발신자로 OpenRig 큐에 등록한다. 등록 성공은 수신이나 완료를 보장하지 않는다. 오류 시 재등록 전 큐와 작업 ID를 확인한다. 비밀번호와 토큰은 입력하지 않는다. 휴면과 자동 복원은 ~/.local/bin/rig-idle 및 rig-idle.timer와 상태를 공유한다. 자동 휴면의 기본 대기 시간은 10분이며 S는 즉시 휴면을 요청한다.

플러그인은 이 서버의 로컬 설치 경로를 사용한다. 제거 시 ~/.config/herdr/config.toml에서 local.openrig.open 단축키 블록만 제거한 뒤 herdr config check, herdr server reload-config, herdr plugin unlink local.openrig 순으로 실행한다. 자동 운영 서비스는 별도로 유지된다.

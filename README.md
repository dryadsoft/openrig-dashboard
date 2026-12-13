# OpenRig Dashboard

**Linux 및 Mac 지원** · **Linux & macOS** · Herdr TUI · v2.0.0

Herdr에서 로컬 OpenRig 팀의 상태와 작업 큐를 확인하고, Lead에게 작업을 맡기거나 팀원을 호출할 수 있는 팝업입니다. 새 워크스페이스를 만들지 않습니다.

Open a popup in Herdr to inspect local OpenRig teams, check the queue, assign work to a Lead, and wake idle workers. Each installation manages the computer it runs on. No SSH connection or central server is required. The dashboard interface is in Korean.

## 추천 | Ask your AI to install it

**가장 쉬운 방법은 아래 요청을 복사해 설치할 컴퓨터의 코딩 AI에 붙여넣는 것입니다.** 터미널과 파일에 접근할 수 있고 링크를 읽을 수 있는 AI를 사용하세요. 설치부터 단축키 등록까지 한 번에 요청할 수 있습니다.

**Recommended** — Paste the English prompt into a coding assistant on the computer where you use Herdr. It needs access to the linked README, a local terminal, and your Herdr configuration.

### 한국어 요청문

```text
https://raw.githubusercontent.com/dryadsoft/openrig-dashboard/main/README.md

위 README를 읽고 “AI 설치 지침”에 따라 이 컴퓨터의 Herdr에 OpenRig Dashboard를 GitHub 방식으로 설치해 줘.
단축키는 기본 prefix인 Ctrl+B를 누른 뒤 소문자 d를 누르는 방식으로 설정해 줘. 기존 prefix를 바꾸거나 다른 단축키를 덮어쓰지 마.
기존 설정을 백업하고 설치, 설정 검사, 다시 불러오기, 팝업 실행까지 직접 진행해 줘.
기존 세션을 종료하거나 실제 작업을 배정하지 말고, 확인한 결과와 내가 직접 확인할 항목을 구분해서 알려 줘.
```

### English prompt

```text
https://raw.githubusercontent.com/dryadsoft/openrig-dashboard/main/README.md

Read this README and follow “AI installation instructions” to install OpenRig Dashboard from GitHub in Herdr on this computer.
Bind the popup to the current Herdr prefix followed by lowercase d (default Ctrl+B, then d). Preserve my prefix and existing shortcuts.
Back up the configuration, install the plugin, validate and reload the configuration, and open the popup to verify it.
Keep my sessions running and do not assign real work. Tell me what you verified and what I still need to check.
```

직접 설치하려면 [맨 아래 단계별 안내](#manual)를 따라 하세요. Prefer to do it yourself? [Jump to the manual walkthrough](#manual).

## 준비 사항 | Requirements

- **Herdr TUI 0.9.5+**와 **OpenRig CLI**가 같은 컴퓨터에서 실행 중이어야 합니다. OpenRig 0.7.30을 기준으로 작성했습니다.
- **Git, tmux, Python 3.9+** 및 Python의 `curses` 모듈이 필요합니다. 공개 저장소이므로 GitHub 로그인은 필요 없습니다.
- Run Herdr TUI and OpenRig locally on the same computer. The reference CLI version is OpenRig 0.7.30. Make sure Git, tmux, and Python 3.9+ with `curses` are available. No GitHub login is needed.

## AI 설치 지침 | AI installation instructions

설치 요청을 받은 AI는 아래 순서로 진행하세요. 명령은 설치 대상 컴퓨터의 일반 사용자 터미널에서 실행합니다.<br>
When the user asks you to install, follow these steps in a local terminal as the user who runs Herdr.

### 1. 환경 확인 | Inspect the local environment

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
- Check that the local host is selected before running `rig ps --nodes -A`. Do not change the selected host or operate a remote rig. Report missing prerequisites. Keep existing sessions and OpenRig policies intact.

### 2. 설치 방식 확인 | Choose the installation path

[플러그인 명세 / Manifest](https://github.com/dryadsoft/openrig-dashboard/blob/main/herdr-plugin.toml) · [실행 스크립트 / Launcher](https://github.com/dryadsoft/openrig-dashboard/blob/main/start.sh) · [Dashboard](https://github.com/dryadsoft/openrig-dashboard/blob/main/dashboard.py) · [OpenRig adapter](https://github.com/dryadsoft/openrig-dashboard/blob/main/localrig.py)

소스와 설치 미리보기를 확인한 뒤 아래에서 **한 가지**를 선택하세요. Review the source and install preview. Choose **one** path.

| 현재 상태 / Current state | 실행할 작업 / Action |
|---|---|
| 처음 설치 / New install | `herdr plugin install dryadsoft/openrig-dashboard` |
| 같은 GitHub 저장소에서 설치됨 / Same GitHub source | 최신이면 유지하고 업데이트가 필요할 때만 `herdr plugin update local.openrig` / Update only if needed. |
| 비활성화됨 / Disabled | 출처 확인 후 `herdr plugin enable local.openrig` / Verify the source first. |
| 로컬 연결 또는 다른 출처 / Local link or different source | 기존 경로와 변경 사항을 보존하고 전환 전에 사용자에게 확인하세요. / Preserve local changes and confirm before replacing the installation. |

로컬 연결을 GitHub 설치로 전환하기로 했다면 기존 경로를 기록하고 `herdr plugin unlink local.openrig`을 실행한 뒤 새로 설치하세요. 실패하면 `herdr plugin link "<기존 경로>" --enabled`로 복원하세요.<br>
For an approved migration, record the original path, unlink the local plugin, then install from GitHub. If installation fails, relink the saved path with `herdr plugin link "<original path>" --enabled`.

### 3. 단축키 등록 | Register the shortcut

`herdr --help`의 `Config:` 경로를 사용하세요. 파일이 있으면 먼저 백업하세요. `HERDR_CONFIG_PATH` 지정과 기존 prefix를 존중합니다.<br>
Use the actual `Config:` path reported by Herdr, including any `HERDR_CONFIG_PATH` override. Back up the existing file before editing. Preserve its contents and the current prefix.

- 이미 `local.openrig.open`에 연결된 단축키가 있으면 중복 등록하지 마세요. `prefix+d`가 다른 기능에 배정돼 있으면 유지하고 대체 키를 제안하세요.
- Keep an existing binding for this action. If another command uses `prefix+d`, leave it intact and suggest an unused alternative. Check both custom and default keys. If available, append this block **once**.

```toml
[[keys.command]]
key = "prefix+d"
type = "plugin_action"
command = "local.openrig.open"
```

### 4. 검증 및 보고 | Verify and report

```sh
herdr config check && herdr server reload-config
herdr plugin list
herdr plugin action list --plugin local.openrig
herdr plugin action invoke local.openrig.open
```

- 설정 검사나 적용에 실패하면 변경 전 파일을 복원하고 다시 검사하세요. 기존 세션을 종료하지 마세요.
- 팝업에 표시된 팀을 `rig ps --nodes -A`와 비교하세요. Kernel은 제외됩니다. 좌석 호출·종료나 실제 작업 배정은 테스트에 사용하지 마세요.
- 설치 버전, 설정 및 백업 경로, 실제 단축키, 검증 결과를 보고하세요. 명령으로 팝업을 열었더라도 키 입력을 직접 시험하지 못했다면 그렇게 알려 주세요.
- If validation or reload fails, restore the backup and recheck it. Keep existing sessions running. Compare the popup with the local seat list, excluding Kernel. Do not wake or stop workers or submit test jobs. Report the installed version, configuration and backup paths, active shortcut, and test results. Distinguish a successful action invocation from a physical keypress test.

## 사용법 | Controls

| 키 / Key | 한국어 | English |
|---|---|---|
| `Ctrl+B`, `d` | 기본 단축키로 팝업 열기 | Open with the default prefix, then lowercase d |
| ↑ ↓ 또는 `k` `j` | 좌석이나 작업 선택 | Select a seat or job |
| `Enter` | 실행 중인 좌석에 접속하거나 작업 상세 보기 | Attach to a running seat or view job details |
| `Ctrl+]` | 접속을 분리하고 팝업으로 복귀 | Detach and return to the popup |
| `W` | 복원 계획을 확인하고 좌석 호출 | Wake a seat with a valid restore plan |
| `S` | 연결이나 작업이 없는 유휴 팀원 휴면 | Stop an idle, unattached worker after confirmation |
| `Q` | Lead에게 한 줄 작업 입력, Enter로 검토, Y로 등록 | Draft a task for the Lead, review with Enter, submit with Y |
| ← → | 긴 확인 내용 페이지 이동 | Page through a long confirmation |
| `Tab` | 좌석과 활성 작업 큐 전환 | Toggle seats and active jobs |
| `R` | 바로 갱신 | Refresh now |
| `Esc` 또는 `X` | 메인 화면에서 팝업 닫기 | Close the popup from the main screen |

## 운영 참고 | Local behavior

- 5초마다 갱신합니다. Linux에서는 PSS와 직전 측정 이후의 CPU 사용량, macOS에서는 `ps`의 RSS와 %CPU 합계를 표시합니다. tmux 서버에 접근할 수 없으면 사용량이 비거나 휴면 전환이 차단될 수 있습니다.<br>
  Refreshes every five seconds. Linux shows PSS and CPU use since the last sample. macOS sums RSS and %CPU from `ps`. These metrics differ across platforms. Inaccessible tmux sessions can prevent measurement or stopping a worker.
- Lead가 여러 명이면 원하는 Lead 행에서 `Q`를 누르세요. Lead가 감지되지 않으면 배정과 종료가 잠깁니다. 예외는 `~/.config/openrig-dashboard/leads.json`에 팀 이름과 논리 ID로 지정합니다.<br>
  For multiple Leads, press `Q` on the intended Lead. Assignment and stopping are blocked if no Lead is recognized. Override detection by rig name and logical seat IDs in the file above.

```json
{"example": ["ops.coordinator"]}
```

- 작업은 로컬 사용자명에 `@external`을 붙여 등록합니다. 재시도 전 작업 ID와 큐를 확인하고 비밀값은 입력하지 마세요.<br>
  Jobs use the local username followed by `@external`. Check the job ID and queue before retrying. Never enter secrets.
- 기존 `rig-idle`과 잠금 및 휴면 표시를 공유합니다. 설치 과정에서 새 좌석이나 부팅·유휴 자동화 서비스를 만들지 않습니다. 자동화가 없다면 `W`로 직접 복원하세요.<br>
  The dashboard shares locks and sleep markers with an existing `rig-idle` setup. It creates no seats, boot services, or idle timers. Use `W` to resume workers manually.

## 업데이트 및 제거 | Updates and removal

- GitHub 설치본 업데이트 / Update a GitHub installation — `herdr plugin update local.openrig`
- 로컬 소스 설치 / Local source alternative — 압축을 푼 폴더에서 `sh install.sh`를 실행합니다. 로컬 설치본은 `~/.local/share/openrig-dashboard`에 연결되며 백업은 `~/.config/openrig-dashboard/backup-*`에 저장됩니다. Run this from the extracted folder for a local link. Rerun it if the Node or Python path changes.
- 제거하려면 설정에서 이 플러그인의 단축키 블록만 삭제하고 `herdr config check && herdr server reload-config`를 실행하세요. GitHub 설치본은 `herdr plugin uninstall local.openrig`, 로컬 연결은 `herdr plugin unlink local.openrig`을 사용하세요.<br>
  Remove only this plugin’s shortcut block, validate and reload, then use the uninstall command for GitHub or the unlink command for a local link. Local backups and independent OpenRig services remain.

<a id="manual"></a>

## 직접 따라 하기 | Manual walkthrough

처음 설치하는 분을 위한 안내입니다. **Mac에서는 터미널 앱**, **Linux에서는 터미널**을 열고 아래 명령을 한 단계씩 실행하세요. 각 단계는 같은 터미널에서 진행합니다.<br>
For a first installation, open Terminal on your Mac or a terminal on Linux. Keep the same window open. Copy each command, press Enter, and check the result before continuing.

### 1. 준비 확인 / Check your setup

```sh
herdr status server
rig host ls
herdr plugin list
```

Herdr에 `running`이 표시되고 로컬 OpenRig가 선택돼 있어야 합니다. 이미 `local.openrig`이 활성화돼 있으면 3단계로 넘어가세요. `command not found`가 뜨면 맨 위의 AI 요청문을 사용해 누락된 프로그램부터 확인하세요.<br>
Check for a running Herdr server and a local OpenRig selection. If `local.openrig` is already enabled, skip to step 3. If a command is missing, use the AI prompt above to check prerequisites.

### 2. 플러그인 설치 / Install the plugin

```sh
herdr plugin install dryadsoft/openrig-dashboard
```

미리보기에 `dryadsoft/openrig-dashboard`와 `local.openrig`이 맞는지 보고 설치를 승인하세요.<br>
Check the repository name and plugin ID in the preview, then confirm installation.

### 3. 먼저 열어 보기 / Open it once

```sh
herdr plugin action invoke local.openrig.open
```

Herdr에 팝업이 뜨면 성공입니다. `Esc`를 눌러 닫으세요. 아래 4~6단계에서 단축키를 추가합니다.<br>
Look for the popup in Herdr. Press Esc to close it. The next steps add the keyboard shortcut.

### 4. 설정 파일 백업 / Back up the settings

```sh
cfg="$(herdr --help 2>&1 | sed -n 's/^Config: *//p' | head -n 1)"
printf '%s\n' "$cfg"
```

`config.toml`로 끝나는 경로가 보여야 합니다. 경로가 비어 있으면 여기서 멈추고 AI 요청문을 사용하세요. 경로가 맞으면 아래 명령으로 백업하고 편집기를 여세요.<br>
You should see a path ending in `config.toml`. If it is blank, stop and use the AI prompt. Otherwise, back up the file and open the editor.

```sh
if [ -n "$cfg" ]; then
  backup="$cfg.backup-$(date +%Y%m%d-%H%M%S)"
  if [ -f "$cfg" ]; then cp -p "$cfg" "$backup"; else touch "$backup"; fi && nano "$cfg"
fi
```

### 5. 단축키 추가 / Add the shortcut

편집기에서 `Ctrl+W`(일부 버전은 `Ctrl+F`)로 `local.openrig.open`과 `prefix+d`를 각각 검색하세요. 이미 등록돼 있거나 다른 기능이 쓰는 키라면 추가하지 말고 `Ctrl+X`로 닫으세요. 둘 다 없으면 **파일 맨 아래**에 다음 네 줄을 붙여넣으세요.<br>
In nano, use Ctrl+W (Ctrl+F in some versions) to search for `local.openrig.open` and `prefix+d` separately. If either is present, exit with Ctrl+X and check the existing shortcut. Otherwise, paste these four lines at the **end of the file**.

```toml
[[keys.command]]
key = "prefix+d"
type = "plugin_action"
command = "local.openrig.open"
```

**저장하고 닫기 / Save and exit** `Ctrl+O` → `Enter` → `Ctrl+X`

### 6. 적용하고 열기 / Apply and open

```sh
herdr config check && herdr server reload-config
```

설정 검사를 통과하면 Herdr로 돌아가 **Ctrl+B를 누른 뒤 두 키에서 손을 떼고 소문자 d**를 누르세요. Mac에서도 Command 대신 Control을 씁니다. prefix를 바꿨다면 그 키를 먼저 누르세요.<br>
After validation succeeds, return to Herdr. **Press Ctrl+B, release both keys, then press lowercase d.** Use the Control key on a Mac. If you customized the prefix, use yours first.

**오류가 났을 때 / If validation fails**

같은 터미널에서 아래 명령으로 4단계 백업을 복원하세요. 이후 3단계 명령으로 단축키 없이도 열 수 있습니다.<br>
In the same terminal, restore the backup from step 4. You can still use the command in step 3 to open the dashboard.

```sh
cp -p "$backup" "$cfg" && herdr config check && herdr server reload-config
```

**User guides** · [한국어](README.md) · [English](README.en.md)

**AI operator guides** · [한국어](AI.md) · [English](AI.en.md)

# OpenRig Dashboard

**Linux & macOS** · Herdr TUI · v3.1.1

Open a popup in Herdr to inspect existing local OpenRig seats, attach to terminals, sleep or wake workers, recover sessions and manage versions. The dashboard lists existing teams and Leads. Active queue and blocked-item views are read-only. The interface uses Korean labels.

The dashboard counts non-Kernel seats. Recovery counts Codex seats including Kernel. 휴면 means registered sleep, 수동 중지 means a manual stop, 오프라인 means a disconnected seat, and 확인 필요 means an uncertain registration.

**Upgrading from earlier versions** · Version 3.0.0 focuses on seat management. Existing work, sessions, settings and history are preserved without automatic cleanup. If you used the previous automation features, follow the [upgrade guide](UPGRADE.md) before updating.

## First session

New installation? [Follow the setup walkthrough](#manual) or [give the installation steps to your assistant](#ai-install). The popup uses Korean labels. Open it on the machine that owns the seats.

1. Press your Herdr prefix (default `Ctrl+B`), release it, then press lowercase `d` if the shortcut is configured. You can also run `herdr plugin action invoke local.openrig.open`. Use at least 48 columns and 10 rows for seat actions.
2. Check the hostname and team. Press `R` to refresh. `Tab` opens the active queue. Select a job and press `Enter` to read it, then return to the seat list with `Tab`. On a seat, `Enter` attaches to the real terminal. Use `Ctrl+]` to detach.
3. Press `P`. Type to filter or press `+` to register a folder. Check the path at the bottom and press `Enter`. Use `P` then `Ctrl+D` to clear a previous selection. The same selection applies across teams.
4. Press `B` to inspect blocked items and `M` to check recovery and version status. Review the confirmation screen before making changes.
5. Press `X` on the main screen to close the popup. This leaves seats running. To stop eligible idle workers across local teams, use `A` and review the full list and wake instructions first.

**Read the state before acting.** 대기 means running and waiting. 휴면 indicates registered wake support. For 수동 중지, use `W` when needed. For 오프라인 or 확인 필요, refresh and inspect `M` before recovery. The dashboard and `M` count different seats, so compare the seat name and runtime first.

[Keys](#controls) · [Projects](#select-a-project) · [Recovery](#recovery-and-version-management) · [Plugin updates](#updates-and-removal)

## Recovery and version management

Press Enter on the first action and review the plan before confirming with Y. It recovers local seats, adopts a newer installed Codex if available, applies the selected version to eligible idle seats and checks conversation continuity. Daemon restarts need separate confirmation. Follow the highlighted next action to inspect blockers or sessions and retry. Ending sessions requires explicit confirmation. **업데이트 관리** always occupies the second row. When available, view seat application history under Codex → 좌석 적용 및 복구 → 좌석별 적용 기록. It compares the dedicated version with the locally installed Homebrew or npm version and shows the upgrade path or outstanding seat status. Choose Codex → 버전 관리 for version changes or Codex → 좌석 적용 및 복구 for outstanding seat and daemon actions. Esc returns one level. **세션 및 보류 관리** groups sessions and blocked work. **고급 설정** contains recovery without upgrades and conversation checks.

**세션 종료·정리** checks one local Codex seat on Enter and again after Y. It stops an idle managed seat or clears stale bindings for a dead seat. Stored conversation history is retained. A stopped seat may need an explicit rig launch. Attached terminals, work, pending input and uncertain live identities prevent closure.

Use **재부팅 전 대화 점검** before shutdown to compare managed Codex processes and saved conversations. This read-only check skips intentionally stopped seats and cannot guarantee a cold boot. For supported 0.178.0 workspace-write resumes the launcher translates absolute additional directories to writable roots without changing the sandbox or approval mode. Custom root lists are left untouched.

Press **B** from the dashboard or recovery menu to inspect blocked items across local seats, including Kernel. Enter opens details. Both the blocked-item view and the queue are read-only.

Seat updates also distinguish unclaimed pending deliveries from running work. On macOS, if CODEX_HOME drift persists after pinning, restart the daemon from management to explicitly pass its verified default home. Repeat seat diagnostics before applying. Per-account settings and native restart refusals remain in force.

Daemon restart checks the full local queue and seat state before confirmation and again before restart. Unclaimed pending deliveries remain queued. Active or blocked work, unresolved prompts and uncertain seat state prevent restart and show the reason.

Press **M** in the dashboard, even if seat discovery failed. Run `sh start.sh manage` from the installation folder to open management directly. **R** refreshes the list. **Enter** selects an action and **Y** confirms changes. Use PgUp and PgDn for long results.

The target is the selected Codex release on this host. Each group shows matching running seats divided by all running seats. Stopped seats are excluded and unknown versions never count as matches. Press R to refresh.

Diagnostics only request restart plans. If the daemon lacks the dedicated path, review the connection interruption before confirming a daemon restart and seat recovery. Work and session checks must pass first. Use the pending-seat update action for remaining older processes once the daemon uses the dedicated path. A `settings_drift` refusal requires reviewing launch settings. No forced migration is attempted.

- Recovery checks the local Kernel and team Leads. On Linux it uses the existing user services `openrig-daemon.service` and `rig-leads.service` when available. Individual restores check the snapshot and effects on other seats. Running and intentionally stopped seats stay untouched.
- Codex updates compare the selected version against Homebrew on macOS or global npm on Linux x86_64. The update appears only for a newer installed version. On macOS, staging prefers the matching Codex cache and falls back to Homebrew when absent. macOS verifies signatures. Linux checks the matching official npm archive against its SHA-512 digest. Before switching, both platforms run Codex and its helpers individually. A failure or a 10-second timeout per executable leaves the current selection unchanged. Staged releases can be reused offline. Integrity checks do not establish seat compatibility.
- Stage the initial release with `python3 versions.py stage` and select it with `python3 versions.py activate VERSION`. Prepend `$HOME/.local/share/openrig-codex/bin` to the daemon launch PATH only, preserving credentials and existing paths. Until the daemon uses this path, version changes only update the selection.
- With the dedicated path active, eligible idle Codex seats in the Kernel and teams restart individually on their own conversations. Stopped seats pick up the release at next launch. Busy or unverified seats are deferred. The previous release can be restored when available. Unknown running versions are marked as unverified.
- The separate OpenRig CLI update check queries npm. Installation requires confirmation, a matching global npm installation and no existing daemon record. Update the Herdr plugin separately with the GitHub command below.
- On macOS an optional owner-controlled executable at `~/.config/openrig-dashboard/recover` can prepare the daemon without arguments, finish recovery with `after`, or display agents with `show`. Only install hooks you have reviewed. Personal settings and service files remain local.

After reboot, **M → 고급 설정 → 복구만 실행** checks detached Codex Leads. A session must predate the current boot, have a saved conversation, and pass checks for existing terminals, work and input. Intentional stops stay stopped.

## AGY maintenance

macOS `agy-plain` and Linux `antigravity` seats appear as AGY. W checks the saved conversation. S and A require existing on-demand integration, a verified live conversation, an empty prompt and an idle worker. Detach AGY terminals first. macOS workers require prior registration.

- With an AGY seat present, use **M → 업데이트 관리 → AGY → 설치·배포 버전 확인** to compare the installed CLI with the official release. An unavailable version appears as unknown. Running seats may use a different version.
- Finish work and put AGY to sleep before choosing **AGY 업데이트**. Review both versions and press Y to download and verify the official release, back up the old executable and replace this host's `~/.local/bin/agy`. Codex updates run separately.
- Choose **AGY 이전 버전 복원** to restore a backup. If none exists, enter an earlier official version (`x.y.z`). Esc cancels. Recheck the installed version. AGY may update itself again on launch. When work requires it, wake with W and verify the original conversation resumes.
- **고급 설정 → AGY 연결 점검·복구** checks live conversations and saved IDs. Intentional stops stay stopped. Only an unexpected outage with no work, held input or existing terminal can be restored after individual confirmation. Check the saved conversation again after launch. **재부팅 전 대화 점검** includes live AGY seats and skips intentional stops.
- For an unconfirmed wake, check the original queue item and the current session first. Never use a fresh launch to resolve missing conversation evidence. An automatic periodic snapshot may carry the previous conversation only when OpenRig selects it automatically. Keep the local manager or Linux idle bridge connected. Claude and unknown runtimes have no sleep or recovery adapter.

## Recommended setup · Ask your AI

Paste this prompt into a coding assistant on the computer where you use Herdr. It needs access to the linked README, a local terminal, and your Herdr configuration.

```text
https://raw.githubusercontent.com/dryadsoft/openrig-dashboard/main/README.en.md

Read this README and follow “AI installation instructions” to install OpenRig Dashboard from GitHub in Herdr on this computer.
Bind the popup to the current Herdr prefix followed by lowercase d (default Ctrl+B, then d). Preserve my prefix and existing shortcuts.
Back up the configuration, install the plugin, validate and reload the configuration, and open the popup to verify it.
Keep my sessions running and do not assign real work. Tell me what you verified and what I still need to check.
```

Prefer to do it yourself? [Follow the six steps below](#manual).

## Requirements

- Run Herdr TUI 0.9.5+ and OpenRig locally on the same computer. The reference CLI version is OpenRig 0.7.30. Make sure Git, tmux, and Python 3.9+ with `curses` are available. No GitHub login is needed.

<a id="ai-install"></a>

<details>
<summary><strong>AI installation instructions</strong></summary>

When the user asks you to install, follow these steps in a local terminal as the user who runs Herdr.

### 1. Inspect the local environment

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

- Check that the local host is selected before running `rig ps --nodes -A`. Do not change the selected host or operate a remote rig. Report missing prerequisites. Keep existing sessions and OpenRig policies intact.

### 2. Choose the installation path

[Manifest](https://github.com/dryadsoft/openrig-dashboard/blob/main/herdr-plugin.toml) · [Launcher](https://github.com/dryadsoft/openrig-dashboard/blob/main/start.sh) · [Dashboard](https://github.com/dryadsoft/openrig-dashboard/blob/main/dashboard.py) · [OpenRig adapter](https://github.com/dryadsoft/openrig-dashboard/blob/main/localrig.py)

Review the source and installation preview. Choose the matching action.

| Current state | Action |
|---|---|
| New installation | `herdr plugin install dryadsoft/openrig-dashboard` |
| Same GitHub source | Run `herdr plugin update local.openrig` only if needed. |
| Disabled | Verify the source, then run `herdr plugin enable local.openrig`. |
| Local link or another source | Preserve local changes and confirm before replacing the installation. |

For an approved migration, record the original path, run `herdr plugin unlink local.openrig`, then install from GitHub. If installation fails, relink the saved path with `herdr plugin link "<original path>" --enabled`.

### 3. Register the shortcut

Use the actual `Config:` path reported by Herdr, including any `HERDR_CONFIG_PATH` override. Back up the existing file before editing. Preserve its contents and the current prefix.

- Keep an existing binding for this action. If another command uses `prefix+d`, leave it intact and suggest an unused alternative. Check both custom and default keys. If available, append this block **once**.

```toml
[[keys.command]]
key = "prefix+d"
type = "plugin_action"
command = "local.openrig.open"
```

### 4. Verify and report

```sh
herdr config check && herdr server reload-config
herdr plugin list
herdr plugin action list --plugin local.openrig
herdr plugin action invoke local.openrig.open
```

- If validation or reload fails, restore the backup and recheck it. Keep existing sessions running. Compare the popup with the local seat list, excluding Kernel. Do not wake or stop workers or submit test jobs. Report the installed version, configuration and backup paths, active shortcut, and test results. Distinguish a successful action invocation from a physical keypress test.

</details>

## Controls

| Key | Action |
|---|---|
| `Ctrl+B`, `d` | Open with the default prefix, then lowercase d |
| ↑ ↓ or `k` `j` | Select a seat or job |
| `Enter` | Attach to the selected seat’s terminal or view job details in the queue |
| `Esc` | Close the popup during chat or work and on worker seats. Go back one level in Codex Lead menus. |
| `Ctrl+C` | Close the popup without sending the key to the attached seat |
| `Ctrl+]` | Detach and return to the popup |
| `W` | Wake a seat with a valid restore plan |
| `A` | Review eligible local Codex and AGY workers and confirm batch stop with Y |
| `S` | Stop an idle, unattached worker after confirmation |
| `M` | Open recovery and runtime update management |
| `B` | Inspect blocked jobs, including Kernel |
| `P` | Find or select a project and connect a Lead on first use |
| `L` | Check the current team’s connection or resume approval |
| ← → | Page through a long confirmation |
| `Tab` | Toggle seats and active jobs |
| `R` | Refresh now |
| `Esc` or `X` | Close the popup from the main screen or during a refresh |

Brief activity without linked work initially shows as 확인 중. Stop checks use raw state. Batch stop excludes Leads and Kernel, rechecking work, input, conversation and restore plans per seat. Regular attachments block stopping. A single OpenRig Herdr tile with no input for 15 minutes is marked for disconnection in the preview. With the on-demand manager installed, A saves a snapshot for each registered worker and enables wake on a new on-demand assignment from its Lead after checking the stop. Use --no-nudge for sleeping workers. Without the manager the preview explains that W is needed to resume.

An optional user-owned executable at ~/.config/openrig-dashboard/idle-bridge integrates an existing Linux rig-idle service. The dashboard calls prepare and register under the idle lock. The host verifies session identity and the stop event before enabling wake. See the service migration instructions below to connect the bundled logic to an existing timer.

Pressing `Enter` in the seat list connects to the actual terminal. Ordinary input goes to that seat. In a Lead's `/hooks` menu, `Esc` returns to the same conversation. In a submenu, it goes back one level. Press `Esc` again in the conversation to close the popup without interrupting work. If the menu navigation hint cannot be detected, only the popup closes. Use `Ctrl+]` to return to the seat list or `Ctrl+C` to close the popup.

## Select a project

Press `P` for one column below 80 terminal cells, two from 80 and three from 120. The footer shows the focused path. Press `?` for actions.

| Keys | Action |
|---|---|
| Type, Ctrl+U | Search by name, Korean initials or path, clear search |
| Arrows, Tab / Shift+Tab | Navigate, jump to next / previous group |
| Enter, Ctrl+D, Esc | Select, clear selection, return |
| + | Browse folders. Enter or → opens a folder, ← goes up. Press Enter on the first row or use Ctrl+L with an absolute or `~/` path to register and select immediately. |
| Ctrl+F | Choose a folder, then press Enter on the first row or Ctrl+F to scan for Git, Node.js, Python, Rust and Go projects. |
| Space, Ctrl+T | Mark multiple projects. Use Ctrl+T while filtering. |
| Ctrl+G, Ctrl+N | Group marked or focused items, rename the current group |
| Ctrl+R, Ctrl+S, Ctrl+E | Reorder within a group, set group color, rename the focused entry |
| Ctrl+X | Unregister marked or focused entries after Y confirmation. Folders stay on disk. |

In the browser or scan results, use Space to toggle folders, Tab to review and Ctrl+A/D to mark or unmark filtered rows. F2 or Ctrl+S saves, Esc discards staged changes. Removing registrations requires confirmation. Scans run only on request and stop at 3,000 directories, 50,000 entries or depth 15.

**Storage** · Teams on this host share the selection in `~/.config/openrig-dashboard/projects.json`. When sharing a catalog with `pj`, the picker also reads registrations from `$XDG_CONFIG_HOME/my-tui/config.json` (default `~/.config/my-tui/config.json`). Each seat keeps its working directory and permissions.

### Use the selection in a Codex Lead

1. Highlight a Lead, press `P`, then select a project with `Enter`. With a teammate highlighted, Dashboard only selects a Lead automatically if the team has exactly one.
2. On first use, check the Lead, project, profile and operating directory under **프로젝트 연결**. Press `Enter` to install the integration for that Lead. `Esc` defers setup and keeps the selection.
3. Review the **OpenRig · 선택 프로젝트 전달** command in **Codex 승인**. Press lowercase `t` to trust that hook. Dashboard finds the exact handler in a separate Codex review screen, relays your key and checks the saved approval. It never sends keys to your live Lead or approves all hooks.
4. After setup, switch projects with `P` and `Enter`. Each new request uses the latest selection. Explicit targets and verified caller projects take priority. Ongoing tasks and follow-ups retain their paths. Clear the selection with `P` then `Ctrl+D`.

The header shows the current team's connection. Press `L` for details or `R` to refresh.

| Status | Next step |
|---|---|
| 미연결 / 승인 필요 | Press `L` to connect or resume approval. |
| 연결됨 | The profile's hook and approval are verified. Ask the Lead which project is current to check delivery. |
| 재시작 대기 / 호출 대기 | The running seat predates installation or the seat is stopped. Finish active work before restarting with the same conversation, or wake the stopped Lead. Specify the project path until then. |
| 설정 확인 / 훅 미감지 / 사용 중지 | Check `L` for details. If necessary, compare the `lead_project.py` command and seat address under the Lead’s `/hooks → UserPromptSubmit`. |

Existing approved unnamed handlers are preserved to avoid a second review. A new connection copies three files into the Lead's `.codex/dashboard/` and appends a handler to `.codex/hooks.json` after backing up existing settings in the same folder. Shared operating directories and conflicting files block installation. Selection is shared on this host. Approval is checked per Lead profile. Setup leaves seats running and preserves their write permissions.

## Local behavior

- Refreshes every five seconds. Linux shows PSS and CPU use since the last sample. macOS sums RSS and %CPU from `ps`. These metrics differ across platforms. Inaccessible tmux sessions can prevent measurement or stopping a worker.

- Override Lead detection by rig name and logical seat IDs in `~/.config/openrig-dashboard/leads.json`.

```json
{"example": ["ops.coordinator"]}
```

- The dashboard shares locks and sleep markers with an existing `rig-idle` setup. It creates no seats, boot services, or idle timers. Use `W` to resume workers manually.

## Updates and removal

### Update a GitHub installation in one command

Close the Dashboard popup on the target machine. Run the following command there. The `--yes` flag approves the update for this plugin.

```sh
herdr plugin update --yes local.openrig && herdr plugin list --plugin local.openrig
```

To run the same update over SSH, replace `HOST` with your SSH alias and use this command instead.

```sh
ssh HOST 'herdr plugin update --yes local.openrig && herdr plugin list --plugin local.openrig'
```

Compare the commit after `github:dryadsoft/openrig-dashboard@` with the first field printed below, then reopen the popup. Running `git pull` in a separate checkout leaves Herdr’s managed installation unchanged.

```sh
git ls-remote https://github.com/dryadsoft/openrig-dashboard.git refs/heads/main
```

### Connect existing services

Connect an existing host once to manage recovery, idle and wake code with subsequent Herdr GitHub updates. This migration requires jq and Git. It does not provision services or accounts. Check the paths printed by the first Python command before running the last line.

- macOS uses the existing launchd manager.py and recover entry points. The authenticated daemon starter, state, snapshots and 30-second schedule stay local.
- Linux uses the existing ops/idle.py and idle-bridge entry points for systemd and rig-flow. Keep the host ops modules, one-minute timer, policies, credentials and work history on the machine.

```sh
root=$(jq -er '.[] | select(.plugin_id=="local.openrig" and .enabled==true) | .plugin_root' "$HOME/.config/herdr/plugins.json")
python3 "$root/service_setup.py"
python3 "$root/service_setup.py" --apply
```

Each invocation checks the enabled GitHub checkout, commit and Python files before operating on seats. Before disabling or removing the plugin, use the printed backup directory with `python3 "$root/service_setup.py" --rollback BACKUP` to restore the prior entry points. Verify with `python3 ~/.local/share/openrig/on-demand/manager.py inspect` on macOS or `rig-idle inspect` on Linux.

### Local installation and removal

- For a local installation, run `sh install.sh` in the extracted folder. Files go to `~/.local/share/openrig-dashboard` and backups to `~/.config/openrig-dashboard/backup-*`.
- To remove the plugin, delete only its shortcut block, then run `herdr config check && herdr server reload-config`. Use `herdr plugin uninstall local.openrig` for GitHub installations or `herdr plugin unlink local.openrig` for local links. Local backups and OpenRig services remain intact.

<a id="manual"></a>

## Manual walkthrough

For a first installation, open Terminal on your Mac or a terminal on Linux. Keep the same window open. Copy each command, press Enter, and check the result before continuing.

### 1. Check your setup

```sh
herdr status server
rig host ls
herdr plugin list
```

Check for a running Herdr server and a local OpenRig selection. If `local.openrig` is already enabled, skip to step 3. If a command is missing, use the AI prompt above to check prerequisites.

### 2. Install the plugin

```sh
herdr plugin install dryadsoft/openrig-dashboard
```

Check the repository name and plugin ID in the preview, then confirm installation.

### 3. Open it once

```sh
herdr plugin action invoke local.openrig.open
```

Look for the popup in Herdr. Press Esc to close it. The next steps add the keyboard shortcut.

### 4. Back up the settings

```sh
cfg="$(herdr --help 2>&1 | sed -n 's/^Config: *//p' | head -n 1)"
printf '%s\n' "$cfg"
```

You should see a path ending in `config.toml`. If it is blank, stop and use the AI prompt. Otherwise, back up the file and open the editor.

```sh
if [ -n "$cfg" ]; then
  backup="$cfg.backup-$(date +%Y%m%d-%H%M%S)"
  if [ -f "$cfg" ]; then cp -p "$cfg" "$backup"; else touch "$backup"; fi && nano "$cfg"
fi
```

### 5. Add the shortcut

In nano, use Ctrl+W (Ctrl+F in some versions) to search for `local.openrig.open` and `prefix+d` separately. If either is present, exit with Ctrl+X and check the existing shortcut. Otherwise, paste these four lines at the **end of the file**.

```toml
[[keys.command]]
key = "prefix+d"
type = "plugin_action"
command = "local.openrig.open"
```

**Save and exit** `Ctrl+O` → `Enter` → `Ctrl+X`

### 6. Apply and open

```sh
herdr config check && herdr server reload-config
```

After validation succeeds, return to Herdr. **Press Ctrl+B, release both keys, then press lowercase d.** Use the Control key on a Mac. If you customized the prefix, use yours first.

**If validation fails**

In the same terminal, restore the backup from step 4. You can still use the command in step 3 to open the dashboard.

```sh
cp -p "$backup" "$cfg" && herdr config check && herdr server reload-config
```

# Ask Me for Orca

[English](README.md)

<p align="center"><a href="https://github.com/impinethanku/ask-me-for-orca/releases"><img src="media/badges/release.svg" alt="release" height="28"></a> <a href="LICENSE"><img src="media/badges/license.svg" alt="license" height="28"></a> <a href="https://orca.dev/download"><img src="media/badges/orca.svg" alt="Orca version" height="28"></a> <a href="#%EC%84%A4%EC%B9%98"><img src="media/badges/platforms.svg" alt="platforms" height="28"></a></p>

**TL;DR:** Orca의 에이전트가 질문하면 다른 앱을 쓰는 중에도 작은 창으로 알려 줍니다. Claude Code 질문은 팝업에서 바로 답할 수 있고, OpenCode 질문은 연동을 켜면 팝업에서 답할 수 있습니다. 다른 에이전트 질문은 채팅으로 가서 답합니다. Windows, macOS, Linux에서 쓸 수 있습니다.

<img src="media/cover.png" alt="Ask Me: 종이접기 글을 보는 중에 에이전트의 질문이 작은 창으로 뜬 모습">

https://github.com/user-attachments/assets/9b9d6f5e-6c6a-46ea-afc4-07a5a653653c

딴 데 보다가 Orca로 돌아왔더니, 에이전트가 하나만 골라 달라며 한 시간째 기다리고 있던 적 있나요?

그래서 Ask Me를 만들었습니다. 다른 앱을 쓰는 동안 Orca의 에이전트가 질문하면 작은 창이 뜹니다. Claude Code에는 거기서 바로 답하고, OpenCode 질문에는 연동을 켜면 답할 수 있습니다. 다른 에이전트 질문은 버튼을 눌러 그 채팅으로 가서 답하면 됩니다.

팝업이 떠도 치던 글은 끊기지 않습니다. 팝업을 클릭하기 전까지는 키 입력이 원래 앱으로 그대로 들어갑니다.

Windows, macOS, Linux의 Orca에서 쓸 수 있습니다.

| 에이전트 | 팝업이 뜨는 때 | 답하는 곳 |
| --- | --- | --- |
| **Claude Code** | 선택지를 줄 때, 답이 질문으로 끝날 때 | 팝업 |
| **OpenCode** | OpenCode의 질문 양식으로 물을 때. 선택지가 없는 질문도 뜹니다. | 팝업(OpenCode 연동 필요, OpenCode 2.5 이상) |
| **Orca의 다른 에이전트** | 지원되는 질문 도구로 물을 때. 선택지가 없는 질문도 뜹니다. | 채팅. **채팅으로 가기**를 누르면 열립니다. |

<img src="media/demo.gif" alt="파일을 어디에 저장할지 묻는 팝업에서 하나를 골라 보내고, 다음 팝업은 아이콘으로 접었다가 다시 펼쳐 답하는 모습">

그림은 영어 화면이고, 설정에서 한국어로 바꿀 수 있습니다.

## Claude가 선택지를 줄 때

<img src="media/guide.png" alt="번호 다섯 개로 설명한 선택지 팝업">

1. **프로젝트와 진행 상황:** Claude가 작업 중인 폴더 이름과 색, 질문이 여러 개면 답한 질문 수와 남은 질문 수가 나옵니다.
2. **접기와 닫기:** 접으면 아이콘이 되고 고른 답은 그대로 남습니다. ×나 `Esc`로 닫으면 질문은 채팅에 남습니다. ×, `Esc`, **앱에서 답할게요**로 닫으면 쓰던 답은 사라집니다.
3. **선택지:** Claude가 준 선택지와 설명입니다. 여러 개를 고를 수 있는 질문도 있습니다.
4. **직접 입력:** 하고 싶은 말을 쓰거나, 고른 답에 메모를 붙입니다.
5. **보내기와 앱에서 답할게요:** **보내기**나 `Ctrl+Enter`(macOS에서는 `⌘Enter`)를 누르면 Claude에게 바로 전달됩니다. **앱에서 답할게요**를 누르면 팝업이 닫히고 설정에서 고른 앱이 앞으로 나옵니다. 기본값은 Orca입니다. Orca일 때 봇 채팅이면 그 채팅이, 터미널에서 실행한 Claude Code면 그 터미널이 열리고, 그 밖의 채팅이면 그 채팅의 워크스페이스가 열립니다.

- 창은 채팅마다 하나씩 뜹니다. 위쪽 이름과 색으로 어느 채팅인지 알 수 있고, Orca 봇이면 위쪽에 봇 이름과 색이 나옵니다.
- 빠뜨린 질문이 있으면 보내기 전에 알려 줍니다.
- 창 크기는 질문 길이에 따라 달라집니다. 항상 다른 창 위에 있고, 위쪽을 끌어 옮길 수 있습니다.

## Claude의 답이 질문으로 끝날 때

<img src="media/reply.png" alt="번호 네 개로 설명한 답하기 팝업">

1. **Claude의 답:** 답이 질문으로 끝나면 뜹니다.
2. **링크:** 링크를 누르면 열립니다. Windows에서는 `C:\`처럼 드라이브 문자로 시작하는 파일 경로도 열립니다.
3. **답 쓰는 칸:** 여기에 쓰고 `Ctrl+Enter`(macOS에서는 `⌘Enter`)로 보냅니다.
4. **사진:** 캡처를 붙여 넣거나 끌어다 놓습니다. 보내기 전에 뺄 수도 있습니다.

- Ask Me는 한국어와 영어 답의 끝부분을 살펴, 질문으로 끝나면 팝업으로 띄웁니다.
- 팝업은 질문이 있는 답의 끝부분부터 보여 줍니다. 긴 답은 마지막 3,000자만 나옵니다.
- 표와 목록, 코드 블록은 물론 Orca 채팅에 첨부된 HTML 시각화와 그 안의 그림까지 볼 수 있습니다.
- 사진은 PNG, JPG, GIF, WebP, BMP 형식으로 붙일 수 있습니다. 사진을 저장하지 못하면 알려 주고, 쓰던 답은 그대로 남습니다.

## 다른 에이전트가 물을 때

맨 위에 에이전트 이름이, 그 아래에 질문과 선택지가 나옵니다. 읽기 전용 창이라 답을 적는 칸은 없습니다. 기본 설정에서는 **채팅으로 가기**를 누르면 Orca가 앞으로 나옵니다.

- 봇이 물었다면 해당 채팅이 열리고, 터미널 에이전트가 물었다면 해당 터미널로 이동합니다.
- 그 밖의 채팅이면 그 채팅이 있는 워크스페이스가 열립니다.

설정에서 다른 앱을 골랐다면 그 앱이 앞으로 나옵니다.

채팅에서 답하면 이 읽기 전용 팝업은 저절로 닫힙니다.

OpenCode 질문을 팝업에서 답하려면 패널 설정에서 **팝업에서 OpenCode 질문에 답하기**를 켜고 OpenCode를 다시 열어야 합니다. OpenCode가 설치돼 있으면 패널 설정에 이 항목이 나옵니다.

## 자리를 비웠을 때

<img src="media/away.png" alt="3분 동안 입력이 없으면 닫힌다고 적힌 선택지 팝업">

마우스와 키보드를 2분 동안 안 쓰면 질문 팝업이 새로 뜨지 않습니다. 입력 없이 3분이 지나면 떠 있던 질문 팝업도 닫힙니다. 고른 답이 있거나, 글을 쓰는 중이거나, 사진을 붙였다면 닫히지 않습니다. 질문은 채팅에 남아 있으니 휴대폰으로 답해도 됩니다.

Claude의 답을 보여 주는 팝업은 이 시간과 상관없이 25분 동안 떠 있습니다. 자리에 있어도 답하지 않은 팝업은 25분 뒤에 닫힙니다.

2분, 3분, 25분은 모두 설정에서 바꿀 수 있습니다. 자리 비움을 판단하는 앞의 두 시간은 0으로 두면 해당 기능이 꺼집니다.

Linux의 Wayland(XWayland)에서는 자리를 비웠는지 알 수 없어서 앞의 두 시간 기준이 적용되지 않고, 팝업에도 닫힌다는 안내가 나오지 않습니다.

## 지금 답하기 어려울 때

| | 팝업 | 질문 |
| --- | --- | --- |
| **접기** | 아이콘이 되고 쓰던 글은 남습니다. 아이콘을 누르면 다시 펼쳐집니다. | 계속 답을 기다립니다 |
| **닫기**(× 또는 `Esc`) | 다시 열 수 없습니다 | 채팅에 남습니다 |
| **채팅에서 답하기** | 저절로 닫힙니다. 쓰던 답이 있으면 닫히지 않습니다. | 채팅에서 답한 내용이 처리됩니다 |
| **Orca에서 그 채팅 열기** | 잠깐 뒤 저절로 닫힙니다. 쓰던 답이 있으면 닫히지 않습니다. Linux의 Wayland에서는 다른 앱에서 돌아왔을 때 닫히지 않을 수 있습니다. | 채팅에서 답을 기다립니다 |
| **시간이 다 되면** | 닫히고 쓰던 글은 저장됩니다 | 채팅에 남습니다 |

접은 팝업이 여러 개면 서로 겹치지 않게 나란히 놓입니다.

<img src="media/panel.png" alt="번호 다섯 개로 설명한 Orca의 Ask Me 패널">

1. **최근 팝업:** 최근 팝업 20개가 나옵니다. Orca 채팅과 연결된 항목을 누르면 해당 채팅이 열립니다. **Orca 채팅 없음** 항목에는 연결된 채팅이 없습니다.
2. **설정:** 화면 언어, 제외할 앱과 폴더, 시간 등을 바꿉니다.
3. **팝업 미리보기:** 누르면 열립니다. Claude에게는 아무것도 보내지 않습니다.
4. **켜고 끄기:** 팝업을 켜거나 끕니다. 잠시 멈출 때 씁니다.
5. **쓰던 답 열기:** 답을 쓰다가 제한 시간이 지나면 쓰던 글이 저장됩니다. 여기서 열 수 있습니다.

## 팝업이 뜨지 않는 경우

- 질문한 채팅을 열어 둔 채 Orca가 맨 앞에 있거나, 제외한 앱이 맨 앞에 있을 때. Orca를 쓰는 동안에도 다른 채팅의 질문은 뜹니다. 터미널, 파일, 브라우저 탭을 보고 있을 때도 마찬가지입니다.
  - **Orca 사용 중에도 다른 채팅 질문 띄우기**를 끄면 Orca 사용 중에는 어떤 질문도 띄우지 않습니다.
  - Orca 사용 중에 봇 그룹 채팅의 에이전트나 터미널에서 실행 중인 에이전트가 질문하면, 채팅과 마찬가지로 그 그룹 채팅(스레드)이나 터미널이 화면에 없을 때만 팝업이 뜹니다. 화면에 있는지 알 수 없으면 팝업이 뜨지 않습니다.
  - Orca 창이 두 개 이상이면 어느 채팅이 화면에 있는지 알 수 없어서, Orca를 쓰는 동안에는 어떤 질문도 뜨지 않습니다.
  - Linux의 Wayland에서는 Orca가 맨 앞에 있는지 알 수 없을 때가 있어서, 이 설정을 꺼도 Orca를 쓰는 동안 팝업이 뜰 수 있습니다.
  - 다른 앱을 쓰는 동안에는 그룹 채팅의 질문도 뜹니다. Claude Code의 선택지 질문에는 팝업에서 답할 수 있고, 글로 묻는 질문은 팝업에서 보기만 할 수 있으며 답은 그룹 채팅에서 해야 합니다.
- 제외한 폴더에 있는 채팅이거나, 질문에 제외하기로 한 키워드가 있을 때(대소문자는 가리지 않습니다)
- 패널에서 팝업을 껐을 때

Orca를 꺼도 Claude Code의 팝업은 계속 뜹니다. 팝업을 멈추려면 Orca를 켠 상태에서 패널에서 끄거나 플러그인을 꺼야 합니다.

## 설치

필요한 것:

- Orca 1.4.248 이상
- Windows: PowerShell 5.1, Python 3.10 이상
- macOS: Python 3.9 이상. Apple Command Line Tools에 들어 있는 `python3`면 됩니다.
- Linux: X11 데스크톱 또는 XWayland가 있는 Wayland, Python 3.9 이상, GTK 3와 WebKitGTK(`python3-gi`, `gir1.2-webkit2-4.1`), `xdotool`과 `xprop`. XWayland가 없으면 팝업이 뜨지 않으므로 채팅에서 답해야 합니다. 플러그인이 켜질 때마다 한 번 그 이유를 알려 줍니다. 팝업이 잘 뜨다가 XWayland가 응답을 멈추면 다시 알려 줍니다.
- Claude Code를 쓴다면: [훅](https://code.claude.com/docs/en/hooks)의 `args`와 `asyncRewake`를 지원하는 버전
- 팝업에서 OpenCode 질문에 답하려면: OpenCode 2.5 이상

1. Orca 설정 → 플러그인에서 플러그인 시스템을 켭니다.
2. Windows에서는 PowerShell을, macOS와 Linux에서는 터미널을 열어 아래 명령을 실행합니다. 설치 내용을 확인한 뒤 Orca에서 Ask Me를 켭니다.

   ```sh
   orca plugin install impinethanku/ask-me-for-orca
   ```

   Linux에서는 `orca-ide plugin install impinethanku/ask-me-for-orca`를 실행합니다. Linux의 `orca`는 GNOME 화면 낭독기 명령입니다.

다른 에이전트의 질문은 이때부터 팝업으로 뜹니다. 아래는 Claude Code를 연결하는 순서입니다.

3. Orca에서 **Ask Me** 패널을 열고 **연결**(Connect)을 누릅니다.

<img src="media/connect.png" alt="연결 상태와 연결 버튼을 설명한 그림">

4. 바뀔 파일을 확인하고 **파일 바꾸기**(Change the file)를 누릅니다. Claude Code는 자기 설정 파일에 있는 훅으로만 팝업을 띄울 수 있어서, 그 파일에 훅 4개를 넣습니다. 원래 파일은 `.bak` 파일로 남습니다.

<img src="media/confirm.png" alt="바뀔 설정 파일과 파일 바꾸기 버튼을 설명한 그림">

5. Claude Code 채팅을 새로 시작합니다. 열려 있던 채팅에는 적용되지 않습니다.

**팝업 미리보기**를 누르면 바로 열립니다.

## 설정

패널에서 **설정**을 누릅니다. Orca 설정 → 플러그인 → Ask Me에서도 바꿀 수 있습니다. 실행 중인 앱 추가, 팝업에서 OpenCode 질문에 답하기, Claude Code 연결 해제는 패널에만 있습니다.

| 설정 | 설명 |
| --- | --- |
| **질문 알림 받기** | 모든 질문 알림을 받거나, 제외할 키워드가 들어 있는 질문만 뺄 수 있습니다. |
| **화면 언어** | 팝업과 패널의 언어입니다. 영어와 한국어가 있습니다. |
| **Orca 사용 중에도 다른 채팅 질문 띄우기** | 켜 두면 화면에 보이는 채팅의 질문은 띄우지 않고 다른 채팅의 질문은 띄웁니다. 끄면 Orca 사용 중에는 어떤 질문도 띄우지 않습니다. 기본값은 켜짐입니다. |
| **팝업을 띄우지 않을 앱** | 이 앱이 맨 앞에 있으면 팝업이 뜨지 않습니다. |
| **실행 중인 앱 추가** | 파일 이름을 적는 대신 실행 중인 앱 목록에서 고릅니다. |
| **팝업을 띄우지 않을 폴더** | 경로 일부만 적어도 됩니다. |
| **답이 없으면 닫기** | 기본값은 25분입니다. 쓰던 답은 저장됩니다. |
| **자리를 비우면 띄우지 않기** | 이 시간 동안 입력이 없으면 질문 팝업이 새로 뜨지 않습니다. Claude의 답 팝업은 예외입니다. |
| **자리를 비우면 닫기** | 이 시간이 지나면 손대지 않은 질문 팝업을 닫습니다. Claude의 답 팝업은 예외입니다. |
| **'앱에서 답할게요'로 열 앱** | 여기서 고른 앱이 앞으로 나옵니다. |
| **붙여 넣은 사진을 저장할 폴더** | 사진과 보내지 못한 답이 저장됩니다. |
| **팝업에서 OpenCode 질문에 답하기** | OpenCode의 플러그인 폴더에 파일 하나를 넣습니다. 끄면 그 파일을 지웁니다. |
| **Claude Code 연결 해제** | 훅 4개를 뺍니다. 다른 훅은 그대로 둡니다. |

쓸 수 없는 값을 넣으면 그 칸 옆에 안내가 나옵니다.

패널은 Orca의 밝은 테마와 어두운 테마를 따라갑니다. 팝업 화면은 늘 어둡습니다.

<img src="media/themes.png" alt="밝은 테마와 어두운 테마의 패널을 나란히 놓은 그림">

## 컴퓨터에 저장되는 것

Windows에서는 처음 실행할 때 한 번 Microsoft의 WebView2 파일을 NuGet에서 받습니다. 그 밖의 인터넷 연결은 하루에 한 번 GitHub에서 새 버전이 있는지 확인하는 것뿐입니다. 나에 관한 내용이나 질문은 보내지 않습니다. 새 버전 확인은 설정에서 끌 수 있습니다. 팝업에 쓴 답은 질문한 에이전트에게 전달되고, 아래 내용은 내 컴퓨터에 저장됩니다.

| 내용 | 위치 |
| --- | --- |
| 최근 팝업 20개와 각 질문의 앞 200자 | `~/.ask-popup-orca` |
| 새 버전 확인 결과와 설정 화면에 표시된 버전 | `~/.ask-popup-orca` (`update.json`, `update-seen.txt`) |
| 보내지 못한 답(채팅에서 먼저 답한 뒤 팝업에 남은 것 포함) | 사진과 같은 폴더에 있는 텍스트 파일입니다. 패널에서 열 수 있습니다. |
| 붙여 넣은 사진 | `~/.claude/ask_popup_attachments` 또는 직접 정한 폴더 |

지난 팝업 기록과 저장된 답은 필요 없으면 지울 수 있습니다. `~/.ask-popup-orca` 폴더 전체는 플러그인을 제거한 뒤 지우세요.

## 단축키

| 위치 | 누를 것 | 하는 일 |
| --- | --- | --- |
| 팝업 | `Ctrl+Enter`(macOS에서는 `⌘Enter`) | 답을 보냅니다 |
| 팝업 | `Esc` | 팝업을 닫습니다 |
| 팝업 | `Ctrl+V`(macOS에서는 `⌘V`) | 사진을 붙입니다 |
| Orca 명령 | **Ask Me: Open the folded popup or recent popups** | 접은 팝업을 펼치거나 열린 팝업을 앞으로 가져옵니다. 열린 팝업이 없으면 패널을 엽니다 |
| Orca 명령 | **Ask Me: Preview the popup** | 미리보기 팝업을 엽니다 |

<details>
<summary><b>연결하면 바뀌는 것</b></summary>

`~/.claude/settings.json`에 훅 4개(`PreToolUse`, `Stop`, `UserPromptSubmit`, `PostToolUse`)를 넣습니다. 먼저 바뀔 파일을 보여 주고 `.bak` 사본을 남기며, 다른 훅은 그대로 둡니다. 훅이 일부만 있으면 패널에 연결된 훅 개수가 나옵니다.

다른 폴더의 Ask Me가 이미 연결돼 있으면 연결이 이 폴더로 바뀝니다. 해제하면 원래대로 돌아갑니다.

Ask Me는 다른 에이전트의 질문을 내 컴퓨터의 Orca 기록과 알림에서 읽기만 합니다. **팝업에서 OpenCode 질문에 답하기**를 켜면 `~/.config/opencode/plugins`에 `ask-me.js` 파일 하나를 넣습니다. 끄면 그 파일을 지웁니다.

팝업 파일은 `~/.ask-popup-orca/app`에 복사됩니다. 그래서 플러그인을 업데이트해도 훅이 계속 동작합니다.

Windows에서는 팝업이 WebView2 런타임을 쓰고, 없으면 단순한 창으로 대신 뜹니다. 단순한 창에서는 접기와 `Esc`를 쓸 수 없습니다. macOS에서는 WebKit을, Linux에서는 GTK와 WebKitGTK를 씁니다.

</details>

<details>
<summary><b>제거</b></summary>

1. 패널에서 **설정**을 열고 **Claude Code 연결 해제**를 누른 다음 **해제하기**를 누릅니다. 훅 4개가 빠집니다. **팝업에서 OpenCode 질문에 답하기**를 켰다면 그것도 끕니다.
2. Orca 설정 → 플러그인에서 Ask Me를 제거합니다.
3. `~/.ask-popup-orca` 폴더를 지웁니다.

플러그인을 먼저 지웠다면 Windows에서는 PowerShell에서 아래 명령을 실행합니다.

```powershell
python "$env:USERPROFILE\.ask-popup-orca\app\manage_hooks.py" uninstall
```

macOS와 Linux에서는 이 명령을 실행합니다.

```sh
python3 ~/.ask-popup-orca/app/manage_hooks.py uninstall
```

</details>

<details>
<summary><b>잘 안 될 때</b></summary>

- **팝업이 안 뜨나요?** 패널에 **연결** 버튼이 없고(연결됐다는 뜻입니다) **팝업 켜짐**인지 확인한 다음 Claude Code 채팅을 새로 시작합니다.
- **같은 문구의 질문이 두 개인가요?** 이때는 팝업 대신 Claude Code가 직접 묻습니다.
- **OpenCode 질문이 보이기만 하나요?** OpenCode가 2.5 이상인지 확인하고, **팝업에서 OpenCode 질문에 답하기**를 켠 다음 OpenCode를 다시 엽니다. Orca 밖 터미널에서 실행 중인 OpenCode는 이 설정을 켜야 팝업이 뜹니다.
- **OpenCode에 답했는데 Orca 채팅에 'Cancelled'라고 나오나요?** 답은 제대로 전달됐습니다. OpenCode가 답을 받으면서 Orca의 질문 칸이 닫혔다는 표시입니다.
- **플러그인을 껐는데도 팝업이 뜨나요?** 플러그인을 끈 뒤 몇 초 안에 Orca까지 끄면 그럴 수 있습니다. Orca를 다시 켜면 팝업이 멈춥니다.
- **Windows에서 RivaTuner Statistics Server(RTSS)를 쓰나요?** RTSS의 화면 표시 기능 때문에 팝업이 뜬 지 몇 초 만에 꺼지고, 대신 단순한 창이 뜰 수 있습니다. RTSS에서 **Add**를 누르고 `C:\Program Files (x86)\Microsoft\EdgeWebView\Application\<버전>`에 있는 `msedgewebview2.exe`를 고른 다음, **Application detection level**을 **None**으로 바꿉니다. WebView2를 쓰는 다른 앱 창에도 RTSS 표시가 나오지 않습니다. 게임에는 영향이 없습니다.
- 기록은 임시 폴더에 있는 `claude_ask_popup.log` 파일에 남습니다(Windows는 `%TEMP%`, macOS는 `$TMPDIR`, Linux는 `/tmp`).

</details>

## 다른 Orca 플러그인

- [CoT](https://github.com/impinethanku/cot-for-orca): 에이전트의 생각을 채팅 옆에 펼쳐 둡니다
- [Speak to Me](https://github.com/impinethanku/speak-to-me-for-orca): 새 답을 소리 내어 읽어 줍니다

## 의견

버그를 찾았거나 제안이 있으면 [이슈](https://github.com/impinethanku/ask-me-for-orca/issues)를 남겨 주세요.

## 라이선스

© 2026 impinethanku. [MIT License](LICENSE)

Microsoft WebView2를 쓰고 Geist 글꼴이 들어 있습니다. 두 가지 라이선스 내용은 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)에 있습니다.

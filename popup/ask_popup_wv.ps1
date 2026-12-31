param([string]$SpecPath, [string]$OutPath, [switch]$Check)
# ask_popup.py가 부르는 창(WebView2판). 창 전체가 spec.page(HTML 한 장)이고, 이 스크립트는 테두리 없는 창과 답 전달만 맡는다.
# WebView2를 못 띄우면 exit 3 → ask_popup.py가 예전 창(ask_popup_ui.ps1)으로 다시 띄운다.

. (Join-Path $PSScriptRoot 'ask_popup_log.ps1')
function Log($m) { Write-PopupLog "wv " $m }

$WVDIR = Join-Path $PSScriptRoot "wv2"
try {
  foreach ($name in 'Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll') {
    if (-not (Test-Path -LiteralPath (Join-Path $WVDIR $name) -PathType Leaf)) { throw "Missing wv2/$name" }
  }
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  Add-Type -Path (Join-Path $WVDIR "Microsoft.Web.WebView2.Core.dll") -ErrorAction Stop
  Add-Type -Path (Join-Path $WVDIR "Microsoft.Web.WebView2.WinForms.dll") -ErrorAction Stop
  if ($Check) {
    [Microsoft.Web.WebView2.Core.CoreWebView2Environment]::SetLoaderDllFolderPath($WVDIR)
    $version = [Microsoft.Web.WebView2.Core.CoreWebView2Environment]::GetAvailableBrowserVersionString()
    if (-not $version) { throw "WebView2 runtime unavailable" }
    Write-Output "WebView2 available ($version)."
    exit 0
  }
} catch {
  if ($Check) { Write-Output "WebView2 unavailable ($($_.Exception.Message)). Ask Me will use Windows Forms." }
  else { Log "load error: $_" }
  exit 3
}

[System.Windows.Forms.Application]::SetUnhandledExceptionMode([System.Windows.Forms.UnhandledExceptionMode]::CatchException)
[System.Windows.Forms.Application]::add_ThreadException({ param($o, $ev) Log "unhandled: $($ev.Exception.Message)" })
[AppDomain]::CurrentDomain.add_UnhandledException({ param($o, $ev) Log "unhandled(domain): $($ev.ExceptionObject)" })

Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing @"
using System;
using System.Windows.Forms;
using System.Runtime.InteropServices;
public class QuietForm : Form {
  [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int i);
  [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr h, int i, int v);
  [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr h, int a, ref int v, int s);
  bool quiet = true;
  public int MouseActivateSeen = 0;
  public bool Quiet { get { return quiet; } }
  public event EventHandler Woke;
  protected override bool ShowWithoutActivation { get { return true; } }
  protected override CreateParams CreateParams {
    get { CreateParams p = base.CreateParams; p.ExStyle |= 0x8 | 0x08000000; return p; }
  }
  protected override void OnHandleCreated(EventArgs e) {
    base.OnHandleCreated(e);
    try { int round = 2; DwmSetWindowAttribute(Handle, 33, ref round, 4); } catch {}   // 둥근 모서리 (Win11)
    try { int dark = 1; DwmSetWindowAttribute(Handle, 20, ref dark, 4); } catch {}
  }
  // 처음 누르기 전에는 포커스를 뺏지 않는다(WS_EX_NOACTIVATE). 누르면 이 스타일을 뗀다.
  public void Wake() {
    if (!quiet) return;
    quiet = false;
    SetWindowLong(Handle, -20, GetWindowLong(Handle, -20) & ~0x08000000);
    if (Woke != null) Woke(this, EventArgs.Empty);
  }
  public bool HasNoActivate { get { return (GetWindowLong(Handle, -20) & 0x08000000) != 0; } }
  protected override void WndProc(ref Message m) {
    if (m.Msg == 0x21) {   // WM_MOUSEACTIVATE. WebView2 본문(다른 프로세스 창)을 누를 때는 여기로 오지 않는다(시험으로 확인). 그 경우는 웹 페이지가 "focus"를 보낸다.
      MouseActivateSeen++;
      if (quiet) { Wake(); m.Result = new IntPtr(1); return; }
    }
    base.WndProc(ref m);
  }
}
public class W32 {
  [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr v);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool FlashWindow(IntPtr h, bool i);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int cx, int cy, uint f);
  [DllImport("user32.dll")] static extern bool ReleaseCapture();
  [DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, int m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] static extern bool AllowSetForegroundWindow(int pid);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] static extern bool AttachThreadInput(uint a, uint b, bool f);
  [StructLayout(LayoutKind.Sequential)] struct LII { public uint cbSize; public uint dwTime; }
  [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LII p);
  public static double IdleSec() {
    LII l = new LII(); l.cbSize = (uint)Marshal.SizeOf(l);
    if (!GetLastInputInfo(ref l)) return 0;
    return unchecked((uint)Environment.TickCount - l.dwTime) / 1000.0;
  }
  public static void KeepTop(IntPtr h) { SetWindowPos(h, new IntPtr(-1), 0, 0, 0, 0, 0x0013); }
  public static void Drag(IntPtr h) { ReleaseCapture(); SendMessage(h, 0xA1, new IntPtr(2), IntPtr.Zero); }
  // 창을 맨 앞(키보드 받는 창)으로. Windows 전경 잠금 때문에 SetForegroundWindow만으로는 거부될 수 있어
  // 1) 그냥 2) 지금 맨 앞 창의 입력 큐에 붙어서(AttachThreadInput) 순서로 해 보고, 안 되면 그대로 둔다. 키를 누른 척하지 않는다.
  public static string ForceForeground(IntPtr h) {
    if (h == IntPtr.Zero) return "no-window";
    if (IsIconic(h)) ShowWindow(h, 9);
    if (GetForegroundWindow() == h) return "already";
    if (SetForegroundWindow(h) && GetForegroundWindow() == h) return "ok";
    uint pid;
    uint fgT = GetWindowThreadProcessId(GetForegroundWindow(), out pid);
    uint me = GetCurrentThreadId();
    bool att = fgT != 0 && fgT != me && AttachThreadInput(me, fgT, true);
    try { BringWindowToTop(h); SetForegroundWindow(h); }
    finally { if (att) AttachThreadInput(me, fgT, false); }
    return GetForegroundWindow() == h ? "attach" : "denied";
  }
  public static string RaiseApp(string name) {
    if (String.IsNullOrEmpty(name)) return "off";
    foreach (var p in System.Diagnostics.Process.GetProcessesByName(name)) {
      IntPtr h = p.MainWindowHandle;
      if (h == IntPtr.Zero) continue;
      AllowSetForegroundWindow(p.Id);
      return ForceForeground(h);
    }
    return "no-window";
  }
  // 시험용: 창 아래 자식 창 목록(클래스, 프로세스)과 키보드 포커스가 있는 창
  delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr p, EnumProc f, IntPtr l);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, System.Text.StringBuilder s, int n);
  [StructLayout(LayoutKind.Sequential)] struct RECT { public int l, t, r, b; }
  [StructLayout(LayoutKind.Sequential)] struct GTI { public uint cbSize, flags; public IntPtr active, focus, capture, menu, move, caret; public RECT rc; }
  [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(uint t, ref GTI g);
  public static string Cls(IntPtr h) { var sb = new System.Text.StringBuilder(128); GetClassName(h, sb, 128); return sb.ToString(); }
  public static uint Pid(IntPtr h) { uint p; GetWindowThreadProcessId(h, out p); return p; }
  public static System.Collections.Generic.List<IntPtr> Children(IntPtr parent) {
    var l = new System.Collections.Generic.List<IntPtr>();
    EnumChildWindows(parent, (x, y) => { l.Add(x); return true; }, IntPtr.Zero);
    return l;
  }
  public static IntPtr FocusOf(IntPtr h) {
    uint pid; uint t = GetWindowThreadProcessId(h, out pid);
    GTI g = new GTI(); g.cbSize = (uint)Marshal.SizeOf(g);
    return GetGUIThreadInfo(t, ref g) ? g.focus : IntPtr.Zero;
  }
}
"@
$spec = [IO.File]::ReadAllText($SpecPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
$L = $spec.labels
$test = $spec._test
# Test only: scale renders the window as on a display at that scale (the process stays at 96 DPI and the page is zoomed).
if (-not ($test -and $test.scale)) {
  try { [void][W32]::SetProcessDpiAwarenessContext([IntPtr]::new(-4)) } catch { [void][W32]::SetProcessDPIAware() }
}
[System.Windows.Forms.Application]::EnableVisualStyles()
$g = [System.Drawing.Graphics]::FromHwnd([IntPtr]::Zero); $S = $g.DpiX / 96.0; $g.Dispose()
if ($test -and $test.scale) { $S = [double]$test.scale }
function px([double]$n) { [int]($n * $S) }
$BG = [System.Drawing.Color]::FromArgb(28, 28, 30)

$form = New-Object QuietForm
$form.Text = $spec.title
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None
$form.BackColor = $BG
$form.ShowInTaskbar = -not $test
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
$form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
$SET = $spec.mode -eq "settings"
$form.Size = New-Object System.Drawing.Size((px $(if ($SET) { 640 } else { 600 })), (px 360))
$form.Location = New-Object System.Drawing.Point(-20000, -20000)   # 크기가 정해지면 제자리로 옮긴다

$wv = New-Object Microsoft.Web.WebView2.WinForms.WebView2
$wv.Dock = [System.Windows.Forms.DockStyle]::Fill
$wv.DefaultBackgroundColor = $BG
$cp = New-Object Microsoft.Web.WebView2.WinForms.CoreWebView2CreationProperties
# 설정 창은 질문 팝업과 다른 프로필을 써서, 설정 창 쪽 브라우저 문제가 열린 질문 팝업까지 닫지 않게 한다
$cp.UserDataFolder = if ($test -and $test.userDataFolder) { [string]$test.userDataFolder } else { Join-Path $env:TEMP $(if ($SET) { "claude_ask_wv2_settings" } else { "claude_ask_wv2" }) }
$wv.CreationProperties = $cp
$form.Controls.Add($wv)

$script:result = $null
$script:failed = $false
$script:pageOk = $false   # 페이지가 실제로 그려졌는지(size 메시지 또는 NavigationCompleted 성공). 아니면 까만 창 → 예전 창으로
$script:why = ""
$script:placed = $false
$ATTDIR = if ($spec.attach_dir) { [string]$spec.attach_dir } else { Join-Path $env:TEMP "claude_ask_attachments" }
$PLACE = if ($test) { [string]$test.place } else { [string]$spec.place }
if ($PLACE -and -not $SET) { . (Join-Path $PSScriptRoot 'ask_popup_place.ps1') }

function Open-Target([string]$t) {
  try {
    $t = $t.Trim()
    if ($t -match '^https?://') { Start-Process -FilePath $t; Log "open url"; return }
    if ($t -match '^file:///?(.+)$') { $t = [Uri]::UnescapeDataString($Matches[1]) }
    if ($t -notmatch '^[A-Za-z]:[\\/]') { return }
    $p = $t.Replace('/', '\')
    if (-not (Test-Path -LiteralPath $p)) { $p = $p -replace ':\d+(:\d+)?$', '' }   # 경로:줄번호
    if (Test-Path -LiteralPath $p -PathType Container) { Start-Process explorer.exe -ArgumentList "`"$p`""; Log "open dir"; return }
    if (Test-Path -LiteralPath $p -PathType Leaf) {
      $ext = [IO.Path]::GetExtension($p).ToLower()
      if ($ext -in '.png','.jpg','.jpeg','.gif','.webp','.bmp','.pdf','.html','.htm','.txt','.md','.log','.csv','.json') { Start-Process -FilePath $p; Log "open file $ext" }
      else { Start-Process explorer.exe -ArgumentList "/select,`"$p`""; Log "select file $ext" }
      return
    }
    Log "open: not found"
  } catch { Log ("open failed: {0}" -f $_.Exception.Message) }
}

$script:folded = $false
function Set-Fold([bool]$on) {
  # A folded icon takes a slot too. Unfolding looks for a free slot, then falls back to the bottom right.
  if (-not $spec.fold -or $script:folded -eq $on) { return }
  $script:folded = $on
  $wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
  $top = $wa.Top + (px 16); $bottom = $wa.Bottom - (px 16); $gap = px 8
  if ($test -and $test.workh) { $top = 0; $bottom = [int]$test.workh }
  if ($on) {
    $side = px 52
    $script:openBounds = $form.Bounds
    $script:moved = $script:placed -and $form.Location -ne $script:spot   # dragged by hand: unfold back there
    $slotTop = $bottom - $side
    if ($PLACE) {
      $slot = Reserve-PopupPlace -Path $PLACE -Height $side -Top $top -Bottom $bottom -Gap $gap -TestMode:([bool]$test) -Fold
      if (-not $slot) { $slot = Reserve-PopupPlace -Path $PLACE -Height $side -Top $top -Bottom $bottom -Gap $gap -TestMode:([bool]$test) -Fold -ForceBottom }
      $slotTop = $slot.Top
    }
    $slotIndex = [Math]::Max(0, [int][Math]::Floor(($bottom - $slotTop - $side) / ($side + $gap)))
    [IO.File]::WriteAllText([string]$spec.fold, "$slotIndex")
    $form.Size = New-Object System.Drawing.Size($side, $side)
    if (-not $test) { $form.Location = New-Object System.Drawing.Point(($wa.Right - $side - (px 16)), $slotTop); [W32]::KeepTop($form.Handle) }
  } else {
    Remove-Item -LiteralPath $spec.fold -Force -ErrorAction SilentlyContinue
    $form.Bounds = $script:openBounds
    $slotTop = $bottom - $form.Height
    if ($PLACE) {
      $slot = Reserve-PopupPlace -Path $PLACE -Height $form.Height -Top $top -Bottom $bottom -Gap $gap -TestMode:([bool]$test)
      if (-not $slot) { $slot = Reserve-PopupPlace -Path $PLACE -Height $form.Height -Top $top -Bottom $bottom -Gap $gap -TestMode:([bool]$test) -ForceBottom }
      $slotTop = $slot.Top
    }
    $script:placed = $true
    if (-not $test -and -not $script:moved) { $form.Location = New-Object System.Drawing.Point(($wa.Right - $form.Width - (px 16)), $slotTop); $script:spot = $form.Location }
    if (-not $test) { [W32]::KeepTop($form.Handle) }
  }
  $wv.CoreWebView2.PostWebMessageAsString((@{ type = "folded"; on = $on } | ConvertTo-Json -Compress))
  Log ("folded={0}" -f $on)
}

function Place([int]$h) {
  if ($script:folded) { return }
  $wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
  $maxH = [int]($wa.Height * 0.85)
  if ($test -and $test.workh) { $maxH = [int]([double]$test.workh * 0.85) }
  if ($h -gt $maxH) { $h = $maxH }
  if ($h -lt (px 160)) { $h = px 160 }
  $top = $wa.Top + (px 16); $bottom = $wa.Bottom - (px 16); $gap = px 8
  if ($test -and $test.workh) { $top = 0; $bottom = [int]$test.workh }
  $slotTop = $bottom - $h
  if ($PLACE -and -not $SET) {
    # Reserve-PopupPlace uses Get-PopupTop under the shared placement lock.
    $slot = Reserve-PopupPlace -Path $PLACE -Height $h -Top $top -Bottom $bottom -Gap $gap -TestMode:([bool]$test) -Resize:$script:placed
    if (-not $slot) {
      if ($spec.fold) { $form.Height = $h; Set-Fold $true; return }
      $slot = Reserve-PopupPlace -Path $PLACE -Height $h -Top $top -Bottom $bottom -Gap $gap -TestMode:([bool]$test) -ForceBottom
    }
    $slotTop = $slot.Top; $h = $slot.Height
  }
  $form.Height = $h
  if ($test) { $form.Location = New-Object System.Drawing.Point(-20000, -20000); $script:placed = $true; return }
  if ($SET) {
    # 설정 창은 사용자가 직접 연 창이라 가운데에 띄우고 바로 키보드를 받는다
    if (-not $script:placed) {
      $script:placed = $true
      $form.Location = New-Object System.Drawing.Point(($wa.Left + [int](($wa.Width - $form.Width) / 2)), ($wa.Top + [int](($wa.Height - $form.Height) / 2)))
      Focus-Page "open"
    }
    return
  }
  $form.Location = New-Object System.Drawing.Point(($wa.Right - $form.Width - (px 16)), $slotTop)
  $script:spot = $form.Location
  if (-not $script:placed) {
    $script:placed = $true
    [W32]::KeepTop($form.Handle)
    [void][W32]::FlashWindow($form.Handle, $true)
  }
}

function Save-Images($imgs, [string]$dir) {
  # All of them or none: throws after removing the ones already written.
  $paths = @()
  if (-not $imgs) { return $paths }
  try {
    [void](New-Item -ItemType Directory -Force -Path $dir -ErrorAction Stop)
    foreach ($d in $imgs) {
      $m = [regex]::Match([string]$d, '^data:image/(png|jpeg|jpg|gif|bmp|webp);base64,(.+)$')
      if (-not $m.Success) { throw "unsupported image format" }
      $ext = $m.Groups[1].Value; if ($ext -eq "jpeg") { $ext = "jpg" }
      $base = Join-Path $dir ("{0:yyyyMMdd_HHmmss_fff}" -f (Get-Date))
      $p = "$base.$ext"; $k = 1
      while (Test-Path -LiteralPath $p) { $p = "${base}_$k.$ext"; $k++ }
      $bytes = [Convert]::FromBase64String($m.Groups[2].Value)
      $paths += $p
      [IO.File]::WriteAllBytes($p, $bytes)
    }
  } catch {
    foreach ($p in $paths) { Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue }
    throw
  }
  $paths
}

function Save-Draft {
  # The time ran out with an unsent answer: keep it where pasted images go (else in TEMP).
  if (-not $script:draft -or -not $script:draft.has) { return "" }
  $asked = if ($spec.mode -eq "questions") { @($spec.questions | ForEach-Object { $_.question }) -join "`n" } else { [string]$spec.text }
  foreach ($dir in @([string]$spec.draft_dir, $env:TEMP) | Where-Object { $_ }) {
    try {
      $images = if ($null -ne $script:restoreImages) { @($script:restoreImages) } else { @(Save-Images $script:draftImages $dir) }
      [void](New-Item -ItemType Directory -Force -Path $dir -ErrorAction Stop)
      $p = Join-Path $dir ("draft_{0:yyyyMMdd_HHmmss_fff}.txt" -f (Get-Date))
      $body = "$($spec.who)`r`n`r`n$asked`r`n`r`n---`r`n$($script:draft.text)`r`n"
      if ($images.Count) { $body += "`r`n" + [string]$L.attachment + " " + ($images -join ", ") + "`r`n" }
      [IO.File]::WriteAllText($p, $body, (New-Object Text.UTF8Encoding($true)))
      Log "draft saved"
      return $p
    } catch { Log "draft save error: $_" }
  }
  ""
}

function Save-Restore {
  if (-not $spec.restore -or -not $script:draft -or -not $script:draft.has) { return }
  $script:restoreImages = @()
  try { $script:restoreImages = @(Save-Images $script:draftImages $ATTDIR) } catch { Log "restore images error: $_" }
  try {
    $body = @{ text = [string]$script:draft.text; fields = @($script:draft.fields); images = @($script:restoreImages) }
    [IO.File]::WriteAllText([string]$spec.restore, ($body | ConvertTo-Json -Depth 6 -Compress), (New-Object Text.UTF8Encoding($false)))
  } catch { Log "restore error: $_" }
}

function Send-Answer($msg) {
  $paths = @(Save-Images $msg.images $ATTDIR)
  $att = ""
  if ($paths.Count -gt 0) { $att = ([string]$L.attachment + " ") + ($paths -join ", ") }
  if ($msg.answers) {
    $ans = [ordered]@{}
    foreach ($pr in $msg.answers.PSObject.Properties) { $ans[$pr.Name] = [string]$pr.Value }
    if ($att) { $k0 = @($ans.Keys)[0]; $ans[$k0] = $ans[$k0] + " (" + $att + ")" }
    $result = @{ answers = $ans }
    if ($msg.picked) { $result.picked = $msg.picked }
  } else {
    $txt = [string]$msg.answer
    if ($att) { $txt = if ($txt) { "$txt`r`n`r`n$att" } else { $att } }
    $result = @{ answer = $txt }
  }
  try { Write-Result $result } catch {
    foreach ($p in $paths) { Remove-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue }
    throw
  }
  $script:result = $result
}

function Write-Result($result) {
  [IO.File]::WriteAllText($OutPath, ($result | ConvertTo-Json -Depth 5 -Compress), (New-Object Text.UTF8Encoding($false)))
}

function Get-Controller {
  # WinForms WebView2 컨트롤은 컨트롤러를 공개하지 않아서 리플렉션으로 꺼낸다.
  try {
    $bf = [Reflection.BindingFlags]'NonPublic,Public,Instance'
    $pr = $wv.GetType().GetProperty("CoreWebView2Controller", $bf)
    if ($pr) { return $pr.GetValue($wv) }
    $fd = $wv.GetType().GetFields($bf) | Where-Object { $_.FieldType.Name -eq "CoreWebView2Controller" } | Select-Object -First 1
    if ($fd) { return $fd.GetValue($wv) }
  } catch { Log "controller error: $_" }
  $null
}

function Focus-Page([string]$why) {
  # 본문을 눌렀는데 창이 키보드를 받지 못하는 상태일 때: NOACTIVATE를 떼고, 창을 맨 앞으로, WebView2에 포커스를 넘긴다.
  try {
    if ($test -and $test.nofix) { return }
    $form.Wake()
    if (-not $test -and [W32]::GetForegroundWindow() -eq $form.Handle -and $wv.ContainsFocus) { return }
    if (-not $test) {
      if ([W32]::GetForegroundWindow() -ne $form.Handle) { Log ("focus({0}) foreground: {1}" -f $why, [W32]::ForceForeground($form.Handle)) }
      $form.Activate()
    }
    [void]$wv.Focus()
    $ctl = Get-Controller
    if ($ctl) { $ctl.MoveFocus([Microsoft.Web.WebView2.Core.CoreWebView2MoveFocusReason]::Programmatic) }
    if ($test) { Log ("t focus({0}): controller={1}" -f $why, [bool]$ctl) }
  } catch { Log "focus error: $_" }
}

function Run-Steps($steps) {
  # 시험용: 비동기 작업(스크립트 실행, DevTools 입력)을 차례로. 각 단계는 Task나 $null을 돌려주고, 끝난 결과는 $script:last에 담긴다.
  $tm = New-Object System.Windows.Forms.Timer
  $tm.Interval = 150
  $tm.Tag = @{ steps = $steps; i = 0; task = $null; n = 0 }
  $tm.Add_Tick({
    param($t, $e)
    try {
      $st = $t.Tag
      if ($st.task) {
        $st.n++
        if (-not $st.task.IsCompleted -and $st.n -lt 60) { return }
        $script:last = if ($st.task.IsCompleted -and -not $st.task.IsFaulted) { $st.task.Result } else { "timeout/fault" }
        $st.task = $null
      }
      if ($st.i -ge $st.steps.Count) { $t.Stop(); return }
      $fn = $st.steps[$st.i]; $st.i++; $st.n = 0
      $st.task = & $fn
    } catch { Log "step error: $_"; $t.Stop(); $form.Close() }
  })
  $tm.Start()
}

function Test-Focus {
  $script:c = $wv.CoreWebView2
  $script:js = 'JSON.stringify({act:(document.activeElement||{}).tagName, has:document.hasFocus(), val:(document.querySelector("textarea")||{}).value})'
  Run-Steps @(
    { $me = [Diagnostics.Process]::GetCurrentProcess().Id
      $kids = [W32]::Children($form.Handle)
      foreach ($k in $kids) { $pp = [W32]::Pid($k); Log ("t child {0} {1} pid={2}" -f $k, [W32]::Cls($k), $(if ($pp -eq $me) { "self" } else { "other($pp " + (Get-Process -Id $pp).ProcessName + ")" })) }
      $script:browserKid = $kids | Where-Object { [W32]::Cls($_) -eq "Chrome_RenderWidgetHostHWND" } | Select-Object -First 1
      $before = $form.MouseActivateSeen
      $r = [W32]::SendMessage($script:browserKid, 0x21, $form.Handle, [IntPtr](0x02010001))
      Log ("t WM_MOUSEACTIVATE to webview child ret={0} formSaw={1} noActivate={2}" -f $r, ($form.MouseActivateSeen - $before), $form.HasNoActivate)
      $script:c.ExecuteScriptAsync('(function(){var r=document.querySelector("textarea").getBoundingClientRect();return JSON.stringify({x:r.left+r.width/2,y:r.top+r.height/2});})()') }
    { $pt = ($script:last | ConvertFrom-Json) | ConvertFrom-Json
      $script:pt = $pt
      $script:c.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent", (@{ type = "mousePressed"; x = $pt.x; y = $pt.y; button = "left"; clickCount = 1 } | ConvertTo-Json -Compress)) }
    { $pt = $script:pt; $script:c.CallDevToolsProtocolMethodAsync("Input.dispatchMouseEvent", (@{ type = "mouseReleased"; x = $pt.x; y = $pt.y; button = "left"; clickCount = 1 } | ConvertTo-Json -Compress)) }
    { $null }
    { $null }
    { $null }
    { $script:c.ExecuteScriptAsync($script:js) }
    { $f = [W32]::FocusOf($form.Handle)
      Log ("t after click: page={0} noActivate={1} formIsForeground={2} focusHwnd={3} {4}" -f $script:last, $form.HasNoActivate, ([W32]::GetForegroundWindow() -eq $form.Handle), $f, $(if ($f -ne [IntPtr]::Zero) { [W32]::Cls($f) } else { "-" }))
      $script:c.CallDevToolsProtocolMethodAsync("Input.insertText", '{"text":"가나다"}') }
    { $script:c.CallDevToolsProtocolMethodAsync("Input.dispatchKeyEvent", '{"type":"keyDown","key":"a","code":"KeyA","text":"a","windowsVirtualKeyCode":65}') }
    { $script:c.CallDevToolsProtocolMethodAsync("Input.dispatchKeyEvent", '{"type":"keyUp","key":"a","code":"KeyA","windowsVirtualKeyCode":65}') }
    { $script:c.ExecuteScriptAsync($script:js) }
    { Log ("t after typing: page={0}" -f $script:last); $script:why = "test-focus"; $form.Close(); $null }
  )
}

function Capture-Then([string]$png, [scriptblock]$after) {
  # 시험용: 웹 화면을 PNG로 저장한다(화면 밖 창이라도 된다). 끝날 때까지 타이머로 기다린다.
  try {
    $fs = [IO.File]::Create($png)
    $task = $wv.CoreWebView2.CapturePreviewAsync([Microsoft.Web.WebView2.Core.CoreWebView2CapturePreviewImageFormat]::Png, $fs)
    $tm = New-Object System.Windows.Forms.Timer
    $tm.Interval = 100
    $tm.Tag = @{ task = $task; fs = $fs; after = $after; n = 0 }
    $tm.Add_Tick({
      param($t, $e)
      try {
        $st = $t.Tag; $st.n++
        if ($st.task.IsCompleted -or $st.n -gt 50) {
          $t.Stop(); $st.fs.Dispose()
          Log ("capture done={0}" -f $st.task.IsCompleted)
          & $st.after
        }
      } catch { Log "capture tick error: $_" }
    })
    $tm.Start()
  } catch { Log "capture error: $_"; & $after }
}

$PAGE_URL = 'https://ask-me.invalid/page.html'
$wv.add_CoreWebView2InitializationCompleted({
  param($o, $e)
  try {
    if (-not $e.IsSuccess) { Log "init failed: $($e.InitializationException.Message)"; $script:failed = $true; $form.Close(); return }
    $c = $wv.CoreWebView2
    if ($test -and $test.scale) { $wv.ZoomFactor = $S }
    $c.Settings.AreDevToolsEnabled = $false
    $c.Settings.IsZoomControlEnabled = $false
    $c.Settings.IsStatusBarEnabled = $false
    $c.Settings.AreBrowserAcceleratorKeysEnabled = $false
    try { $c.Settings.IsNonClientRegionSupportEnabled = $true } catch {}
    $c.add_NewWindowRequested({ param($sx, $a) $a.Handled = $true })
    $c.add_NavigationStarting({ param($sx, $a) try { if ($a.Uri -match '^(https?|file):' -and $a.Uri -ne $PAGE_URL) { $a.Cancel = $true } } catch {} })
    $c.add_WebMessageReceived({
      param($sx, $a)
      try {
        $msg = $a.TryGetWebMessageAsString() | ConvertFrom-Json
        switch ($msg.type) {
          "size" { if (-not $script:pageOk) { $script:pageOk = $true; Log "page ok (size)" }; Place ([int][Math]::Ceiling([double]$msg.h * $S)) }
          "fold" { Set-Fold $true }
          "unfold" { Set-Fold $false; Focus-Page "unfold" }
          "drag" { Focus-Page "drag"; [W32]::Drag($form.Handle) }
          "focus" { Focus-Page "click" }
          "open" { Open-Target ([string]$msg.target) }
          "browse" {
            $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
            $dlg.ShowNewFolderButton = $true
            try { $start = [Environment]::ExpandEnvironmentVariables(([string]$msg.path) -replace '^~', $HOME); if (Test-Path -LiteralPath $start -PathType Container) { $dlg.SelectedPath = (Resolve-Path -LiteralPath $start).Path } } catch {}
            if ($dlg.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) {
              $wv.CoreWebView2.PostWebMessageAsString((@{ type = "folder"; field = [string]$msg.field; path = $dlg.SelectedPath } | ConvertTo-Json -Compress))
            }
            $dlg.Dispose()
          }
          "pickexe" {
            $dlg = New-Object System.Windows.Forms.OpenFileDialog
            $dlg.Filter = "exe|*.exe"
            $dlg.InitialDirectory = $env:ProgramFiles
            if ($dlg.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) {
              $wv.CoreWebView2.PostWebMessageAsString((@{ type = "exe"; field = [string]$msg.field; path = $dlg.FileName } | ConvertTo-Json -Compress))
            }
            $dlg.Dispose()
          }
          "settings" {
            $script:result = @{ settings = [string]$msg.action; values = $msg.values }
            $script:why = "settings-" + [string]$msg.action
            if ($test -and $test.shot -and -not $script:shotDone) { $script:shotDone = $true; Capture-Then $test.shot { $form.Close() } }
            else { $form.Close() }
          }
          "close" { $script:why = "close"; $script:result = @{ closed = $true }; $form.Close() }
          "draft" {
            $script:draft = @{ has = [bool]$msg.has; text = [string]$msg.text; fields = @($msg.fields) }
            if ($msg.PSObject.Properties["images"]) { $script:draftImages = @($msg.images) }
            if ($spec.typing) {
              try {
                if ($script:draft.has) { [IO.File]::WriteAllText([string]$spec.typing, "1") }
                else { [IO.File]::Delete([string]$spec.typing) }
              } catch { Log "typing error: $_" }
            }
          }
          "skip" {
            $script:why = "skip-button"
            $script:result = @{ skip = $true }
            $form.Hide()
            Log ("raise app: {0}" -f [W32]::RaiseApp([string]$spec.focus_app))
            $form.Close()
          }
          "send" {
            try { Send-Answer $msg } catch {
              # The window stays with the answer and the images, so it can be sent again.
              Log "send failed: $($_.Exception.Message)"
              $why = if ($_.Exception.InnerException) { $_.Exception.InnerException.Message } else { $_.Exception.Message }
              $wv.CoreWebView2.PostWebMessageAsString((@{ type = "save_error"; why = $why } | ConvertTo-Json -Compress))
              return
            }
            $script:why = "send"
            if ($test -and $test.shot -and -not $script:shotDone) { $script:shotDone = $true; Capture-Then $test.shot { $form.Close() } }
            else { $form.Close() }
          }
          "ready" {
            if ($test -and $test.crash) {
              $crash = New-Object System.Windows.Forms.Timer
              $crash.Interval = 800
              $crash.Add_Tick({ param($timer, $event) $timer.Stop(); try { [void]$wv.CoreWebView2.CallDevToolsProtocolMethodAsync("Page.crash", "{}") } catch { Log "crash test error: $_" } })
              $crash.Start()
            }
            if ($test -and $test.focus) { Test-Focus }
            elseif ($test -and $test.shot -and -not $test.send) { $script:shotDone = $true; Capture-Then $test.shot { $form.Close() } }
          }
        }
      } catch { Log "message error: $_" }
    })
    # 까만 창 대비: 브라우저/렌더러가 죽거나 페이지가 안 열리면 기록하고 exit 3 → ask_popup.py가 예전 창으로 다시 띄운다
    $c.add_ProcessFailed({
      param($sx, $a)
      try { Log ("process failed: kind={0} reason={1} exit={2}" -f $a.ProcessFailedKind, $a.Reason, $a.ExitCode) } catch { Log "process failed" }
      if (-not $script:result) { $script:failed = $true; $script:why = "process-failed"; $form.Close() }
    })
    $c.add_NavigationCompleted({
      param($sx, $a)
      try {
        Log ("nav done ok={0} status={1}" -f $a.IsSuccess, $a.WebErrorStatus)
        if ($a.IsSuccess) { $script:pageOk = $true }
        elseif (-not $script:result) {
          # The same page has opened when asked again, so try once more before the old window, which can't draw visuals.
          # Not once it is drawn: an answer may already be typed, and only the old window gets it back.
          if (-not $script:navRetried -and -not $script:pageOk) { $script:navRetried = $true; $navAgain.Start() }
          else { $script:failed = $true; $script:why = "nav-failed"; $form.Close() }
        }
      } catch { Log "nav handler error: $_" }
    })
    $script:pageBytes = [Text.Encoding]::UTF8.GetByteCount([string]$spec.page)
    if ($script:pageBytes -le 1500000) { $c.NavigateToString([string]$spec.page) }
    else {
      # NavigateToString refuses a page this long (pictures in a visual): serve it from its own folder instead.
      $dir = [IO.Directory]::CreateDirectory((Join-Path (Split-Path -Parent $SpecPath) 'page')).FullName
      [IO.File]::WriteAllText((Join-Path $dir 'page.html'), [string]$spec.page, (New-Object Text.UTF8Encoding($false)))
      $c.SetVirtualHostNameToFolderMapping('ask-me.invalid', $dir, [Microsoft.Web.WebView2.Core.CoreWebView2HostResourceAccessKind]::DenyCors)
      $c.Navigate($PAGE_URL)
    }
  } catch { Log "init handler error: $_"; $script:failed = $true; $form.Close() }
})

$navAgain = New-Object System.Windows.Forms.Timer
$navAgain.Interval = 300
$navAgain.Add_Tick({
  try {
    $navAgain.Stop()
    if ($script:result) { return }
    Log ("nav again: page bytes={0}" -f $script:pageBytes)
    if ($script:pageBytes -le 1500000) { $wv.CoreWebView2.NavigateToString([string]$spec.page) } else { $wv.CoreWebView2.Navigate($PAGE_URL) }
  } catch { Log "nav again error: $_"; $script:failed = $true; $script:why = "nav-failed"; $form.Close() }
})

$form.Add_Shown({
  try {
    [void][Microsoft.Web.WebView2.Core.CoreWebView2Environment]::SetLoaderDllFolderPath($WVDIR)
  } catch {}
  try { [void]$wv.EnsureCoreWebView2Async($null) } catch { Log "ensure error: $_"; $script:failed = $true; $form.Close() }
})

$watch = New-Object System.Windows.Forms.Timer
$watch.Interval = 8000   # 8초 안에 페이지가 안 그려지면 까만 창으로 보고 예전 창으로 넘긴다
$watch.Add_Tick({
  try {
    $watch.Stop()
    if (-not $script:pageOk -and -not $script:result) {
      $n = @(Get-CimInstance Win32_Process -Filter "Name='msedgewebview2.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match 'claude_ask_wv2' }).Count
      Log ("page not ready after 8s (wv2 procs={0}) → fallback" -f $n)
      $script:failed = $true; $script:why = "not-ready"; $form.Close()
    }
  } catch { Log "watch error: $_" }
})
$watch.Start()

if ($spec.unfold) {
  # Orca 플러그인이 펼치라고 하면 <세션>.open 파일이 생긴다
  $poke = New-Object System.Windows.Forms.Timer
  $poke.Interval = 300
  $poke.Add_Tick({
    try {
      if (-not [IO.File]::Exists($spec.unfold)) { return }
      [IO.File]::Delete($spec.unfold)
      Set-Fold $false
      if (-not $test) { [W32]::KeepTop($form.Handle) }
      Focus-Page "plugin"
    } catch { Log "unfold error: $_" }
  })
  $poke.Start()
}

$away = New-Object System.Windows.Forms.Timer
$away.Interval = 2000
$away.Add_Tick({
  if ($spec.owner_event) {
    try {
      $owner = [Threading.EventWaitHandle]::OpenExisting([string]$spec.owner_event)
      $owner.Dispose()
    } catch [Threading.WaitHandleCannotBeOpenedException] {
      $script:why = "hook-exited"; $form.Close(); return
    }
  }
  try {
    if ($spec.away_sec -and -not ($script:draft -and $script:draft.has) -and [W32]::IdleSec() -gt [double]$spec.away_sec) {
      $script:why = "away"; $script:result = @{ away = $true }; $form.Close()
    }
  } catch { Log "away error: $_" }
})
$away.Start()
$end = New-Object System.Windows.Forms.Timer
$end.Interval = [int]$spec.wait_sec * 1000
$end.Add_Tick({ try { $script:why = "timeout"; $form.Close() } catch { Log "timeout error: $_" } })
$end.Start()
if ($spec.board_draft) {
  $board = New-Object System.Windows.Forms.Timer
  $board.Interval = 100
  $board.Add_Tick({
    if (-not [IO.File]::Exists([string]$spec.board_draft)) { return }
    $board.Stop()
    $script:why = "board"
    $script:result = @{ draft = [string](Save-Draft) }
    $form.Close()
  })
  $board.Start()
}

$form.Add_FormClosing({ param($o, $c)
  # Closed without the person's say (time ran out, the hook died, the page crashed): keep the draft.
  try {
    if (-not $script:result) {
      if ($script:why -eq "timeout") { $script:result = @{ timeout = $true; draft = [string](Save-Draft) } }
      elseif ($script:failed) { Save-Restore; [void](Save-Draft) }
      elseif ($script:why -eq "hook-exited") { $script:result = @{ draft = [string](Save-Draft) } }
      elseif (-not $script:why -and -not $script:failed) { $script:result = @{ closed = $true } }   # Alt+F4 and the like
    }
  } catch { Log "closing error: $_" }
  Log ("closing why={0} result={1}" -f $script:why, [bool]$script:result)
})
$form.Add_FormClosed({ try { if ($PLACE) { Clear-PopupPlace $PLACE }; [System.Windows.Forms.Application]::ExitThread() } catch {} })
Log "shown mode=$($spec.mode)"
trap { Log "error: $_"; continue }
$form.Show()
[System.Windows.Forms.Application]::Run()

if ($script:result -and $script:why -ne "send") { Write-Result $script:result }
if ($script:failed) { exit 3 }

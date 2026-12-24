param([string]$SpecPath, [string]$OutPath)
# ask_popup.py가 부르는 창. spec(JSON)을 읽어 띄우고, 답을 OutPath에 JSON으로 쓴다.

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -ReferencedAssemblies System.Windows.Forms, System.Drawing @"
using System;
using System.Windows.Forms;
using System.Runtime.InteropServices;
public class QuietForm : Form {
  [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int i);
  [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr h, int i, int v);
  [DllImport("shell32.dll")] static extern void DragAcceptFiles(IntPtr h, bool a);
  [DllImport("shell32.dll", CharSet = CharSet.Unicode)] static extern uint DragQueryFile(IntPtr d, uint i, System.Text.StringBuilder f, uint n);
  [DllImport("shell32.dll")] static extern void DragFinish(IntPtr d);
  [DllImport("user32.dll")] static extern bool ChangeWindowMessageFilterEx(IntPtr h, uint m, uint a, IntPtr p);
  public event EventHandler<DropArgs> FilesDropped;
  bool quiet = true;
  public void Wake() { if (!quiet) return; quiet = false; SetWindowLong(Handle, -20, GetWindowLong(Handle, -20) & ~0x08000000); }
  protected override void OnHandleCreated(EventArgs e) {
    base.OnHandleCreated(e);
    // 관리자 권한 창에도 일반 탐색기에서 끌어다 놓을 수 있게 WM_DROPFILES를 허용한다
    foreach (uint msg in new uint[] { 0x233, 0x4A, 0x49 }) { try { ChangeWindowMessageFilterEx(Handle, msg, 1, IntPtr.Zero); } catch {} }
    DragAcceptFiles(Handle, true);
  }
  protected override bool ShowWithoutActivation { get { return true; } }
  protected override CreateParams CreateParams {
    get { CreateParams p = base.CreateParams; p.ExStyle |= 0x8 | 0x40000 | 0x08000000; return p; }
  }
  protected override void WndProc(ref Message m) {
    if (m.Msg == 0x233) {
      uint n = DragQueryFile(m.WParam, 0xFFFFFFFF, null, 0);
      string[] files = new string[n];
      for (uint i = 0; i < n; i++) {
        var sb = new System.Text.StringBuilder(1024);
        DragQueryFile(m.WParam, i, sb, 1024);
        files[i] = sb.ToString();
      }
      DragFinish(m.WParam);
      if (FilesDropped != null) FilesDropped(this, new DropArgs { Files = files });
      return;
    }
    if (m.Msg == 0x21 && quiet) {
      quiet = false;
      SetWindowLong(Handle, -20, GetWindowLong(Handle, -20) & ~0x08000000);
      m.Result = new IntPtr(1);
      return;
    }
    base.WndProc(ref m);
  }
}
public class DropArgs : EventArgs { public string[] Files; }
// TextBox has no padding: keep the text off the border with the edit control's own rectangle and margins.
public class PadBox : TextBox {
  [StructLayout(LayoutKind.Sequential)] struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr h, int m, IntPtr w, ref RECT r);
  [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr h, int m, IntPtr w, IntPtr l);
  public int PadX = 8, PadY = 6;
  void Apply() {
    if (!IsHandleCreated) return;
    if (Multiline) {
      RECT r = new RECT { L = PadX, T = PadY, R = ClientSize.Width - PadX, B = ClientSize.Height - PadY };
      SendMessage(Handle, 0xB3, IntPtr.Zero, ref r); // EM_SETRECT
    } else {
      SendMessage(Handle, 0xD3, new IntPtr(3), new IntPtr((PadX << 16) | PadX)); // EM_SETMARGINS left+right
    }
  }
  protected override void OnHandleCreated(EventArgs e) { base.OnHandleCreated(e); Apply(); }
  protected override void WndProc(ref Message m) { base.WndProc(ref m); if (m.Msg == 0x0005) Apply(); } // WM_SIZE resets the rectangle
  protected override void OnFontChanged(EventArgs e) { base.OnFontChanged(e); Apply(); }
}
public class W32 {
  [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr v);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern void keybd_event(byte k, byte s, uint f, UIntPtr e);
  [DllImport("user32.dll")] public static extern bool FlashWindow(IntPtr h, bool i);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr a, int x, int y, int cx, int cy, uint f);
  [StructLayout(LayoutKind.Sequential)] struct LII { public uint cbSize; public uint dwTime; }
  [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LII p);
  public static double IdleSec() {
    LII l = new LII(); l.cbSize = (uint)Marshal.SizeOf(l);
    if (!GetLastInputInfo(ref l)) return 0;
    return unchecked((uint)Environment.TickCount - l.dwTime) / 1000.0;
  }
  public static void KeepTop(IntPtr h) { SetWindowPos(h, new IntPtr(-1), 0, 0, 0, 0, 0x0013); }
  [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int c);
  [DllImport("user32.dll")] static extern bool AllowSetForegroundWindow(int pid);
  // 사용자가 방금 이 창을 눌렀으므로 앞 창을 넘겨줄 수 있다. 최소화돼 있으면 복원한다.
  public static string RaiseApp(string name) {
    if (String.IsNullOrEmpty(name)) return "off";
    foreach (var p in System.Diagnostics.Process.GetProcessesByName(name)) {
      IntPtr h = p.MainWindowHandle;
      if (h == IntPtr.Zero) continue;
      if (IsIconic(h)) ShowWindow(h, 9);
      AllowSetForegroundWindow(p.Id);
      return SetForegroundWindow(h) ? "ok" : "denied";
    }
    return "no-window";
  }
}
"@
$preSpec = [IO.File]::ReadAllText($SpecPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
# Test only: scale 1 keeps the process at 96 DPI so the window is laid out as on a 100% display.
if (-not ($preSpec._test -and $preSpec._test.scale)) {
  try { [void][W32]::SetProcessDpiAwarenessContext([IntPtr]::new(-4)) } catch { [void][W32]::SetProcessDPIAware() }
}

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
. (Join-Path $PSScriptRoot 'ask_popup_log.ps1')
function Log($m) { Write-PopupLog "ui " $m }
# 이벤트 처리 중 예외가 나도 '.NET Framework 처리되지 않은 예외' 창을 띄우지 않고 로그에만 남긴다
[System.Windows.Forms.Application]::SetUnhandledExceptionMode([System.Windows.Forms.UnhandledExceptionMode]::CatchException)
[System.Windows.Forms.Application]::add_ThreadException({ param($o, $ev) Log "unhandled: $($ev.Exception.Message)" })
[AppDomain]::CurrentDomain.add_UnhandledException({ param($o, $ev) Log "unhandled(domain): $($ev.ExceptionObject)" })
[System.Windows.Forms.Application]::EnableVisualStyles()

$spec = [IO.File]::ReadAllText($SpecPath, [Text.Encoding]::UTF8) | ConvertFrom-Json
$L = $spec.labels
$SET = $spec.mode -eq "settings"
$PLACE = if ($spec._test) { [string]$spec._test.place } else { [string]$spec.place }
if ($PLACE -and -not $SET) { . (Join-Path $PSScriptRoot 'ask_popup_place.ps1') }
$script:placed = $false

$g = [System.Drawing.Graphics]::FromHwnd([IntPtr]::Zero)
$S = $g.DpiX / 96.0
$g.Dispose()
function px([double]$n) { [int]($n * $S) }

$BG  = [System.Drawing.Color]::FromArgb(30, 30, 30)
$FG  = [System.Drawing.Color]::FromArgb(242, 242, 242)
$SUB = [System.Drawing.Color]::FromArgb(154, 154, 154)
$ACC = [System.Drawing.Color]::FromArgb(255, 210, 63)
$BOXBG = [System.Drawing.Color]::FromArgb(43, 43, 43)
$FN  = "Malgun Gothic"
foreach ($want in "Pretendard", "Pretendard Variable") {
  $probe = New-Object System.Drawing.Font($want, 10)
  if ($probe.Name -eq $want) { $FN = $want; $probe.Dispose(); break }
  $probe.Dispose()
}
# Sizes in screen pixels times the display scale, like the layout and the question text (WebBrowser gets
# font_px times $S). Point sizes here came out at 100% even on a 150% display, so the text you type was
# smaller than the question above it. 14px = ask_popup.py's font_px=14.
function New-Font([double]$cssPx, $style = [System.Drawing.FontStyle]::Regular) {
  New-Object System.Drawing.Font($FN, [single]($cssPx * $S), $style, [System.Drawing.GraphicsUnit]::Pixel)
}
$fBody = New-Font 14
$fBold = New-Font 15 ([System.Drawing.FontStyle]::Bold)
$fHead = New-Font 12.5 ([System.Drawing.FontStyle]::Bold)
$fSmall = New-Font 12.5
$W = px 560

$form = New-Object QuietForm
$form.Text = $spec.title
$form.BackColor = $BG
$form.ForeColor = $FG
$form.Font = $fBody
$form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::None
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedDialog
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.ShowInTaskbar = -not $spec._test
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
$form.AutoSize = $true
$form.AutoSizeMode = [System.Windows.Forms.AutoSizeMode]::GrowAndShrink
$form.KeyPreview = $true

$main = New-Object System.Windows.Forms.FlowLayoutPanel
$main.FlowDirection = [System.Windows.Forms.FlowDirection]::TopDown
$main.WrapContents = $false
$main.AutoSize = $true
$main.AutoSizeMode = [System.Windows.Forms.AutoSizeMode]::GrowAndShrink
$main.Margin = New-Object System.Windows.Forms.Padding(0)
$main.Location = New-Object System.Drawing.Point(0, 0)

$outer = New-Object System.Windows.Forms.FlowLayoutPanel
$outer.FlowDirection = [System.Windows.Forms.FlowDirection]::TopDown
$outer.WrapContents = $false
$outer.AutoSize = $true
$outer.AutoSizeMode = [System.Windows.Forms.AutoSizeMode]::GrowAndShrink
$outer.Padding = New-Object System.Windows.Forms.Padding((px 22), (px 18), (px 22), (px 16))
$form.Controls.Add($outer)

$scroll = New-Object System.Windows.Forms.Panel
$scroll.AutoScroll = $true
$scroll.Margin = New-Object System.Windows.Forms.Padding(0)
$scroll.Controls.Add($main)
$outer.Controls.Add($scroll)

function New-Label($text, $font, $color, $indent = 0, $top = 0) {
  $l = New-Object System.Windows.Forms.Label
  $l.Text = $text
  $l.Font = $font
  $l.ForeColor = $color
  $l.AutoSize = $true
  $l.MaximumSize = New-Object System.Drawing.Size(($W - $indent), 0)
  $l.Margin = New-Object System.Windows.Forms.Padding($indent, $top, 0, (px 2))
  $l
}
function New-Box($multi, $lines) {
  $t = New-Object PadBox
  $t.PadX = px 10
  $t.PadY = px 7
  $t.BackColor = $BOXBG
  $t.ForeColor = $FG
  $t.BorderStyle = [System.Windows.Forms.BorderStyle]::FixedSingle
  $t.Font = $fBody
  $t.Width = $W
  $t.ImeMode = [System.Windows.Forms.ImeMode]::Hangul
  if ($multi) {
    $t.Multiline = $true
    $t.ScrollBars = [System.Windows.Forms.ScrollBars]::Vertical
    $t.Height = [int]($fBody.Height * $lines + (px 10) + 2 * $t.PadY)
  }
  $t
}

$script:views = @()
function New-Html($page, $maxH, $bottom) {
  # 마크다운을 ask_popup.py(ask_md.py)가 HTML로 바꿔 넘기면 IE11 엔진 창에 그린다.
  $wb = New-Object System.Windows.Forms.WebBrowser
  $wb.Width = $W
  $wb.Height = px 24
  $wb.Margin = New-Object System.Windows.Forms.Padding(0, 0, 0, (px 2))
  $wb.ScriptErrorsSuppressed = $true
  $wb.AllowWebBrowserDrop = $false
  $wb.IsWebBrowserContextMenuEnabled = $false
  $wb.ScrollBarsEnabled = [bool]$maxH
  $wb.TabStop = $false
  $wb.Tag = @{ maxH = $maxH; bottom = $bottom; done = $false; fs = 16.0 }
  $wb.Add_DocumentCompleted({
    param($wbx, $e)
    $t = $wbx.Tag
    if ($t.done) { return }
    $t.done = $true
    try {
      # WebBrowser zooms by the display scale on some PCs and not on others: compare CSS width with the
      # control's width. Without its own zoom, scale the text here so it matches the typed text below.
      $css = $wbx.Document.Body.Parent.ClientRectangle.Width
      $zoom = if ($css -gt 0) { [Math]::Round(($wbx.ClientSize.Width / $css) * 4) / 4 } else { 1 }
      if ($zoom -lt 1) { $zoom = 1 }
      if ($zoom -lt 1.1 -and $S -gt 1.1) {
        $wbx.Document.Body.Style = "font-size:" + ($t.fs * $S).ToString("0.#", [Globalization.CultureInfo]::InvariantCulture) + "px"
        $zoom = 1
      }
      $h = $wbx.Document.Body.Parent.ScrollRectangle.Height
      $b = $wbx.Document.Body.ScrollRectangle.Height
      if ($b -gt $h) { $h = $b }
      $h = [int][Math]::Ceiling($h * $zoom) + 2
      if ($t.maxH -and $h -gt $t.maxH) { $h = $t.maxH }
      $wbx.Height = $h
      if ($t.bottom) { $wbx.Document.Window.ScrollTo(0, 1000000) }
      & $script:relayout
    } catch { Log "html size error: $_" }
  })
  $wb.Add_Navigating({ param($wbx, $e) try { if ($wbx.Tag.done) { $e.Cancel = $true } } catch { Log "navigating error: $_" } })
  # meta fs is the CSS size at 100%. Scaling for the display happens once the page is in (DocumentCompleted).
  $fsm = [regex]::Match($page, '<meta name="fs" content="([\d.]+)">')
  $fs = 16.0
  if ($fsm.Success) { $fs = [double]::Parse($fsm.Groups[1].Value, [Globalization.CultureInfo]::InvariantCulture) }
  $wb.Tag.fs = $fs
  $fsTxt = $fs.ToString("0.#", [Globalization.CultureInfo]::InvariantCulture)
  $page = $page.Replace("</head>", "<style>body{font-size:${fsTxt}px}</style></head>")
  $wb.DocumentText = $page
  $script:views += $wb
  $wb
}

$script:atts = New-Object System.Collections.ArrayList
$ATTDIR = if ($spec.attach_dir) { [string]$spec.attach_dir } else { Join-Path $env:TEMP "claude_ask_attachments" }
$att = New-Object System.Windows.Forms.FlowLayoutPanel
$att.FlowDirection = [System.Windows.Forms.FlowDirection]::LeftToRight
$att.WrapContents = $true
$att.AutoSize = $true
$att.AutoSizeMode = [System.Windows.Forms.AutoSizeMode]::GrowAndShrink
$att.MaximumSize = New-Object System.Drawing.Size($W, 0)
$att.Margin = New-Object System.Windows.Forms.Padding(0, (px 8), 0, 0)
$att.Visible = $false
$IMGEXT = @(".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")
$tip = New-Object System.Windows.Forms.ToolTip

function Add-Thumb([string]$path) {
  $cell = New-Object System.Windows.Forms.Panel
  $cell.Size = New-Object System.Drawing.Size((px 72), (px 72))
  $cell.Margin = New-Object System.Windows.Forms.Padding(0, 0, (px 8), (px 4))
  $cell.BackColor = $BOXBG
  $pic = New-Object System.Windows.Forms.PictureBox
  $pic.Dock = [System.Windows.Forms.DockStyle]::Fill
  $pic.SizeMode = [System.Windows.Forms.PictureBoxSizeMode]::Zoom
  try {
    $fs = [IO.File]::OpenRead($path)
    try { $img = [System.Drawing.Image]::FromStream($fs); $pic.Image = New-Object System.Drawing.Bitmap($img); $img.Dispose() } finally { $fs.Dispose() }
  } catch { Log "thumb error: $_" }
  $x = New-Object System.Windows.Forms.Button
  $x.Text = "x"
  $x.Font = $fSmall
  $x.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
  $x.FlatAppearance.BorderSize = 0
  $x.BackColor = [System.Drawing.Color]::FromArgb(17, 17, 17)
  $x.ForeColor = $FG
  $x.Size = New-Object System.Drawing.Size((px 22), (px 22))
  $x.Location = New-Object System.Drawing.Point((px 50), 0)
  $x.TabStop = $false
  $x.Tag = @{ cell = $cell; path = $path }
  $x.Add_Click({
    param($b, $e)
    try {
      [void]$script:atts.Remove($b.Tag.path)
      $att.Controls.Remove($b.Tag.cell)
      $b.Tag.cell.Dispose()
      $att.Visible = $script:atts.Count -gt 0
      & $script:relayout
    } catch { Log "remove error: $_" }
  })
  $cell.Controls.Add($x)
  $cell.Controls.Add($pic)
  $x.BringToFront()
  $tip.SetToolTip($pic, $path)
  $att.Controls.Add($cell)
  [void]$script:atts.Add($path)
  $att.Visible = $true
  & $script:relayout
}
$attError = New-Object System.Windows.Forms.Label
$attError.ForeColor = [System.Drawing.Color]::FromArgb(255, 138, 128)
$attError.AutoSize = $true
$attError.MaximumSize = New-Object System.Drawing.Size($W, 0)
$attError.Visible = $false
function Show-AttError($e) {
  # Images are copied as they are attached, so a failure loses nothing that was typed.
  $attError.Text = ([string]$L.save_fail) -replace '\{why\}', $e.Exception.Message
  $attError.Visible = $true
}
function New-AttPath([string]$ext) {
  [void](New-Item -ItemType Directory -Force -Path $ATTDIR -ErrorAction Stop)
  $base = Join-Path $ATTDIR ("{0:yyyyMMdd_HHmmss_fff}" -f (Get-Date))
  $p = "$base$ext"; $k = 1
  while (Test-Path $p) { $p = "${base}_$k$ext"; $k++ }
  $p
}
function Add-Files($files) {
  $n = 0
  if ($SET -or $spec.view) { return }
  foreach ($f in $files) {
    $ext = [IO.Path]::GetExtension($f).ToLower()
    if (-not ($IMGEXT -contains $ext) -or -not (Test-Path -LiteralPath $f -PathType Leaf)) { continue }
    try { $dst = New-AttPath $ext; Copy-Item -LiteralPath $f -Destination $dst -ErrorAction Stop; Add-Thumb $dst; $n++ } catch { Log "attach error: $_"; Show-AttError $_ }
  }
  $n
}
function Add-FromClipboard {
  if ($SET -or $spec.view) { return $false }
  # Ctrl+V: 클립보드 그림이나 복사한 그림 파일을 붙인다. 붙였으면 $true
  try {
    if ([System.Windows.Forms.Clipboard]::ContainsImage()) {
      $img = [System.Windows.Forms.Clipboard]::GetImage()
      $dst = New-AttPath ".png"
      $img.Save($dst, [System.Drawing.Imaging.ImageFormat]::Png); $img.Dispose()
      Add-Thumb $dst
      return $true
    }
    if ([System.Windows.Forms.Clipboard]::ContainsFileDropList()) {
      return ((Add-Files @([System.Windows.Forms.Clipboard]::GetFileDropList())) -gt 0)
    }
  } catch { Log "paste error: $_"; Show-AttError $_ }
  $false
}
function Att-Text {
  if ($script:atts.Count -eq 0) { return "" }
  ([string]$L.attachment + " ") + (@($script:atts) -join ", ")
}
$form.add_FilesDropped({ param($f, $ev) try { Log ("drop {0}" -f $ev.Files.Count); [void](Add-Files $ev.Files) } catch { Log "drop error: $_" } })

if ($spec.who) {
  $whoL = New-Label $spec.title (New-Font 17 ([System.Drawing.FontStyle]::Bold)) $ACC 0 0
  $whoL.Margin = New-Object System.Windows.Forms.Padding(0, 0, 0, (px 10))
  $main.Controls.Add($whoL)
}

$script:result = $null
$collect = $null
$firstInput = $null

function New-Btn($text, $back, $fore) {
  $b = New-Object System.Windows.Forms.Button
  $b.Text = $text
  $b.Font = $fBody
  $b.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
  $b.FlatAppearance.BorderSize = 0
  $b.BackColor = $back
  $b.ForeColor = $fore
  $b.AutoSize = $true
  $b.Padding = New-Object System.Windows.Forms.Padding((px 10), (px 3), (px 10), (px 3))
  $b
}
if ($SET) {
  # 설정 창(WebView2를 못 쓸 때). 칸, 문구, 순서, 검사는 ask_ui.html 설정 화면과 같고 모양만 Windows Forms다.
  $F = $spec.form; $T = $F.text; $V = $F.values; $H = $F.hooks
  $ERR = [System.Drawing.Color]::FromArgb(255, 138, 128)
  $OK = [System.Drawing.Color]::FromArgb(123, 216, 143)
  $BADBG = [System.Drawing.Color]::FromArgb(70, 40, 40)
  $BTN2 = [System.Drawing.Color]::FromArgb(51, 51, 51)
  $script:fields = [ordered]@{}; $script:errs = @{}; $script:P = $main
  $NUMS = @("WAIT_SEC", "IDLE_SKIP", "AWAY_SEC"); $SW = @{ IDLE_SKIP = 1; AWAY_SEC = 1 }
  function Add-C($c) { $script:P.Controls.Add($c); $c }
  function Add-Section($text) { [void](Add-C (New-Label $text $fHead $ACC 0 (px 16))) }
  function Add-Help($key, $indent = 0) { if ($T.($key + "_help")) { [void](Add-C (New-Label $T.($key + "_help") $fSmall $SUB $indent)) } }
  function Add-Error($key) {
    $e = New-Label ([string]$F.errors.$key) $fSmall $ERR
    $e.Visible = [bool]$F.errors.$key
    [void](Add-C $e); $script:errs[$key] = $e
  }
  function New-Row($indent = 0) {
    $r = New-Object System.Windows.Forms.FlowLayoutPanel
    $r.AutoSize = $true; $r.WrapContents = $false
    $r.Margin = New-Object System.Windows.Forms.Padding($indent, (px 4), 0, (px 2))
    $r
  }
  function New-Combo($items, $width) {
    $c = New-Object System.Windows.Forms.ComboBox
    $c.DropDownStyle = [System.Windows.Forms.ComboBoxStyle]::DropDownList
    $c.Font = $fBody; $c.BackColor = $BOXBG; $c.ForeColor = $FG; $c.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    foreach ($i in $items) { [void]$c.Items.Add([string]$i) }
    if ($width) { $c.Width = $width }
    $c
  }
  function Add-Field($key, $kind) {
    [void](Add-C (New-Label $T.$key $fBody $FG 0 (px 6)))
    $b = New-Box ($kind -eq "list") 3
    $b.Text = ([string]$V.$key) -replace "`r?`n", "`r`n"
    if ($F.errors.$key) { $b.BackColor = $BADBG }
    [void](Add-C $b)
    $script:fields[$key] = $b
    $b
  }
  function Add-AppPicker($key) {
    $r = New-Row
    $apps = @($(if ($key -eq "FOCUS_APP") { $F.focus_apps } else { $F.apps }))
    $c = New-Combo (@($(if ($apps.Count) { $T.pick_running } else { $T.pick_none })) + $apps) ($W - (px 150))
    $c.SelectedIndex = 0; $c.Enabled = $apps.Count -gt 0; $c.Tag = $key
    $c.Add_SelectionChangeCommitted({ param($cx, $e) try { if ($cx.SelectedIndex -gt 0) { Put-App ([string]$cx.Tag) ([string]$cx.SelectedItem) }; $cx.SelectedIndex = 0 } catch { Log "pick error: $_" } })
    $r.Controls.Add($c)
    $b = New-Btn $T.pick_exe $BTN2 $FG; $b.Tag = $key
    $b.Add_Click({ param($bx, $e) try {
      $dlg = New-Object System.Windows.Forms.OpenFileDialog
      $dlg.Filter = "exe|*.exe"; $dlg.InitialDirectory = $env:ProgramFiles
      if ($dlg.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) { Put-App ([string]$bx.Tag) $dlg.FileName }
      $dlg.Dispose()
    } catch { Log "pick exe error: $_" } })
    $r.Controls.Add($b)
    [void](Add-C $r)
  }
  function App-Name([string]$p) { (($p.Trim().Trim('"') -split '[\\/]')[-1]) -replace '(?i)\.exe$', '' }
  function Put-App([string]$key, [string]$name) {
    $name = App-Name $name; if (-not $name) { return }
    $box = $script:fields[$key]
    if ($box.Multiline) {
      $lines = @($box.Text -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ })
      if (-not ($lines | Where-Object { (App-Name $_) -eq $name })) { $lines += "$name.exe" }
      $box.Text = $lines -join "`r`n"
    } else { $box.Text = $name }
  }
  function Add-Time($key) {
    # 웹 화면과 같은 한 문장: [켜기] 앞말 [숫자][단위] 뒷말
    $parts = ([string]$T.($key + "_line")) -split '\{time\}', 2
    $r = New-Row; $r.WrapContents = $true; $r.MaximumSize = New-Object System.Drawing.Size($W, 0)
    $r.Margin = New-Object System.Windows.Forms.Padding(0, (px 6), 0, (px 2))
    if ($SW[$key]) {
      $c = New-Object System.Windows.Forms.CheckBox
      $c.Text = $parts[0].Trim(); $c.Font = $fBody; $c.ForeColor = $FG; $c.AutoSize = $true; $c.Checked = [bool]$V.($key + "_on")
      $c.Margin = New-Object System.Windows.Forms.Padding(0, (px 4), (px 4), 0)
      $r.Controls.Add($c); $script:fields[$key + "_on"] = $c
    } else {
      $lab = New-Label $parts[0].Trim() $fBody $FG; $lab.Margin = New-Object System.Windows.Forms.Padding(0, (px 6), (px 4), 0); $r.Controls.Add($lab)
    }
    $n = New-Box $false 1; $n.Width = px 56; $n.Text = [string]$V.$key
    if ($F.errors.$key) { $n.BackColor = $BADBG }
    $u = New-Combo @($T.unit_s, $T.unit_m) (px 60); $u.SelectedIndex = [int]($V.($key + "_unit") -eq "m")
    $after = New-Label $parts[1].Trim() $fBody $FG; $after.Margin = New-Object System.Windows.Forms.Padding((px 4), (px 6), 0, 0)
    $r.Controls.Add($n); $r.Controls.Add($u); $r.Controls.Add($after); [void](Add-C $r)
    $script:fields[$key] = $n; $script:fields[$key + "_unit"] = $u
    Add-Error $key
    if ($SW[$key]) {
      $sync = { param($cx, $e) $k = [string]$cx.Tag; $on = $script:fields[$k + "_on"].Checked; $script:fields[$k].Enabled = $on; $script:fields[$k + "_unit"].Enabled = $on }
      $c.Tag = $key; $c.Add_CheckedChanged($sync); & $sync $c $null
    }
  }
  function Add-Check($key) {
    $c = New-Object System.Windows.Forms.CheckBox
    $c.Text = $T.$key; $c.Font = $fBody; $c.ForeColor = $FG; $c.AutoSize = $true
    $c.Checked = [bool]$V.$key
    $c.Margin = New-Object System.Windows.Forms.Padding(0, (px 8), 0, 0)
    [void](Add-C $c); Add-Help $key (px 20)
    $script:fields[$key] = $c
  }
  function Get-Values {
    $o = [ordered]@{}
    foreach ($k in $script:fields.Keys) {
      $c = $script:fields[$k]
      if ($c -is [System.Windows.Forms.CheckBox]) { $o[$k] = $c.Checked }
      elseif ($k -like "*_unit") { $o[$k] = $(if ($c.SelectedIndex -eq 1) { "m" } else { "s" }) }
      elseif ($k -eq "LANGUAGE") { $o[$k] = [string]@($F.languages)[[Math]::Max(0, $c.SelectedIndex)].value }
      else { $o[$k] = $c.Text -replace "`r`n", "`n" }
    }
    $o["_adv"] = $script:advToggle.Checked
    $o
  }
  function Mark($key, $msg) {
    $c = $script:fields[$key]; $c.BackColor = $BADBG
    $e = $script:errs[$key]; if ($e) { $e.Text = $msg; $e.Visible = $true }
    if ($key -eq "ATTACH_DIR") { $script:advToggle.Checked = $true }
    $c
  }
  # 여기서 검사할 수 있는 값은 저장 전에 그 칸으로 옮겨 바로 고치게 한다. Python 쪽에서 한 번 더 검사한다.
  function Test-Values {
    $o = Get-Values; $first = $null
    foreach ($k in $NUMS) {
      if ($SW[$k] -and -not $o[$k + "_on"]) { continue }
      $num = ([string]$o[$k]).Trim(); $secs = -1
      if ($num -match '^\d{1,5}$') { $secs = [int]$num * $(if ($o[$k + "_unit"] -eq "m") { 60 } else { 1 }) }
      if ($secs -lt 1 -or $secs -gt 1500) { $m = Mark $k $T.err_time; if (-not $first) { $first = $m } }
    }
    $d = ([string]$o.ATTACH_DIR).Trim()
    if (-not $d) { $m = Mark "ATTACH_DIR" $T.err_dir_empty; if (-not $first) { $first = $m } }
    elseif ($d -match '[<>"|?*]' -or ($d.Length -gt 2 -and $d.Substring(2).Contains(":"))) { $m = Mark "ATTACH_DIR" $T.err_dir_chars; if (-not $first) { $first = $m } }
    $badApp = @(([string]$o.SKIP_FRONT) -split "`r?`n" | Where-Object { (App-Name $_) -match '[<>"|?*]' })[0]
    if ($badApp) { $m = Mark "SKIP_FRONT" ($T.err_app -replace '\{item\}', $badApp.Trim()); if (-not $first) { $first = $m } }
    $fa = App-Name ([string]$o.FOCUS_APP)
    if ($fa -match '[<>"|?*:]') { $m = Mark "FOCUS_APP" ($T.err_app -replace '\{item\}', $fa); if (-not $first) { $first = $m } }
    # Every bad field is marked; the cursor goes to the first one in window order.
    $first = @($script:fields.Values | Where-Object { $_ -is [System.Windows.Forms.TextBox] -and $_.BackColor -eq $BADBG })[0]
    if ($first) {
      & $script:relayout
      $ek = @($script:fields.Keys | Where-Object { $script:fields[$_] -eq $first })[0]
      if ($script:errs[$ek]) { $scroll.ScrollControlIntoView($script:errs[$ek]) }   # 칸 아래 오류 문구까지 보이게
      $scroll.ScrollControlIntoView($first); $form.ActiveControl = $first; $first.SelectAll(); return $false
    }
    $true
  }
  function New-Action($name, $label, $primary, $where) {
    if ($primary) { $b = New-Btn $label $ACC ([System.Drawing.Color]::FromArgb(17, 17, 17)) } else { $b = New-Btn $label $BTN2 $FG }
    $b.Tag = "$name|$where"
    $b.Add_Click({ param($bx, $e) try {
      $p = ([string]$bx.Tag).Split("|"); $v = Get-Values; $v["_from"] = $p[1]
      $script:result = @{ settings = $p[0]; values = $v }; $form.Close()
    } catch { Log "settings action error: $_" } })
    $b
  }
  function Add-Notice {
    [void](Add-C (New-Label ([string]$F.notice.text) $fBody $(if ($F.notice.kind -eq "error") { $ERR } else { $OK }) 0 (px 4)))
    if ($F.notice.detail) { [void](Add-C (New-Label ([string]$F.notice.detail) $fSmall $SUB)) }
  }

  if ($F.notice -and $F.notice.text -and $V._from -ne "adv") { Add-Notice }
  $mark = [char]0x25CF
  [void](Add-C (New-Label ("$mark " + [string]$H.title) $fBold $(if ($H.level -eq "all") { $OK } elseif ($H.level -eq "partial" -or $H.level -eq "other") { $ACC } else { $ERR }) 0 (px 4)))
  if ($H.help) { [void](Add-C (New-Label ([string]$H.help) $fSmall $SUB)) }
  [void](Add-C (New-Label ("{0}: {1}" -f $T.call_label, $H.live) $fSmall $(if ($H.live_ok) { $OK } else { $SUB })))
  $acts = New-Object System.Windows.Forms.FlowLayoutPanel
  $acts.AutoSize = $true; $acts.WrapContents = $true; $acts.MaximumSize = New-Object System.Drawing.Size($W, 0)
  $acts.Margin = New-Object System.Windows.Forms.Padding(0, (px 6), 0, (px 2))
  if ($H.primary) { $acts.Controls.Add((New-Action "install" ([string]$H.primary) $true "top")) }
  $acts.Controls.Add((New-Action "test" $T.preview (-not $H.primary) "top"))
  [void](Add-C $acts)
  [void](Add-C (New-Label $T.preview_help $fSmall $SUB))

  Add-Section $T.sec_app
  $firstInput = Add-Field "FOCUS_APP" "line"; Add-AppPicker "FOCUS_APP"; Add-Help "FOCUS_APP"; Add-Error "FOCUS_APP"
  Add-Section $T.sec_skip
  [void](Add-Field "SKIP_FRONT" "list"); Add-AppPicker "SKIP_FRONT"; Add-Help "SKIP_FRONT"; Add-Error "SKIP_FRONT"
  [void](Add-Field "SKIP_CWD" "list")
  $addDir = New-Btn $T.add_folder $BTN2 $FG
  $addDir.Add_Click({ try {
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    if ($dlg.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) {
      $box = $script:fields["SKIP_CWD"]; $lines = @($box.Text -split "`r?`n" | Where-Object { $_.Trim() })
      if ($lines -notcontains $dlg.SelectedPath) { $lines += $dlg.SelectedPath }
      $box.Text = $lines -join "`r`n"
    }
    $dlg.Dispose()
  } catch { Log "folder error: $_" } })
  [void](Add-C $addDir); Add-Help "SKIP_CWD"; Add-Error "SKIP_CWD"
  Add-Time "IDLE_SKIP"
  Add-Section $T.sec_time
  Add-Time "WAIT_SEC"
  Add-Time "AWAY_SEC"
  Add-Section $T.sec_general
  [void](Add-C (New-Label $T.LANGUAGE $fBody $FG 0 (px 6)))
  $langs = @($F.languages)
  $lang = New-Combo @($langs | ForEach-Object { $_.label }) (px 140)
  $lang.SelectedIndex = [Math]::Max(0, [array]::IndexOf(@($langs | ForEach-Object { $_.value }), [string]$V.LANGUAGE))
  [void](Add-C $lang); $script:fields["LANGUAGE"] = $lang
  Add-Check "OFF"

  $script:advToggle = New-Object System.Windows.Forms.CheckBox
  $script:advToggle.Text = "{0}  ({1})" -f $T.advanced, $T.advanced_help
  $script:advToggle.Font = $fHead; $script:advToggle.ForeColor = $ACC; $script:advToggle.AutoSize = $true
  $script:advToggle.Margin = New-Object System.Windows.Forms.Padding(0, (px 18), 0, (px 4))
  [void](Add-C $script:advToggle)
  $adv = New-Object System.Windows.Forms.FlowLayoutPanel
  $adv.FlowDirection = [System.Windows.Forms.FlowDirection]::TopDown; $adv.WrapContents = $false
  $adv.AutoSize = $true; $adv.AutoSizeMode = [System.Windows.Forms.AutoSizeMode]::GrowAndShrink
  $adv.Margin = New-Object System.Windows.Forms.Padding(0)
  [void](Add-C $adv); $script:P = $adv
  if ($F.notice -and $F.notice.text -and $V._from -eq "adv") { Add-Notice }
  [void](Add-C (New-Label $T.adv_hooks $fBody $FG 0 (px 4)))
  [void](Add-C (New-Label ([string]$H.count_line) $fSmall $SUB))
  if ($H.error) { [void](Add-C (New-Label ([string]$H.error) $fSmall $ERR)) }
  if (@($H.others).Count) { [void](Add-C (New-Label ($T.hooks_others + ": " + (@($H.others) -join ", ")) $fSmall $SUB)) }
  [void](Add-C (New-Label ("{0}: {1}" -f $T.hooks_file, $H.settings) $fSmall $SUB))
  [void](Add-C (New-Label ([string]$F.webview) $fSmall $SUB))
  $ha = New-Object System.Windows.Forms.FlowLayoutPanel
  $ha.AutoSize = $true; $ha.Margin = New-Object System.Windows.Forms.Padding(0, (px 6), 0, (px 2))
  if ($H.secondary) { $ha.Controls.Add((New-Action "install" ([string]$H.secondary) $false "adv")) }
  $un = New-Action "uninstall" $T.uninstall $false "adv"; $un.Enabled = [int]$H.count -gt 0; $ha.Controls.Add($un)
  [void](Add-C $ha)
  [void](Add-C (New-Label $T.hooks_note $fSmall $SUB))
  $ad = Add-Field "ATTACH_DIR" "line"
  $ad.Width = $W - (px 110)
  $browse = New-Btn $T.browse $BTN2 $FG
  $browse.Add_Click({
    try {
      $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
      $dlg.ShowNewFolderButton = $true
      if ($dlg.ShowDialog($form) -eq [System.Windows.Forms.DialogResult]::OK) { $script:fields["ATTACH_DIR"].Text = $dlg.SelectedPath }
      $dlg.Dispose()
    } catch { Log "browse error: $_" }
  })
  [void](Add-C $browse)
  [void](Add-C (New-Label ("{0}: {1}" -f $T.resolved, $F.resolved) $fSmall $SUB))
  Add-Help "ATTACH_DIR"; Add-Error "ATTACH_DIR"
  Add-Check "BOARD_SYNC"
  $script:P = $main
  $script:advToggle.Checked = [bool]$V._adv -or [bool]$F.errors.ATTACH_DIR -or $H.level -eq "error" -or $V._from -eq "adv"
  $adv.Visible = $script:advToggle.Checked
  $script:advToggle.Add_CheckedChanged({ try { $adv.Visible = $script:advToggle.Checked; & $script:relayout } catch { Log "adv error: $_" } })

  # 바닥 줄: 저장 상태(바뀐 값 수). 칸을 고칠 때마다 다시 센다.
  $script:dirtyNote = New-Label "" $fSmall $SUB
  $script:dirtyNote.MaximumSize = New-Object System.Drawing.Size(($W - (px 230)), 0)
  $script:dirtyNote.Margin = New-Object System.Windows.Forms.Padding(0, (px 8), (px 10), 0)
  function Secs($o, $k) {
    if ($SW[$k] -and -not $o[$k + "_on"]) { return "0" }
    $txt = ([string]$o[$k]).Trim()
    if ($txt -notmatch '^\d{1,5}$') { return "typed:" + $txt }
    [string]([int]$txt * $(if ($o[$k + "_unit"] -eq "m") { 60 } else { 1 }))
  }
  function Norm($v) { ((([string]$v) -split "`r?`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ }) -join "`n").ToLower() }
  $script:updateDirty = {
    try {
      $o = Get-Values; $sv = $F.saved; $n = 0
      foreach ($k in "FOCUS_APP", "SKIP_FRONT", "SKIP_CWD", "ATTACH_DIR", "LANGUAGE") { if ((Norm $o[$k]) -ne (Norm $sv.$k)) { $n++ } }
      foreach ($k in "OFF", "BOARD_SYNC") { if ([bool]$o[$k] -ne [bool]$sv.$k) { $n++ } }
      foreach ($k in $NUMS) { $so = @{}; foreach ($x in "", "_on", "_unit") { $so[$k + $x] = $sv.($k + $x) }; if ((Secs $o $k) -ne (Secs $so $k)) { $n++ } }
      $script:dirtyNote.Text = $(if ($n) { $T.unsaved_state -replace '\{count\}', $n } else { $T.saved_state })
      $script:dirtyNote.ForeColor = $(if ($n) { $ACC } else { $SUB })
    } catch { Log "dirty error: $_" }
  }
  foreach ($c in $script:fields.Values) {
    if ($c -is [System.Windows.Forms.CheckBox]) { $c.Add_CheckedChanged($script:updateDirty) }
    elseif ($c -is [System.Windows.Forms.ComboBox]) { $c.Add_SelectedIndexChanged($script:updateDirty) }
    else { $c.Add_TextChanged({ param($cx, $e)
      $cx.BackColor = $BOXBG
      foreach ($k in @($script:fields.Keys)) { if ($script:fields[$k] -eq $cx -and $script:errs[$k]) { $script:errs[$k].Text = ""; $script:errs[$k].Visible = $false } }
      & $script:updateDirty }) }
  }
  & $script:updateDirty
  # 저장했다가 Python 쪽 검사에서 거절되어 다시 열린 창은 그 칸에서 시작한다
  foreach ($k in $script:fields.Keys) { if ($F.errors.$k) { $firstInput = $script:fields[$k]; break } }
  $form.Add_Shown({ try { if ($F.errors) { $scroll.ScrollControlIntoView($firstInput); $form.ActiveControl = $firstInput; $firstInput.SelectAll() } } catch { Log "error focus: $_" } })
  $collect = { if (Test-Values) { $v = Get-Values; $v["_from"] = ""; @{ settings = "save"; values = $v } } else { $null } }
} elseif ($spec.mode -eq "questions") {
  $items = @()
  $i = 0
  foreach ($q in $spec.questions) {
    $grp = New-Object System.Windows.Forms.FlowLayoutPanel
    $grp.FlowDirection = [System.Windows.Forms.FlowDirection]::TopDown
    $grp.WrapContents = $false
    $grp.AutoSize = $true
    $grp.Margin = New-Object System.Windows.Forms.Padding(0, $(if ($i -gt 0) { px 16 } else { 0 }), 0, 0)
    if ($q.header) { $grp.Controls.Add((New-Label $q.header $fHead $ACC)) }
    if ($q._html) { $grp.Controls.Add((New-Html $q._html 0 $false)) }
    else { $grp.Controls.Add((New-Label $(if ($q._plain) { $q._plain } else { $q.question }) $fBold $FG 0 0)) }
    $opts = @()
    foreach ($o in $q.options) {
      if ($spec.view) {
        $c = New-Label $o.label $fBody $FG
      } else {
        if ($q.multiSelect) { $c = New-Object System.Windows.Forms.CheckBox } else { $c = New-Object System.Windows.Forms.RadioButton }
        $c.Text = $o.label
        $c.Font = $fBody
        $c.ForeColor = $FG
        $c.AutoSize = $true
        $c.Margin = New-Object System.Windows.Forms.Padding(0, (px 4), 0, 0)
        $opts += $c
      }
      $grp.Controls.Add($c)
      if ($o.description) { $grp.Controls.Add((New-Label $(if ($o._plain) { $o._plain } else { $o.description }) $fSmall $SUB (px 20))) }
    }
    if (-not $spec.view) {
      $grp.Controls.Add((New-Label $L.note $fSmall $SUB 0 (px 8)))
      $box = New-Box $false 1
      $grp.Controls.Add($box)
      if (-not $firstInput) { $firstInput = $box }
      $items += ,@($q, $opts, $box)
    }
    $main.Controls.Add($grp)
    $i++
  }
  $collect = {
    $ans = [ordered]@{}
    $picked = [ordered]@{}
    $idx = 0
    foreach ($it in $items) {
      $q, $opts, $box = $it
      $typed = $box.Text.Trim()
      if ($q.multiSelect) {
        $a = @($opts | Where-Object { $_.Checked } | ForEach-Object { $_.Text }) -join ", "
        if ($typed) { $a = if ($a) { "$a ($($L.memo): $typed)" } else { $typed } }
      } else {
        $sel = $opts | Where-Object { $_.Checked } | Select-Object -First 1
        $a = if ($sel -and $typed) { "$($sel.Text) ($($L.memo): $typed)" } elseif ($sel) { $sel.Text } else { $typed }
      }
      if (-not $a -and $script:atts.Count -gt 0) { $a = $L.image }
      if (-not $a) { return $null }
      $key = if ($spec.indexed) { [string]$idx } else { [string]$q.question }
      $ans[$key] = $a
      $picked[$key] = @($opts | Where-Object { $_.Checked } | ForEach-Object { $_.Text })
      $idx++
    }
    if ($script:atts.Count -gt 0) {
      $k0 = @($ans.Keys)[0]
      $ans[$k0] = $ans[$k0] + " (" + (Att-Text) + ")"
    }
    @{ answers = $ans; picked = $picked }
  }
} else {
  $waH = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea.Height
  if ($spec.html) {
    $show = New-Html $spec.html ([int]($waH * 0.5)) $true
  } else {
    $show = New-Box $true 14
    $show.ReadOnly = $true
    $show.BackColor = [System.Drawing.Color]::FromArgb(37, 37, 37)
    $show.Text = ($spec.text -replace "`r?`n", "`r`n")
    $form.Add_Shown({ try { $show.SelectionStart = $show.Text.Length; $show.ScrollToCaret() } catch { Log "shown error: $_" } })
  }
  $main.Controls.Add($show)
  if (-not $spec.view) {
    $main.Controls.Add((New-Label $L.answer $fSmall $SUB 0 (px 10)))
    $box = New-Box $true 5
    $box.ScrollBars = [System.Windows.Forms.ScrollBars]::None  # The grey Windows scroll bar looked out of place; the wheel and keys still scroll.
    $main.Controls.Add($box)
    $firstInput = $box
  }
  $collect = {
    $a = $box.Text.Trim()
    $t = Att-Text
    if ($t) { $a = if ($a) { "$a`r`n`r`n$t" } else { $t } }
    if ($a) { @{ answer = $a } } else { $null }
  }
}

$row = New-Object System.Windows.Forms.FlowLayoutPanel
$row.FlowDirection = [System.Windows.Forms.FlowDirection]::RightToLeft
$row.Width = $W
$row.AutoSize = $true
$row.MinimumSize = New-Object System.Drawing.Size($W, 0)
$row.Margin = New-Object System.Windows.Forms.Padding(0, (px 14), 0, 0)
$send = New-Btn "$(if ($SET) { $L.save } else { $L.send }) (Ctrl+Enter)" $ACC ([System.Drawing.Color]::FromArgb(17, 17, 17))
$skip = New-Btn $(if ($SET) { $L.cancel } else { $L.skip }) ([System.Drawing.Color]::FromArgb(51, 51, 51)) $FG
if (-not $spec.view) { $row.Controls.Add($send) }
$row.Controls.Add($skip)
if ($SET) { $row.Controls.Add($script:dirtyNote) }
$outer.Controls.Add($att)
$outer.Controls.Add($attError)
$outer.Controls.Add($row)

$doSend = {
  if ($spec.view) { return }
  try {
    $r = & $collect
    if ($r) { $script:result = $r; $form.Close() } elseif (-not $SET) { [System.Media.SystemSounds]::Beep.Play() }
  } catch { Log "send error: $_" }
}
$send.Add_Click($doSend)
$skip.Add_Click({
  try {
    if ($SET) { $script:why = "cancel"; $form.Close(); return }
    $script:why = "skip-button"
    $script:result = @{ skip = $true }
    $form.Hide()
    Log ("raise app: {0}" -f [W32]::RaiseApp([string]$spec.focus_app))
    $form.Close()
  } catch { Log "skip error: $_"; try { $form.Close() } catch {} }
})
$form.Add_KeyDown({
  param($o, $k)
  try {
    if ($k.Control -and $k.KeyCode -eq [System.Windows.Forms.Keys]::Enter) { $k.SuppressKeyPress = $true; & $doSend }
    elseif ($k.Control -and $k.KeyCode -eq [System.Windows.Forms.Keys]::V) { if (Add-FromClipboard) { $k.SuppressKeyPress = $true; $k.Handled = $true } }
  } catch { Log "key error: $_" }
})

$script:relayout = {
  foreach ($v in $script:views) { if ($v.Parent) { $v.Parent.PerformLayout() } }
  $main.PerformLayout()
  $wa = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
  $pref = $main.PreferredSize
  $attH = 0
  if ($att.Visible) { $attH = $att.PreferredSize.Height + (px 8) }
  $workH = $(if ($spec._test -and $spec._test.workh) { [int]$spec._test.workh } else { $wa.Height })
  $maxH = [int]($workH * 0.85) - $row.PreferredSize.Height - $attH - (px 80)
  if ($pref.Height -gt $maxH) {
    $scroll.Size = New-Object System.Drawing.Size(($pref.Width + [System.Windows.Forms.SystemInformation]::VerticalScrollBarWidth + (px 6)), $maxH)
  } else {
    $scroll.Size = $pref
  }
  $form.PerformLayout()
  $slotTop = $wa.Bottom - $form.Height - (px 16); $slotLeft = $wa.Right - $form.Width - (px 16)
  if ($PLACE -and -not $SET) {
    # Reserve-PopupPlace calls Get-PopupTop under the shared placement lock.
    $top = $wa.Top + (px 16); $bottom = $wa.Bottom - (px 16)
    if ($spec._test -and $spec._test.workh) { $top = 0; $bottom = [int]$spec._test.workh }
    # This window can't fold, so a full stack sends it to the next column instead of over another question.
    $columns = [int][Math]::Floor(($wa.Width - (px 16)) / ($form.Width + (px 16)))
    $slot = Reserve-PopupPlace -Path $PLACE -Height $form.Height -Top $top -Bottom $bottom -Gap (px 8) -TestMode:([bool]$spec._test) -Columns $columns -Resize:$script:placed
    if (-not $slot) { $slot = Reserve-PopupPlace -Path $PLACE -Height $form.Height -Top $top -Bottom $bottom -Gap (px 8) -TestMode:([bool]$spec._test) -ForceBottom }
    if ($slot.Height -lt $form.Height) {
      $scroll.Height = [Math]::Max((px 50), $scroll.Height - ($form.Height - $slot.Height))
      $form.PerformLayout()
      $slot = Reserve-PopupPlace -Path $PLACE -Height $form.Height -Top $top -Bottom $bottom -Gap (px 8) -TestMode:([bool]$spec._test) -Resize
    }
    $slotTop = $slot.Top
    $slotLeft = $wa.Right - ($slot.Column + 1) * ($form.Width + (px 16))
    $script:placed = $true
  }
  if ($spec._test -and -not $spec._test.onscreen) { $form.Location = New-Object System.Drawing.Point(-20000, -20000) }   # 시험 창은 화면 밖
  elseif ($SET) { $form.Location = New-Object System.Drawing.Point(($wa.Left + [int](($wa.Width - $form.Width) / 2)), ($wa.Top + [int](($wa.Height - $form.Height) / 2))) }
  else { $form.Location = New-Object System.Drawing.Point($slotLeft, $slotTop) }
}
$form.Add_Load({ try { & $script:relayout } catch { Log "load error: $_" } })
if ($spec._test) {
  # 시험용(사람이 쓸 때는 spec에 _test가 없다): 포커스를 뺏지 않고 붙여넣기·보내기를 흉내 낸다
  $tt = New-Object System.Windows.Forms.Timer
  $tt.Interval = 1500
  $tt.Add_Tick({
    param($tm, $e)
    try {
      $tm.Stop()
      if ($SET -and $spec._test.settings) {
        foreach ($pr in $spec._test.settings.set.PSObject.Properties) {
          $c = $script:fields[$pr.Name]
          if ($c -is [System.Windows.Forms.CheckBox]) { $c.Checked = [bool]$pr.Value }
          elseif ($c -is [System.Windows.Forms.ComboBox] -and $pr.Name -like "*_unit") { $c.SelectedIndex = [int]([string]$pr.Value -eq "m") }
          elseif ($c -is [System.Windows.Forms.ComboBox] -and $pr.Name -eq "LANGUAGE") { $c.SelectedIndex = [Math]::Max(0, [array]::IndexOf(@($F.languages | ForEach-Object { $_.value }), [string]$pr.Value)) }
          elseif ($c) { $c.Text = ([string]$pr.Value) -replace "`r?`n", "`r`n" }
        }
      }
      if ($SET -and $spec._test.settings -and $spec._test.settings.action -eq "save_click") { & $doSend; if ($form.Visible) { & $script:relayout } }
      if ($spec._test.fallback_eval) { & ([scriptblock]::Create([string]$spec._test.fallback_eval)) }
      elseif ($spec._test.eval) { & ([scriptblock]::Create([string]$spec._test.eval)) }
      if ($spec._test.shot) {
        $bmp = New-Object System.Drawing.Bitmap($form.Width, $form.Height)
        $form.DrawToBitmap($bmp, (New-Object System.Drawing.Rectangle(0, 0, $form.Width, $form.Height)))
        $bmp.Save([string]$spec._test.shot, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
        Log "capture done=True"
      }
      if ($script:result) { $form.Close(); return }
      if ($SET -and $spec._test.settings -and $spec._test.settings.action -and $spec._test.settings.action -ne "save_click") {
        $script:result = @{ settings = [string]$spec._test.settings.action; values = (Get-Values) }; $form.Close(); return
      }
      if ($SET -and $spec._test.shot) { $form.Close(); return }
      if ($spec._test.paste) { Log ("test paste={0}" -f (Add-FromClipboard)) }
      if ($spec._test.answer) { $box.Text = $spec._test.answer }
      if ($spec._test.pick) {
        foreach ($o in $items) {
          if ($spec._test.pickAll -and $o[0].multiSelect) {
            foreach ($option in $o[1]) { $option.Checked = $true }
          } elseif ($o[1].Count) { $o[1][0].Checked = $true }
        }
      }
      if ($spec._test.send) {
        $t2 = New-Object System.Windows.Forms.Timer
        $t2.Interval = [int]$spec._test.send
        $t2.Add_Tick({ param($tm2, $e2) try { $tm2.Stop(); & $doSend } catch { Log "test send error: $_" } })
        $t2.Start()
      }
    } catch { Log "test error: $_" }
  })
  $tt.Start()
}
$form.Add_Shown({
  try {
    if ($spec._test) { return }
    if ($SET) { $form.Wake(); $form.Activate(); if ($firstInput) { $form.ActiveControl = $firstInput }; return }
    # 맨 위에 보이되 포커스는 뺏지 않는다(ShowWithoutActivation + WS_EX_NOACTIVATE). 작업 표시줄 깜빡임으로 알린다.
    [W32]::KeepTop($form.Handle)
    [void][W32]::FlashWindow($form.Handle, $true)
    if ($firstInput -and $spec.mode -ne "questions") { $form.ActiveControl = $firstInput }
  } catch { Log "shown error: $_" }
})

Log "shown mode=$($spec.mode)"
$script:why = ""
$form.Add_FormClosing({ param($o, $c)
  try {
    if (-not $script:result -and -not $SET) {
      if ($script:why -eq "timeout") { $script:result = @{ timeout = $true; draft = [string](Save-Draft) } }
      elseif ($script:why -eq "hook-exited") { $script:result = @{ draft = [string](Save-Draft) } }
      elseif (-not $script:why) { $script:result = @{ closed = $true } }   # the title bar's X
    }
  } catch { Log "closing error: $_" }
  Log ("closing reason={0} why={1} result={2}" -f $c.CloseReason, $script:why, [bool]$script:result)
})
function Get-Draft {
  $lines = @()
  if ($spec.mode -eq "questions") {
    foreach ($it in $items) {
      $q, $opts, $box = $it
      $sel = @($opts | Where-Object { $_.Checked } | ForEach-Object { $_.Text }) -join ", "
      if (-not $sel -and -not $box.Text.Trim()) { continue }
      $lines += "Q: $($q.question)"; if ($sel) { $lines += "- $sel" }; if ($box.Text.Trim()) { $lines += $box.Text.Trim() }
    }
  } elseif (-not $SET -and $box -and $box.Text.Trim()) { $lines += $box.Text }
  if ($script:atts.Count) { $lines += (Att-Text) }
  $lines -join "`r`n"
}
if ($spec.restore -and (Test-Path -LiteralPath $spec.restore)) {
  try {
    $restore = [IO.File]::ReadAllText([string]$spec.restore) | ConvertFrom-Json
    if ($spec.mode -eq "questions") {
      $n = 0   # The fields come in the order of the questions, which may have equal texts.
      foreach ($it in $items) {
        $q, $opts, $box = $it
        $field = @($restore.fields)[$n]; $n++
        if ($field) {
          $box.Text = [string]$field.memo
          foreach ($opt in $opts) { $opt.Checked = @($field.picked) -contains $opt.Text }
        }
      }
    } elseif (-not $SET -and $box) { $box.Text = [string]$restore.text }
    foreach ($path in @($restore.images)) { if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) { Add-Thumb ([string]$path) } }
    if ($spec.typing -and (Get-Draft)) { [IO.File]::WriteAllText([string]$spec.typing, "1") }
  } catch { Log "restore error: $_" }
}
$typingTimer = New-Object System.Windows.Forms.Timer
$typingTimer.Interval = 100
$typingTimer.Add_Tick({
  if (-not $spec.typing -or $SET -or $spec.view) { return }
  try {
    $has = [bool](Get-Draft)
    if ($has -eq [IO.File]::Exists([string]$spec.typing)) { return }
    if ($has) { [IO.File]::WriteAllText([string]$spec.typing, "1") }
    else { [IO.File]::Delete([string]$spec.typing) }
  } catch { Log "typing error: $_" }
})
$typingTimer.Start()
function Save-Draft {
  $text = Get-Draft
  if (-not $text) { return "" }
  $asked = if ($spec.mode -eq "questions") { @($spec.questions | ForEach-Object { $_.question }) -join "`n" } else { [string]$spec.text }
  foreach ($dir in @([string]$spec.draft_dir, $env:TEMP) | Where-Object { $_ }) {
    try {
      [void](New-Item -ItemType Directory -Force -Path $dir -ErrorAction Stop)
      $p = Join-Path $dir ("draft_{0:yyyyMMdd_HHmmss_fff}.txt" -f (Get-Date))
      [IO.File]::WriteAllText($p, "$($spec.who)`r`n`r`n$asked`r`n`r`n---`r`n$text`r`n", (New-Object Text.UTF8Encoding($true)))
      return $p
    } catch { Log "draft save error: $_" }
  }
  ""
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
    if ($spec.away_sec -and [W32]::IdleSec() -gt [double]$spec.away_sec -and -not (Get-Draft)) {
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

trap { Log "error: $_"; continue }
$form.Add_FormClosed({ try { if ($PLACE) { Clear-PopupPlace $PLACE }; [System.Windows.Forms.Application]::ExitThread() } catch { Log "closed error: $_" } })
$form.Show()
[System.Windows.Forms.Application]::Run()

if ($script:result) {
  [IO.File]::WriteAllText($OutPath, ($script:result | ConvertTo-Json -Depth 5 -Compress), (New-Object Text.UTF8Encoding($false)))
}

# Shared log writer for the WebView2 popup and its Windows Forms fallback.
# Same rules as log() in ask_popup.py: one lock for every writer, and the file is moved to .1 before a line
# would take it past the limit. If that move fails, the line is dropped, so the two files never pass twice the limit.
$LOG = Join-Path $env:TEMP "claude_ask_popup.log"
$LOG_MAX = 256 * 1024
function Write-PopupLog([string]$Tag, [string]$Message) {
  $line = "{0:HH:mm:ss} {1} {2}`r`n" -f (Get-Date), $Tag, $Message
  $mutex = $null
  $locked = $false
  try {
    $mutex = New-Object Threading.Mutex($false, 'Local\AskMePopupLog_v1')
    try { $locked = $mutex.WaitOne(2000) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { return }
    $bytes = [Text.Encoding]::UTF8.GetBytes($line)
    $info = New-Object IO.FileInfo($LOG)
    if ($info.Exists -and $info.Length + $bytes.Length -gt $LOG_MAX) {
      try {
        $old = $LOG + '.1'
        # Replace keeps .1 when the log can't be moved, so a failed attempt loses no history.
        if ([IO.File]::Exists($old)) { [IO.File]::Replace($LOG, $old, $null) } else { [IO.File]::Move($LOG, $old) }
      } catch { return }
    }
    $stream = New-Object IO.FileStream($LOG, [IO.FileMode]::Append, [IO.FileAccess]::Write, [IO.FileShare]::ReadWrite)
    try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
  } catch {
  } finally {
    if ($locked) { try { $mutex.ReleaseMutex() } catch {} }
    if ($mutex) { $mutex.Dispose() }
  }
}

# Shared placement for the WebView2 popup and its Windows Forms fallback.
function Get-PopupTop {
  param([int]$Height, [int]$Top, [int]$Bottom, [int]$Gap, [object[]]$Taken)
  $cursor = $Bottom
  foreach ($slot in @($Taken | Where-Object { $null -ne $_ } | Sort-Object -Property @{ Expression = { [int]$_.Top } } -Descending)) {
    $lo = [Math]::Max($Top, [int]$slot.Top)
    $hi = [Math]::Min($Bottom, [int]$slot.Bottom)
    if ($hi -le $Top -or $lo -ge $Bottom) { continue }
    if ($cursor - $Height -ge $hi + $Gap) { return [int]($cursor - $Height) }
    $cursor = [Math]::Min($cursor, $lo - $Gap)
  }
  if ($cursor - $Height -ge $Top) { return [int]($cursor - $Height) }
  return $null
}

function Reserve-PopupPlace {
  param([string]$Path, [int]$Height, [int]$Top, [int]$Bottom, [int]$Gap,
        [int]$Columns = 1, [switch]$Resize, [switch]$Fold, [switch]$ForceBottom, [switch]$TestMode)
  # Columns: how many stacks fit side by side. The next one to the left is used when the first is full.
  $mutex = New-Object Threading.Mutex($false, 'Local\AskMePopupPlace_v1')
  $locked = $false
  try {
    try { $locked = $mutex.WaitOne(10000) }
    catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) {
      # Another popup holds the lock for too long: show the question anyway, but leave every record alone.
      return [pscustomobject]@{ Top = [int]($Bottom - $Height); Bottom = [int]$Bottom; Height = $Height; Pid = $PID; Test = [bool]$TestMode; Folded = [bool]$Fold; Column = 0 }
    }
    $dir = Split-Path -Parent $Path
    [void][IO.Directory]::CreateDirectory($dir)
    $taken = @()
    $own = $null
    foreach ($file in @(Get-ChildItem -LiteralPath $dir -Filter *.place -ErrorAction SilentlyContinue)) {
      try {
        $slot = [IO.File]::ReadAllText($file.FullName) | ConvertFrom-Json
        # Every record sits in $dir, so the name alone finds ours even when $Path is a short 8.3 path.
        if ($file.Name -eq [IO.Path]::GetFileName($Path)) { $own = $slot; continue }
        if (-not $slot.Pid -or $null -eq $slot.Top -or $null -eq $slot.Bottom) { continue }
        $process = [Diagnostics.Process]::GetProcessById([int]$slot.Pid)
        $process.Dispose()
        if (-not $slot.Test) {
          $heartbeat = [IO.Path]::ChangeExtension($file.FullName, '.json')
          if (-not [IO.File]::Exists($heartbeat) -or
              ([DateTime]::UtcNow - [IO.File]::GetLastWriteTimeUtc($heartbeat)).TotalSeconds -gt 30) { continue }
        }
        $taken += @{ Top = [int]$slot.Top; Bottom = [int]$slot.Bottom; Column = [int]$slot.Column }
      } catch { continue } # An unfinished or dead owner's record is not occupied.
    }
    $column = 0
    if ($Resize -and $own -and [int]$own.Pid -eq $PID) {
      $floor = $Top
      $column = [int]$own.Column
      foreach ($slot in $taken) {
        if ($slot.Column -eq $column -and $slot.Bottom -le [int]$own.Top) { $floor = [Math]::Max($floor, $slot.Bottom + $Gap) }
      }
      $bottomEdge = [int]$own.Bottom
      $position = [Math]::Max($floor, $bottomEdge - $Height)
    } elseif ($ForceBottom) {
      $bottomEdge = $Bottom
      $position = $Bottom - $Height
    } else {
      $position = $null
      for ($i = 0; $i -lt [Math]::Max(1, $Columns) -and $null -eq $position; $i++) {
        $column = $i
        $position = Get-PopupTop -Height $Height -Top $Top -Bottom $Bottom -Gap $Gap -Taken @($taken | Where-Object { $_.Column -eq $i })
      }
      if ($null -eq $position) { return $null }
      $bottomEdge = $position + $Height
    }
    $entry = @{ Top = [int]$position; Bottom = [int]$bottomEdge;
                Height = [int]($bottomEdge - $position); Pid = $PID;
                Test = [bool]$TestMode; Folded = [bool]$Fold; Column = $column }
    # A record that can't be written must not keep the question off the screen.
    try { [IO.File]::WriteAllText($Path, ($entry | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding($false))) } catch {}
    return [pscustomobject]$entry
  } finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
  }
}

function Clear-PopupPlace([string]$Path) {
  if (-not $Path) { return }
  $mutex = New-Object Threading.Mutex($false, 'Local\AskMePopupPlace_v1')
  $locked = $false
  try {
    try { $locked = $mutex.WaitOne(10000) }
    catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked -or -not [IO.File]::Exists($Path)) { return }
    $entry = [IO.File]::ReadAllText($Path) | ConvertFrom-Json
    if ([int]$entry.Pid -eq $PID) { [IO.File]::Delete($Path) }
  } catch {} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
  }
}

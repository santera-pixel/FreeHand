$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)

function Write-Out($obj) { [Console]::Out.WriteLine(($obj | ConvertTo-Json -Depth 10 -Compress)) }
function Fail([string]$code, [string]$message) { throw ($code + ": " + $message) }

$raw = [Console]::In.ReadToEnd()
$req = $null
try { $req = $raw | ConvertFrom-Json } catch { Write-Out @{ ok = $false; code = 'INVALID_ARGUMENT'; message = 'request is not valid JSON' }; exit 0 }

function Get-WindowInfo([IntPtr]$h) {
  $r = [FreeHandCua.Win32]::Rect($h)
  if ($null -eq $r) { return $null }
  $title = [FreeHandCua.Win32]::Title($h)
  $wpid = [FreeHandCua.Win32]::Pid($h)
  $procName = ''
  $exe = ''
  try { $p = Get-Process -Id $wpid -ErrorAction Stop; $procName = $p.ProcessName; try { $exe = $p.MainModule.FileName } catch { } } catch { }
  if (-not $exe) { $exe = $procName }
  $appName = $procName
  $identity = $exe
  if ($procName -eq 'ApplicationFrameHost') { $appName = $title; $identity = $exe + '|' + $appName }
  return [ordered]@{
    hwnd = [long]$h; title = $title; pid = $wpid; app = $appName; exe = $exe; identity = $identity
    bounds = @([int]$r[0], [int]$r[1], [int]$r[2], [int]$r[3])
    minimized = [bool][FreeHandCua.Win32]::Minimized($h); visible = $true
    foreground = [bool][FreeHandCua.Win32]::IsForeground($h)
  }
}

function Get-CurrentWindowInfo {
  $h = [FreeHandCua.Win32]::Handle([long]$req.hwnd)
  $w = Get-WindowInfo $h
  if ($null -eq $w) { Fail 'WINDOW_NOT_FOUND' 'the window is no longer open' }
  return $w
}

function Get-AxTree([IntPtr]$hwnd, [int]$maxElements, [int]$maxDepth) {
  $result = New-Object System.Collections.ArrayList
  try { $root = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd) } catch { return @() }
  if ($null -eq $root) { return @() }
  $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  function Walk($el, [int[]]$path, [int]$depth) {
    if ($result.Count -ge $maxElements) { return }
    $role = ''; $name = ''; $value = ''; $enabled = $true; $bounds = @(); $patterns = @()
    try { $role = $el.Current.ControlType.ProgrammaticName.Replace('ControlType.', '') } catch { }
    try { $name = [string]$el.Current.Name } catch { }
    try { $enabled = [bool]$el.Current.IsEnabled } catch { }
    try {
      $br = $el.Current.BoundingRectangle
      if (-not $br.IsEmpty) { $bounds = @([int]$br.X, [int]$br.Y, [int]$br.Width, [int]$br.Height) }
    } catch { }
    try {
      $isPw = [bool]$el.Current.IsPassword
      if (-not $isPw) {
        $vp = $el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        if ($null -ne $vp) { $value = [string]$vp.Current.Value; if ($value.Length -gt 200) { $value = $value.Substring(0, 200) + '...' } }
      }
    } catch { }
    try {
      foreach ($p in $el.GetSupportedPatterns()) {
        $pn = $p.ProgrammaticName.Replace('PatternIdentifiers.Pattern', '').Replace('PatternIdentifiers', '')
        if ($pn) { $patterns += $pn }
      }
    } catch { }
    [void]$result.Add([ordered]@{ path = @($path); role = $role; name = $name; value = $value; enabled = $enabled; bounds = $bounds; patterns = @($patterns) })
    if ($depth -ge $maxDepth -or $result.Count -ge $maxElements) { return }
    $child = $null
    try { $child = $walker.GetFirstChild($el) } catch { }
    $i = 0
    while ($null -ne $child -and $result.Count -lt $maxElements) {
      $newPath = @($path) + @($i)
      Walk $child $newPath ($depth + 1)
      $i += 1
      try { $child = $walker.GetNextSibling($child) } catch { $child = $null }
    }
  }
  $first = $null
  try { $first = $walker.GetFirstChild($root) } catch { }
  $index = 0
  while ($null -ne $first -and $result.Count -lt $maxElements) {
    Walk $first @($index) 1
    $index += 1
    try { $first = $walker.GetNextSibling($first) } catch { $first = $null }
  }
  return @($result)
}

function Find-ByPath([IntPtr]$hwnd, $path) {
  $el = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
  $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  foreach ($idx in @($path)) {
    $n = [int]$idx
    $child = $walker.GetFirstChild($el)
    for ($i = 0; $i -lt $n -and $null -ne $child; $i++) { $child = $walker.GetNextSibling($child) }
    if ($null -eq $child) { Fail 'AX_REQUIRED' 'the accessibility element is gone; observe again with --ax' }
    $el = $child
  }
  return $el
}


function Invoke-Step($step) {
  $h = [FreeHandCua.Win32]::Handle([long]$step.hwnd)
  $expected = $null
  if ($null -ne $step._expect_bounds) { $expected = [int[]]@($step._expect_bounds | ForEach-Object { [int]$_ }) }
  $check = [FreeHandCua.Win32]::Check($h, $expected)
  if ($check) { throw $check }
  $act = [string]$step.action
  $route = [string]$step.route
  if (-not $route) { $route = 'background' }
  $mods = @()
  if ($null -ne $step.mods) { $mods = [string[]]@($step.mods | ForEach-Object { [string]$_ }) }
  switch ($act) {
    'activate' {
      [void][FreeHandCua.Win32]::Activate($h)
    }
    'click' {
      $s = @($step.screen); $sx = [int]$s[0]; $sy = [int]$s[1]
      $button = [string]$step.button; if (-not $button) { $button = 'left' }
      $count = [int]$step.count; if ($count -lt 1) { $count = 1 }
      if ($route -eq 'system') { [FreeHandCua.Win32]::SystemClick($h, $sx, $sy, $button, $count, $mods) }
      else { [FreeHandCua.Win32]::PostClick($h, $sx, $sy, $button, $count, $mods) }
    }
    'move' {
      $s = @($step.screen); [FreeHandCua.Win32]::SystemMove($h, [int]$s[0], [int]$s[1])
    }
    'drag' {
      $a = @($step.screen_from); $b = @($step.screen_to)
      if ($route -eq 'system') { [FreeHandCua.Win32]::SystemDrag($h, [int]$a[0], [int]$a[1], [int]$b[0], [int]$b[1], $mods) }
      else { [FreeHandCua.Win32]::PostDrag($h, [int]$a[0], [int]$a[1], [int]$b[0], [int]$b[1], $mods) }
    }
    'scroll' {
      $s = @($step.screen); $dir = [string]$step.direction; $amount = [int]$step.amount
      if ($route -eq 'system') { [FreeHandCua.Win32]::SystemScroll($h, [int]$s[0], [int]$s[1], $dir, $amount) }
      else { [FreeHandCua.Win32]::PostScroll($h, [int]$s[0], [int]$s[1], $dir, $amount) }
    }
    'type' {
      if ($route -eq 'system') { [FreeHandCua.Win32]::SystemText($h, [string]$step.text) }
      else { [FreeHandCua.Win32]::PostText($h, [string]$step.text) }
    }
    'paste' {
      if ($route -eq 'system') { [FreeHandCua.Win32]::SystemText($h, [string]$step.text) }
      else { [FreeHandCua.Win32]::PostText($h, [string]$step.text) }
    }
    'key' {
      $repeat = [int]$step.repeat; if ($repeat -lt 1) { $repeat = 1 }
      if ($route -eq 'system') { [FreeHandCua.Win32]::SystemKey($h, [string]$step.keys, $repeat) }
      else { [FreeHandCua.Win32]::PostKey($h, [string]$step.keys, $repeat) }
    }
    'invoke' {
      $el = Find-ByPath $h $step.path
      try {
        $pat = $el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
        $pat.Invoke()
      } catch { Fail 'UNSUPPORTED_ACTION' ('element does not support Invoke: ' + $_.Exception.Message) }
    }
    'set_value' {
      $el = Find-ByPath $h $step.path
      try {
        $pat = $el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        $pat.SetValue([string]$step.text)
      } catch { Fail 'UNSUPPORTED_ACTION' ('element does not support set_value: ' + $_.Exception.Message) }
    }
    default { Fail 'UNSUPPORTED_ACTION' ('unknown action ' + $act) }
  }
}

try {
  $here = Split-Path -Parent $MyInvocation.MyCommand.Path
  Add-Type -AssemblyName UIAutomationClient
  Add-Type -AssemblyName UIAutomationTypes
  Add-Type -AssemblyName System.Drawing
  Add-Type -AssemblyName System.Windows.Forms
  $dllPath = [string]$req.dll
  $loaded = $false
  if ($dllPath -and (Test-Path $dllPath)) {
    try { [Reflection.Assembly]::LoadFrom($dllPath) | Out-Null; $loaded = $true } catch { $loaded = $false }
  }
  if (-not $loaded) {
    Add-Type -Path @((Join-Path $here 'win32_base.cs'), (Join-Path $here 'win32_input.cs'), (Join-Path $here 'win32_pointer.cs'))
  }
  $cmd = [string]$req.cmd

  if ($cmd -eq 'list') {
    $items = New-Object System.Collections.ArrayList
    foreach ($h in [FreeHandCua.Win32]::TopWindows()) {
      $w = Get-WindowInfo $h
      if ($null -ne $w) { [void]$items.Add($w) }
    }
    Write-Out @{ ok = $true; windows = @($items) }
    exit 0
  }

  if ($cmd -eq 'observe') {
    $h = [FreeHandCua.Win32]::Handle([long]$req.hwnd)
    $w = Get-CurrentWindowInfo
    $b = $w.bounds
    $fullW = [int]($b[2] - $b[0]); $fullH = [int]($b[3] - $b[1])
    if ($fullW -le 0 -or $fullH -le 0) { Fail 'WINDOW_NOT_FOUND' 'the window has no visible area' }
    $bmp = New-Object System.Drawing.Bitmap($fullW, $fullH)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $hdc = $g.GetHdc()
    $ok = $false
    try { $ok = [FreeHandCua.Win32]::Print($h, $hdc, 2) } finally { $g.ReleaseHdc($hdc); $g.Dispose() }
    $mode = 'printwindow'
    if (-not $ok) {
      $bmp.Dispose()
      $bmp = New-Object System.Drawing.Bitmap($fullW, $fullH)
      $g = [System.Drawing.Graphics]::FromImage($bmp)
      try { $g.CopyFromScreen($b[0], $b[1], 0, 0, (New-Object System.Drawing.Size($fullW, $fullH))); $mode = 'screen' }
      catch { Fail 'DRIVER_ERROR' 'could not capture the window (PrintWindow and screen capture both failed)' }
      finally { $g.Dispose() }
    }
    $zx = 0; $zy = 0; $zw = $fullW; $zh = $fullH
    if ($null -ne $req.zoom) {
      $z = @($req.zoom)
      if ($z.Count -eq 4) { $zx = [int]$z[0]; $zy = [int]$z[1]; $zw = [int]$z[2]; $zh = [int]$z[3] }
    }
    if ($zx -lt 0 -or $zy -lt 0 -or $zw -le 0 -or $zh -le 0 -or ($zx + $zw) -gt $fullW -or ($zy + $zh) -gt $fullH) {
      Fail 'INVALID_ARGUMENT' ('zoom rectangle is outside the ' + $fullW + 'x' + $fullH + ' window')
    }
    $cropRect = New-Object System.Drawing.Rectangle($zx, $zy, $zw, $zh)
    $maxEdge = [int]$req.max_edge
    if ($maxEdge -lt 64) { $maxEdge = 1600 }
    $maxBytes = [int]$req.max_bytes
    if ($maxBytes -lt 1024) { $maxBytes = 2097152 }
    $scale = [Math]::Min(1.0, [double]$maxEdge / [double][Math]::Max($zw, $zh))
    while ($true) {
      $ow = [Math]::Max(1, [int][Math]::Round($zw * $scale))
      $oh = [Math]::Max(1, [int][Math]::Round($zh * $scale))
      $outBmp = New-Object System.Drawing.Bitmap($ow, $oh)
      $g2 = [System.Drawing.Graphics]::FromImage($outBmp)
      $g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
      $dest = New-Object System.Drawing.Rectangle(0, 0, $ow, $oh)
      $g2.DrawImage($bmp, $dest, $cropRect, [System.Drawing.GraphicsUnit]::Pixel)
      $g2.Dispose()
      $ms = New-Object System.IO.MemoryStream
      $outBmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
      $bytes = $ms.ToArray()
      $ms.Dispose(); $outBmp.Dispose()
      if ($bytes.Length -le $maxBytes -or ($ow -le 64 -and $oh -le 64)) { break }
      $scale = $scale * 0.85
    }
    [System.IO.File]::WriteAllBytes([string]$req.out, $bytes)
    $bmp.Dispose()
    $elements = @()
    if ([bool]$req.ax) { $elements = @(Get-AxTree $h ([int]$req.max_elements) ([int]$req.max_depth)) }
    Write-Out @{
      ok = $true; window = $w; image_size = @([int]$ow, [int]$oh); source_size = @([int]$fullW, [int]$fullH)
      crop = @([int]$zx, [int]$zy, [int]($zx + $zw), [int]($zy + $zh)); capture_mode = $mode; ax = @($elements)
    }
    exit 0
  }

  if ($cmd -eq 'consent') {
    $form = New-Object System.Windows.Forms.Form
    $form.Text = 'FreeHand Computer Use'
    $form.Width = 560; $form.Height = 310; $form.StartPosition = 'CenterScreen'; $form.TopMost = $true
    $form.FormBorderStyle = 'FixedDialog'; $form.MaximizeBox = $false; $form.MinimizeBox = $false
    $head = New-Object System.Windows.Forms.Label
    $head.Text = 'FreeHand wants to control desktop apps for this task.'
    $head.Left = 18; $head.Top = 16; $head.Width = 510; $head.Height = 24
    $head.Font = New-Object System.Drawing.Font($head.Font, [System.Drawing.FontStyle]::Bold)
    $who = New-Object System.Windows.Forms.Label
    $who.Text = 'Requested app: ' + [string]$req.app + $(if ($req.title) { ' - ' + [string]$req.title } else { '' })
    $who.Left = 18; $who.Top = 46; $who.Width = 510; $who.Height = 24
    $sess = New-Object System.Windows.Forms.Label
    $sess.Text = 'Session: ' + [string]$req.session
    $sess.Left = 18; $sess.Top = 70; $sess.Width = 510; $sess.Height = 22
    $sess.ForeColor = [System.Drawing.Color]::DimGray
    $all = New-Object System.Windows.Forms.CheckBox
    $all.Text = 'Allow all desktop apps for this task (one approval)'
    $all.Checked = $true; $all.Left = 18; $all.Top = 106; $all.Width = 510; $all.Height = 24
    $sys = New-Object System.Windows.Forms.CheckBox
    $sys.Text = 'Also allow mouse and keyboard takeover when needed'
    $sys.Left = 18; $sys.Top = 136; $sys.Width = 510; $sys.Height = 24
    $rem = New-Object System.Windows.Forms.CheckBox
    $rem.Text = 'Remember these choices for future tasks'
    $rem.Left = 18; $rem.Top = 166; $rem.Width = 510; $rem.Height = 24
    $ok = New-Object System.Windows.Forms.Button
    $ok.Text = 'Allow'; $ok.Left = 316; $ok.Top = 218; $ok.Width = 100
    $ok.DialogResult = [System.Windows.Forms.DialogResult]::OK
    $deny = New-Object System.Windows.Forms.Button
    $deny.Text = 'Deny'; $deny.Left = 428; $deny.Top = 218; $deny.Width = 100
    $deny.DialogResult = [System.Windows.Forms.DialogResult]::Cancel
    $form.Controls.AddRange(@($head, $who, $sess, $all, $sys, $rem, $ok, $deny))
    $form.AcceptButton = $ok; $form.CancelButton = $deny
    $res = $form.ShowDialog()
    $choice = 'deny'; if ($res -eq [System.Windows.Forms.DialogResult]::OK) { $choice = 'allow' }
    Write-Out @{ ok = $true; choice = $choice; allow_all = [bool]$all.Checked; system_input = [bool]$sys.Checked; remember = [bool]$rem.Checked }
    exit 0
  }

  if ($cmd -eq 'actions' -or $cmd -eq 'action') {
    $items = @($req)
    if ($cmd -eq 'actions') { $items = @($req.steps) }
    $results = New-Object System.Collections.ArrayList
    foreach ($step in $items) {
      $actName = [string]$step.action
      if ($actName -eq 'wait') {
        $ms = [int]$step.ms
        if ($ms -lt 0) { $ms = 0 }; if ($ms -gt 10000) { $ms = 10000 }
        Start-Sleep -Milliseconds $ms
        [void]$results.Add(@{ ok = $true; action = 'wait'; ms = $ms })
        continue
      }
      $sw = [System.Diagnostics.Stopwatch]::StartNew()
      try {
        Invoke-Step $step
        $sw.Stop()
        [void]$results.Add(@{ ok = $true; dispatched = $true; action = $actName; ms = [int]$sw.ElapsedMilliseconds })
      } catch {
        $msg = [string]$_.Exception.Message; $code = 'DRIVER_ERROR'
        if ($msg -match '^([A-Z_]+):') { $code = $Matches[1]; $msg = $msg.Substring($Matches[0].Length).Trim() }
        [void]$results.Add(@{ ok = $false; code = $code; message = $msg; action = $actName })
        break
      }
    }
    if ($cmd -eq 'action') {
      if ($results.Count -gt 0) { Write-Out $results[0] }
      else { Write-Out @{ ok = $false; code = 'DRIVER_ERROR'; message = 'no action ran' } }
    } else {
      Write-Out @{ ok = $true; results = @($results) }
    }
    exit 0
  }

  Fail 'INVALID_ARGUMENT' ('unknown command ' + $cmd)
} catch {
  $code = 'DRIVER_ERROR'
  $message = [string]$_.Exception.Message
  if ($message -match '^([A-Z_]+):') {
    $code = $Matches[1]
    $message = $message.Substring($Matches[0].Length).Trim()
  }
  Write-Out @{ ok = $false; code = $code; message = $message }
  exit 0
}

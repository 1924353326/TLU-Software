param(
    [Parameter(Mandatory=$true)][string]$CmdFile,
    [string]$Port = "COM11",
    [int]$Baud = 115200,
    [int]$WaitMs = 1800
)

$raw = [System.IO.File]::ReadAllText($CmdFile)
$raw = $raw -replace "`r`n", "`n"
$lines = $raw -split "`n" | Where-Object { $_.Trim() -ne "" }

$sp = New-Object System.IO.Ports.SerialPort($Port, $Baud, [System.IO.Ports.Parity]::None, 8, [System.IO.Ports.StopBits]::One)
$sp.ReadTimeout = 300
$sp.WriteTimeout = 3000
$sp.NewLine = "`r"
$sp.DtrEnable = $true
$sp.RtsEnable = $true

function Read-All([int]$ms) {
    $sb = New-Object System.Text.StringBuilder
    $end = (Get-Date).AddMilliseconds($ms)
    while ((Get-Date) -lt $end) {
        try {
            $chunk = $sp.ReadExisting()
            if ($chunk) { [void]$sb.Append($chunk) }
        } catch { }
        Start-Sleep -Milliseconds 40
    }
    return $sb.ToString()
}

try {
    $sp.Open()
    Start-Sleep -Milliseconds 200
    [void](Read-All 300)
    $sp.Write("`r")
    Start-Sleep -Milliseconds 400
    $probe = Read-All 600
    $out = New-Object System.Text.StringBuilder
    if ($probe -match "login:") {
        $sp.Write("root`r"); Start-Sleep -Milliseconds 600; [void](Read-All 400)
        $sp.Write("root`r"); Start-Sleep -Milliseconds 900; [void](Read-All 600)
    } else {
        [void]$out.Append($probe)
    }

    foreach ($line in $lines) {
        $sp.Write("$line`r")
        Start-Sleep -Milliseconds 300
        [void]$out.Append((Read-All $WaitMs))
    }
    Write-Output "=====OUTPUT====="
    Write-Output $out.ToString()
} finally {
    if ($sp.IsOpen) { $sp.Close() }
    $sp.Dispose()
}

#Requires -Version 5.1
# 一键停止本项目全部服务（只停端口上属于本项目的进程，不碰 Redis 系统服务）

$ErrorActionPreference = 'Continue'

$MYSQLADMIN = 'D:\develop\MySQL\mysql-8.4.9-winx64\bin\mysqladmin.exe'
$LOGDIR = 'D:\develop\Code\xianyu-auto-reply\scripts\desktop\logs'

function Test-Port([int]$port) {
    try {
        $c = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
        return ($null -ne $c)
    } catch {
        return $false
    }
}

Write-Host '=================================================='
Write-Host ' 停止闲鱼自动回复 + 票务查价 全部服务'
Write-Host '=================================================='
Write-Host ''

# MySQL 尽量优雅关闭，避免直接 kill 造成恢复检查
if (Test-Port 3306 -and (Test-Path $MYSQLADMIN)) {
    Write-Host '[停止] MySQL 3306（mysqladmin shutdown）...'
    & $MYSQLADMIN -u xianyu '-pxianyu@2026' -h 127.0.0.1 -P 3306 shutdown 2>$null | Out-Null
    $deadline = (Get-Date).AddSeconds(8)
    while ((Get-Date) -lt $deadline -and (Test-Port 3306)) {
        Start-Sleep -Milliseconds 500
    }
}

$targets = @(
    @{ Port = 3306;  Names = @('mysqld.exe'); Label = 'MySQL 3306' },
    @{ Port = 27017; Names = @('mongod.exe'); Label = 'MongoDB 27017' },
    @{ Port = 4000;  Names = @('node.exe');   Label = '票务查价 4000' },
    @{ Port = 8089;  Names = @('python.exe', 'pythonw.exe'); Label = '闲鱼后台 8089' },
    @{ Port = 8090;  Names = @('python.exe', 'pythonw.exe'); Label = '闲鱼消息 8090' },
    @{ Port = 8091;  Names = @('python.exe', 'pythonw.exe'); Label = '定时任务 8091' },
    @{ Port = 9000;  Names = @('node.exe');   Label = '管理页面 9000' }
)

foreach ($t in $targets) {
    if (-not (Test-Port $t.Port)) {
        Write-Host ("[跳过] {0} 没在运行" -f $t.Label)
        continue
    }
    $conns = Get-NetTCPConnection -State Listen -LocalPort $t.Port -ErrorAction SilentlyContinue
    $pids = @($conns.OwningProcess | Sort-Object -Unique)
    foreach ($procId in $pids) {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
        if ($null -eq $proc) { continue }
        if ($t.Names -notcontains $proc.Name) {
            Write-Host ("[保留] {0} 端口 {1} 上的进程 {2} 不属于本项目，未停止" -f $t.Label, $t.Port, $proc.Name)
            continue
        }
        try {
            Stop-Process -Id $procId -Force -ErrorAction Stop
            Write-Host ("[已停] {0}  PID={1}" -f $t.Label, $procId)
        } catch {
            Write-Host ("[失败] {0}：{1}" -f $t.Label, $_.Exception.Message)
        }
    }
}

Write-Host ''
Write-Host '---------------- 停止后状态 ----------------'
foreach ($t in $targets) {
    if (Test-Port $t.Port) {
        Write-Host ("  [仍在] {0}" -f $t.Label)
    } else {
        Write-Host ("  [已停] {0}" -f $t.Label)
    }
}
Write-Host ''
Write-Host 'Redis 6379 是系统服务，未改动。'
Write-Host '日志目录：' $LOGDIR

#Requires -Version 5.1
# 闲鱼自动回复 + 票务查价：一键启动全部服务（幂等 + 僵死自愈）
# 判定"是否已在运行"不只看端口：端口被占但健康探测不通 = 僵死进程，
# 校验进程名属于本项目后清理，再重新启动。避免"只开闲鱼、票务起不来"。

$ErrorActionPreference = 'Stop'

$ROOT    = 'D:\develop\Code\xianyu-auto-reply'
$TICKET  = 'D:\develop\Code\wx-cli-ticket'
$PY      = 'C:\Users\sg183\AppData\Local\Programs\Python\Python313\python.exe'
$MYSQLD  = 'D:\develop\MySQL\mysql-8.4.9-winx64\bin\mysqld.exe'
$MYSQLI  = 'D:\develop\MySQL\my.ini'
$MONGOD  = 'D:\develop\MongoDB\Server\9.0\bin\mongod.exe'
$MONGODB = 'D:\develop\Code\wx-cli-ticket\data\db'
$VITE    = "$ROOT\frontend\node_modules\vite\bin\vite.js"
$LOGDIR  = "$ROOT\scripts\desktop\logs"
$NODE    = (Get-Command node -ErrorAction SilentlyContinue).Source
if (-not $NODE) { $NODE = 'C:\Program Files\nodejs\node.exe' }

New-Item -ItemType Directory -Force -Path $LOGDIR | Out-Null

# 端口是否处于 LISTEN（可能被僵死进程占着，不能单独作为"活着"的依据）
function Test-Port([int]$port) {
    try {
        $c = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
        return ($null -ne $c)
    } catch {
        return $false
    }
}

# HTTP 健康探测：只要服务器给出 HTTP 响应（含 404/500）就算进程活着；
# 连接被拒 / 超时才算死。用 HttpWebRequest 可直接拿到状态码，不依赖 Invoke-WebRequest 的版本差异。
function Test-Http([string]$url) {
    try {
        $req = [Net.HttpWebRequest]::Create($url)
        $req.Timeout = 4000
        $req.ReadWriteTimeout = 4000
        $resp = $req.GetResponse()
        $resp.Close()
        return $true
    } catch [Net.WebException] {
        if ($null -ne $_.Exception.Response) {
            $_.Exception.Response.Close()
            return $true
        }
        return $false
    } catch {
        return $false
    }
}

# TCP 探测（数据库用，无 HTTP 端点）
function Test-Tcp([int]$port) {
    try {
        $c = New-Object Net.Sockets.TcpClient
        $iar = $c.BeginConnect('127.0.0.1', $port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(2000, $false)
        if ($ok -and $c.Connected) { $c.Close(); return $true }
        $c.Close()
        return $false
    } catch {
        return $false
    }
}

# 综合存活判断：端口在 + 健康端点通，才算真的活着
function Test-Alive($s) {
    if (-not (Test-Port $s.Port)) { return $false }
    switch ($s.HealthType) {
        'http' { return (Test-Http $s.Health) }
        'tcp'  { return (Test-Tcp $s.Port) }
        default { return $true }
    }
}

# 清理占用端口的僵死进程：只杀白名单内的本项目进程，绝不误伤别的程序。
# 返回 $true 表示可以重新启动；$false 表示有非本项目进程占了端口，跳过。
function Stop-StaleProcess($s) {
    $conns = Get-NetTCPConnection -State Listen -LocalPort $s.Port -ErrorAction SilentlyContinue
    $pids = @($conns.OwningProcess | Sort-Object -Unique)
    if ($pids.Count -eq 0) { return $true }
    foreach ($procId in $pids) {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction SilentlyContinue
        if ($null -eq $proc) { continue }
        if ($s.ProcNames -notcontains $proc.Name) {
            Write-Host ("[保留] 端口 {0} 上的 {1}(PID={2}) 不是本项目进程，未停止" -f $s.Port, $proc.Name, $procId)
            return $false
        }
        try {
            Stop-Process -Id $procId -Force -ErrorAction Stop
            Write-Host ("[清理] {0} 僵死进程 PID={1} ({2})" -f $s.Name, $procId, $proc.Name)
        } catch {
            Write-Host ("[失败] 清理 {0} PID={1}：{2}" -f $s.Name, $procId, $_.Exception.Message)
            return $false
        }
    }
    Start-Sleep -Seconds 2   # 等端口释放
    return $true
}

# Redis 是系统服务，通常常驻；这里不负责启停 Redis。
# 分两层启动：数据库先就绪，应用后启动。票务 4000 一起来就连 Mongo，
# 如果和 Mongo 同时抢跑，会 ECONNREFUSED 27017 直接退出（2026-12-10 踩过）。
$baseServices = @(
    @{ Name = 'MySQL 3306';    Port = 3306;  Exe = $MYSQLD; Args = @("--defaults-file=`"$MYSQLI`""); Cwd = 'D:\develop\MySQL'; HealthType = 'tcp';  ProcNames = @('mysqld.exe') },
    @{ Name = 'MongoDB 27017'; Port = 27017; Exe = $MONGOD; Args = @("--dbpath `"$MONGODB`"", '--bind_ip', '127.0.0.1'); Cwd = $TICKET; HealthType = 'tcp'; ProcNames = @('mongod.exe') }
)
$appServices = @(
    @{ Name = '票务查价 4000'; Port = 4000;  Exe = $NODE;  Args = @('server/src/index.js'); Cwd = $TICKET; HealthType = 'http'; Health = 'http://127.0.0.1:4000/';        ProcNames = @('node.exe') },
    @{ Name = '闲鱼后台 8089'; Port = 8089;  Exe = $PY;    Args = @('-u', 'main.py'); Cwd = "$ROOT\backend-web"; HealthType = 'http'; Health = 'http://127.0.0.1:8089/health'; ProcNames = @('python.exe', 'pythonw.exe') },
    @{ Name = '闲鱼消息 8090'; Port = 8090;  Exe = $PY;    Args = @('-u', 'main.py'); Cwd = "$ROOT\websocket";  HealthType = 'http'; Health = 'http://127.0.0.1:8090/health'; ProcNames = @('python.exe', 'pythonw.exe') },
    @{ Name = '定时任务 8091'; Port = 8091;  Exe = $PY;    Args = @('-u', 'main.py'); Cwd = "$ROOT\scheduler";  HealthType = 'http'; Health = 'http://127.0.0.1:8091/health'; ProcNames = @('python.exe', 'pythonw.exe') },
    @{ Name = '管理页面 9000'; Port = 9000;  Exe = $NODE;  Args = @("`"$VITE`"", 'preview', '--port', '9000', '--host', '127.0.0.1'); Cwd = "$ROOT\frontend"; HealthType = 'http'; Health = 'http://127.0.0.1:9000/'; ProcNames = @('node.exe') }
)

Write-Host '=================================================='
Write-Host ' 闲鱼自动回复 + 票务查价  一键启动'
Write-Host '=================================================='
Write-Host ''

function Start-Group([array]$group, [int]$waitSeconds) {
    foreach ($s in $group) {
        if (Test-Alive $s) {
            Write-Host ("[跳过] {0} 已在运行且健康" -f $s.Name)
            continue
        }
        if (Test-Port $s.Port) {
            # 端口被占但健康探测不通：僵死进程，先安全清理
            Write-Host ("[修复] {0} 端口 {1} 被占但无响应，判定僵死，尝试清理" -f $s.Name, $s.Port)
            if (-not (Stop-StaleProcess $s)) { continue }
        }
        if (-not (Test-Path $s.Exe)) {
            Write-Host ("[失败] {0}：找不到程序 {1}" -f $s.Name, $s.Exe)
            continue
        }
        if (-not (Test-Path $s.Cwd)) {
            Write-Host ("[失败] {0}：找不到目录 {1}" -f $s.Name, $s.Cwd)
            continue
        }
        $key = $s.Name -replace '[^0-9A-Za-z]+', '-'
        $out = Join-Path $LOGDIR ($key + '.out.log')
        $err = Join-Path $LOGDIR ($key + '.err.log')
        try {
            $proc = Start-Process -FilePath $s.Exe -ArgumentList $s.Args -WorkingDirectory $s.Cwd `
                -WindowStyle Hidden -RedirectStandardOutput $out -RedirectStandardError $err -PassThru
            Write-Host ("[启动] {0}  PID={1}" -f $s.Name, $proc.Id)
        } catch {
            Write-Host ("[失败] {0}：{1}" -f $s.Name, $_.Exception.Message)
        }
    }
    $deadline = (Get-Date).AddSeconds($waitSeconds)
    foreach ($s in $group) {
        while ((Get-Date) -lt $deadline -and -not (Test-Alive $s)) {
            Start-Sleep -Milliseconds 500
        }
    }
}

Write-Host '--- 第 1 层：数据库（等就绪后再起应用） ---'
Start-Group $baseServices 40
Write-Host ''
Write-Host '--- 第 2 层：应用服务 ---'
Start-Group $appServices 40

Write-Host ''
Write-Host '---------------- 当前状态 ----------------'
$allUp = $true
foreach ($s in ($baseServices + $appServices)) {
    if (Test-Alive $s) {
        Write-Host ("  [OK]   {0}" -f $s.Name)
    } else {
        Write-Host ("  [DOWN] {0}  <-- 请查看日志 {1}" -f $s.Name, $LOGDIR)
        $allUp = $false
    }
}
if (Test-Port 6379) {
    Write-Host '  [OK]   Redis 6379'
} else {
    Write-Host '  [DOWN] Redis 6379（系统服务没起，请手动启动 Redis）'
    $allUp = $false
}

Write-Host ''
Write-Host '日志目录：' $LOGDIR
Write-Host '管理后台：http://127.0.0.1:9000'
Write-Host '票务后台：http://127.0.0.1:4000'

if ($allUp) {
    Write-Host ''
    Write-Host '全部服务已就绪，正在打开票务后台 + 闲鱼管理后台...'
    Start-Process 'http://127.0.0.1:4000'
    Start-Process 'http://127.0.0.1:9000'
} else {
    Write-Host ''
    Write-Host '有服务没起来：先看上面标 DOWN 的项，再去看日志目录里的 .err.log。'
}

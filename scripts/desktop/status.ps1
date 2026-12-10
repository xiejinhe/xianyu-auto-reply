#Requires -Version 5.1
# 查看项目服务状态 + 三条报价基准是否仍然正确

$ErrorActionPreference = 'Continue'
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
Write-Host ' 服务状态检查'
Write-Host '=================================================='
Write-Host ''

$ports = @(
    @{ Port = 3306;  Label = 'MySQL 数据库' },
    @{ Port = 6379;  Label = 'Redis 缓存' },
    @{ Port = 27017; Label = 'MongoDB 票务数据' },
    @{ Port = 4000;  Label = '票务查价';        Health = 'http://127.0.0.1:4000/' },
    @{ Port = 8089;  Label = '闲鱼后台 API';    Health = 'http://127.0.0.1:8089/health' },
    @{ Port = 8090;  Label = '闲鱼消息 websocket'; Health = 'http://127.0.0.1:8090/health' },
    @{ Port = 8091;  Label = '定时任务 scheduler'; Health = 'http://127.0.0.1:8091/health' },
    @{ Port = 9000;  Label = '管理页面';        Health = 'http://127.0.0.1:9000/' }
)
foreach ($p in $ports) {
    if (-not (Test-Port $p.Port)) {
        Write-Host ("  [DOWN] {0,-22} : {1}" -f $p.Label, $p.Port)
        continue
    }
    # 端口在但健康探测不通 = 僵死，标 STALE 提醒（一键启动脚本会自动清理重启）
    $alive = $true
    if ($p.Health) {
        try {
            $req = [Net.HttpWebRequest]::Create($p.Health)
            $req.Timeout = 3000; $req.ReadWriteTimeout = 3000
            $r = $req.GetResponse(); $r.Close()
        } catch [Net.WebException] {
            if ($null -ne $_.Exception.Response) { $_.Exception.Response.Close() } else { $alive = $false }
        } catch { $alive = $false }
    }
    if ($alive) {
        Write-Host ("  [UP]   {0,-22} : {1}" -f $p.Label, $p.Port)
    } else {
        Write-Host ("  [STALE]{0,-22} : {1}  僵死，跑 ①启动 会自动修复" -f $p.Label, $p.Port)
    }
}

Write-Host ''
Write-Host '---------------- HTTP 健康 ----------------'
foreach ($u in @('http://127.0.0.1:8089/health', 'http://127.0.0.1:8090/health', 'http://127.0.0.1:9000/')) {
    try {
        $r = Invoke-WebRequest -Uri $u -UseBasicParsing -TimeoutSec 6
        Write-Host ("  [OK]   {0}  HTTP {1}" -f $u, $r.StatusCode)
    } catch {
        Write-Host ("  [FAIL] {0}  {1}" -f $u, $_.Exception.Message)
    }
}

Write-Host ''
Write-Host '---------------- 报价基准（票务 4000） ----------------'
$cases = @(
    @{ Name = '容祖儿 20号980'; Template = 'a7c3764dac0eb27e7a8d90bd'; Q = '20号980多少钱'; Expect = '¥1,400' },
    @{ Name = '容祖儿 21号980'; Template = 'a7c3764dac0eb27e7a8d90bd'; Q = '21号980';       Expect = '没有（level=no）' },
    @{ Name = '蔡徐坤 29号1988内场'; Template = 'fc3958be74439bdc4795a242'; Q = '29号1988内场'; Expect = '¥3,800 / 6区' }
)
foreach ($c in $cases) {
    $body = @{ templateId = $c.Template; question = $c.Q } | ConvertTo-Json
    $bytes = [Text.Encoding]::UTF8.GetBytes($body)
    try {
        $r = Invoke-RestMethod -Uri 'http://127.0.0.1:4000/api/ask' -Method Post -Body $bytes -ContentType 'application/json; charset=utf-8' -TimeoutSec 12
        $price = if ($null -ne $r.quote) { '¥' + $r.quote.unit } else { '无报价' }
        Write-Host ("  {0,-20} => level={1,-6} {2,-10} 期望：{3}" -f $c.Name, $r.level, $price, $c.Expect)
    } catch {
        Write-Host ("  {0,-20} => 请求失败：{1}" -f $c.Name, $_.Exception.Message)
    }
}

Write-Host ''
Write-Host '日志目录：' $LOGDIR
Write-Host '管理后台：http://127.0.0.1:9000'

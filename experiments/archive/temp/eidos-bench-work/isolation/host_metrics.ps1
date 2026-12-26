$ErrorActionPreference='Stop'
Get-Counter -Counter '\PhysicalDisk(*)\Avg. Disk sec/Read','\PhysicalDisk(*)\Avg. Disk sec/Write','\PhysicalDisk(*)\Avg. Disk sec/Transfer','\PhysicalDisk(*)\Current Disk Queue Length','\PhysicalDisk(*)\Disk Bytes/sec','\Processor(_Total)\% Processor Time','\System\Processor Queue Length' -SampleInterval 1 -Continuous | ForEach-Object {
 [pscustomobject]@{type='host_metrics';utc=([DateTimeOffset]$_.Timestamp).ToUnixTimeMilliseconds()/1000.0;values=@($_.CounterSamples | ForEach-Object {[pscustomobject]@{path=$_.Path;value=$_.CookedValue}})} | ConvertTo-Json -Depth 4 -Compress
}


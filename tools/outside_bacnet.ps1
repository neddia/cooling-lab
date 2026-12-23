# Talks to the lab over BACnet from Windows, the way a BACnet browser does.
#   powershell -ExecutionPolicy Bypass -File outside_bacnet.ps1 [-Port 47809]
param([int]$Port = 47809)
$u = New-Object Net.Sockets.UdpClient 0
$u.Client.ReceiveTimeout = 2500
function Send([byte[]]$b) { [void]$u.Send($b, $b.Length, "127.0.0.1", $Port) }
function Receive { $e = New-Object Net.IPEndPoint ([Net.IPAddress]::Any), 0; try { , $u.Receive([ref]$e) } catch { $null } }

# 1. Register-Foreign-Device for 60 seconds
Send @(0x81, 5, 0, 6, 0, 60)
$r = Receive
"Register as foreign device: " + $(if ($r -and $r[1] -eq 0 -and $r[5] -eq 0) { "accepted" } else { "FAILED" })

# 2. Who-Is to every network, broadcast on our behalf by the BBMD
Send @(0x81, 9, 0, 12, 1, 0x20, 0xff, 0xff, 0, 0xff, 0x10, 8)
$found = @{}
while ($r = Receive) {
  for ($i = 0; $i -lt $r.Length - 6; $i++) {
    # An I-Am holds 10 00 C4 then the device id
    if ($r[$i] -eq 0x10 -and $r[$i + 1] -eq 0 -and $r[$i + 2] -eq 0xC4) {
      $id = (([int]$r[$i + 4] -band 0x3f) -shl 16) + ([int]$r[$i + 5] -shl 8) + $r[$i + 6]
      $n = if ($r[1] -eq 4) { 10 } else { 4 }   # where the network layer starts
      if ($r[$n + 1] -band 8) { $len = $r[$n + 4]; $found[$id] = $r[($n + 2)..($n + 4 + $len)] } else { $found[$id] = $null }
    }
  }
}
"Devices found by broadcast: " + (($found.Keys | Sort-Object) -join ", ")

# 3. Read the cold aisle temperature (device 1100, analog-input 1), through the router
$route = $found[1100]
if ($route) {
  $npdu = @(1, 0x24) + $route + @(0xff)
  $apdu = @(0, 5, 1, 12, 0x0c, 0, 0, 0, 1, 0x19, 0x55)
  $len = 4 + $npdu.Length + $apdu.Length
  Send (@(0x81, 0x0a, 0, $len) + $npdu + $apdu)
  $r = Receive
  for ($i = 0; $r -and $i -lt $r.Length - 4; $i++) {
    if ($r[$i] -eq 0x3e -and $r[$i + 1] -eq 0x44) {
      "HALL.A_CAT read from Windows: {0:N1} F" -f [BitConverter]::ToSingle(@($r[$i + 5], $r[$i + 4], $r[$i + 3], $r[$i + 2]), 0)
    }
  }
} else { "HALL (1100) not found, so nothing to read" }

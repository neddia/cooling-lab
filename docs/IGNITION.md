# Ignition as a second client

Ignition is widely used SCADA software. Here its official gateway runs in the free trial mode and reads the same controller as this project's own screen.

```
Devices --BACnet/IP, Modbus TCP--> Controller --OPC UA--> Site server --> this project's screen
                                              --OPC UA--> Ignition gateway
```

It never talks to the devices: it has no BACnet or Modbus driver loaded, and Docker keeps it off their network. Its connection is read-only.

This part of the project is the gateway and its connection. The repo has no Ignition operator screens.

## Start it

1. In `.env`, set the Ignition lines from `.env.example`. `ACCEPT_IGNITION_EULA=Y` means you accept the [licence](https://inductiveautomation.com/ignition/license).
2. `python3 tools/ignition.py up`
3. Open <http://127.0.0.1:8088> and log in as `admin` with `IGNITION_ADMIN_PASSWORD`.
4. Go to **Connections > OPC > Connections**. `Cooling Lab Controller` should say Connected.

Live data stops after two hours in trial mode, until you press **Reset Trial**. The gateway needs about 1 GB of memory. `python3 tools/ignition.py stop` stops it.

## What was tested

With version 8.3.11 and tags on the controller's points:

| Action | What the gateway did |
|---|---|
| `docker compose stop crah-1` | Within 5 to 7 s, CRAH-1's tags kept their last value but turned `Uncertain_LastKnownValue`. CRAH-2 stayed Good. |
| `docker compose stop controller` | Every tag turned Uncertain within about 2 s |
| Either one, while an alarm is active | The alarm stayed active. Lost data did not clear it. |
| Write to any command tag | Refused: `Bad_ReadOnly` |

# Conveyor PWM bench review

This optional build is for an oscilloscope on a disconnected output. Keep the driver, motor and stopper isolated. The default diagnostic build and the existing Playground installer leave this feature off. The ordinary diagnostic firmware still exposes the original raw PWM variables.

The expansion's VPWM supply and the driver's logic input limits are different specifications. A measured HIGH level alone does not verify the supply range, signal reference, transient peaks, direction, current limits or the physical stop circuit. Resolve these with the lab before connecting a load.

## Interface for review

Build parameters `BENCH_PWM_PORT` (3 or 4) and `BENCH_PWM_PERIOD_US` (whole microseconds) must both be specified for the test firmware. Neither is inferred. Keep the headers beside the sketch. The bench build removes the raw PWM3 and PWM4 nodes. Recheck all node IDs after a firmware change. Only the two lab-specific interface variables below use fixed IDs.

OpenFactory variable definitions for the isolated bench build, under the device connector's variables mapping:

```yaml
pwm_bench_request:
  node_id: ns=1;i=61001
  tag: ConveyorBenchRequest
  access_level: rw
pwm_bench_status:
  node_id: ns=1;i=61002
  tag: ConveyorBenchStatus
  access_level: ro
```

The web test mode requires real station mode, `UNLOADED_PWM_REVIEW=1`, the existing private local review link mechanism with a fresh session key, and the R4 review flag off. Both modes together lock commands. The browser only submits a duty and a ticket on a deliberate click. The regular monitoring and simulation modes cannot submit scope requests.

Each UInt32 status has a ticket in the upper bits and requested duty in the low seven bits. A zero status means unavailable. A nonzero ticket with zero duty means ready. A start must match the current ticket with duty from 1 through 100. A zero request cancels the pulse. The main loop expires a pulse after two seconds, subject to scheduler and I/O latency. It rejects repeated starts during a pulse and rotates the ticket after stopping. Tickets limit stale commands within a boot and are not authentication. Keep the control network isolated.

## What still needs a bench check

- Compile with the installed Arduino OPTA core and library versions. Verify startup with both channels LOW and the motor driver disconnected.
- Confirm the inactive channel stays LOW and verify the selected period, HIGH level, duty, manual stop and local timeout on the oscilloscope. Check loss of communication, stale requests, controller reset and expansion loss separately.
- Status is the last controller report. Cached reports can be stale. A blocked loop, failed bus or latched expansion can defeat software stopping. An independent means of removing drive energy is necessary. Do not use this build for powered conveyor operation.

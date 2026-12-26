# One work order for one bottle

A work order describes the product the customer wants. It travels with
one ID so the dispatcher, station and customer can refer to the same job.
The offline implementation validates, previews and registers a request.
The regular deployment offers recipe previews. Demo 5 adds explicit submission
to a virtual station in a separate local website.

## Demo 1. Validate LAB-001 offline

From the root of the liquid personalization repository, run these commands
in Bash with Python 3.11 or newer. They require no services or equipment.

```bash
PYTHONPATH=src python -B -m unittest discover -s tests -p 'test_work_order.py'
PYTHONPATH=src python -B examples/work_order_demo.py
```

The [demo](../examples/work_order_demo.py) constructs an order using the
customer form's field names and compares it with [LAB-001](../examples/LAB-001.json).
It then serializes and reads the order again. A pass confirms the same
product request survived both conversions. It sends no HTTP request.

## Version 1

| Field | Example | Rule |
|---|---|---|
| schema_version | 1 | Integer version of the message |
| order_id | LAB-001 | Case-sensitive ID, 1 to 64 characters, starts with an ASCII letter or digit, then letters, digits, underscores or hyphens |
| volume_ml | 250 | Integer millilitres, one of 100, 250 or 500 from the current menu |
| color_hex | #33AAFF | Six hexadecimal digits after #, stored in uppercase |
| label_text | Sample 1 | One printable line, trimmed and nonblank |

The application supplies the ID separately from the three customer fields.
LAB-001 is a fixed example. The ID format is a software convention. Menu
sizes do not establish the physical capacity of a station. A JSON message
must contain exactly these five fields, each once. An order cannot select
a device, a control architecture or a role.

[WorkOrder](../src/liquid_personalization_app/work_order.py) converts the form's
volume string to an integer and maps color to color_hex. Its preview uses the
existing [recipe calculation](../src/liquid_personalization_app/recipe.py).
For LAB-001 the rgb-base-v1 estimate is 21.43 mL red, 71.43 mL green,
107.14 mL blue and 50.00 mL base. This model estimates quantities. Actual
colour matching, dispensing and labelling remain unverified.

## Demo 2. Register one order and retry it

From the same repository root, run the register tests and the offline demo.

```bash
PYTHONPATH=src python -B -m unittest discover -s tests -p 'test_order_register.py'
PYTHONPATH=src python -B examples/order_register_demo.py
```

A separate Python process registers LAB-001 in a temporary SQLite file
and exits. The parent reopens the file, verifies the receipt and exercises
both retry cases. The demo removes the temporary database when it finishes.

| Request | Expected outcome |
|---|---|
| New ID | Save one record with status RECEIVED, UTC time, normalized request, recipe and recipe version |
| Same ID and same normalized product | Return the stored record and current status without recalculating the recipe |
| Same ID and different volume, colour or label | Raise OrderConflict and preserve the original |
| Different ID and same product | Register a separate order |

[OrderRegister](../src/liquid_personalization_app/order_register.py) uses
the order ID as the database primary key. A write transaction covers both
lookup and insertion. Concurrent submissions to the same local file therefore
cannot both create the same ID. Registration errors propagate to the caller.
Use get(order_id) for read-only status queries. An unknown ID returns None.

## Storage and identity

RECEIVED means the request was saved. It says nothing about station
acceptance or physical execution. The regular website stays preview-only.
The future submit action must reuse the same ID across retries. A fresh
ID on each click could create multiple orders for the same intended bottle.

The register requires the same database file across runs. An application
deployment needs persistent storage outside the disposable container.
Opening a new path initializes an empty register. A missing file during a
request raises an error. A temporary demo database is unsuitable for live use.

## Demo 3. Dispatch one FillBottle request

The manufacturing execution system (MES) decides whether the one configured
station can take a registered order. The station will decide how to fill it.
The [demo station](../examples/mes_dispatch_demo.py) records requests and
acknowledges them in memory. It has no actuator, PLC or OpenFactory connection.

Run from the repository root. The example removes its temporary database on exit.

```bash
PYTHONPATH=src python -B -m unittest discover -s tests -p 'test_mes_dispatch.py'
PYTHONPATH=src python -B examples/mes_dispatch_demo.py
```

| Order | Decision | Station calls so far |
|---|---|---|
| LAB-001, 250 mL | Station accepts the request | 1 |
| LAB-001 after reopening the database | Return the saved decision | 1 |
| LAB-002, 500 mL | Reject the unsupported size | 1 |
| LAB-003, 250 mL | Leave it RECEIVED while LAB-001 occupies the station | 1 |

The demo station advertises only 250 mL and rgb-base-v1. The menu allows
more sizes. These are example capabilities, independent of lab equipment.
The request includes label text as product data. The demo does not verify
labelling, colour, bottle presence or dispensed volume.

### Follow the handoff

1. [dispatch](../src/liquid_personalization_app/mes.py) takes an existing
   order ID. The application provides the station independently of the order.
2. [OrderRegister](../src/liquid_personalization_app/order_register.py) checks
   the saved order against the station's advertised sizes and recipe versions
   and reserves the single slot in SQLite. The reservation commits before
   calling the station. The station ID, decision time and note survive reopening.
3. The MES hands over a FillBottle request with the original order and stored
   recipe. Only a matching order ID, station ID and Boolean decision can
   acknowledge or decline it. No motor or pump operations appear in the MES.

### What a retry can do

- RECEIVED means the order has no assignment yet. A busy station leaves it
  here until another explicit dispatch attempt. There is no background worker.
- DISPATCHING means a reservation exists. If interrupted, the request might
  have reached the station. A restart cannot establish that from SQLite alone.
- ACCEPTED means the station acknowledged the job. The slot remains occupied.
- REJECTED means the capability check failed or the station explicitly declined.
  The saved note distinguishes these cases. A rejected job holds no slot.
- UNKNOWN means an acknowledgement was invalid or a station call failed.
  The original exception propagates after the register records the uncertainty.

A retry cannot resend a reserved job. Unresolved DISPATCHING and UNKNOWN
states block further work until reconciled. This favours avoiding duplicate
requests over automatic recovery, even if a crash happened before sending.
All callers must use the same database. There is no guarantee of exactly
one physical fill. Demo 4 adds a virtual station and verifies its result. Recovery of uncertain
physical outcomes remains open.

## Demo 4. Follow one virtual bottle

**Question.** Can a registered order reach a simulated filling station, and
does the station withhold dispensing when there is no bottle?

Use the sibling repositories openfactory-liquid-personalization on
feat/manufacturing-work-orders and openfactory-digital-twin on
feat/integrated-virtual-station (tested with 476f261). Start Docker and
open a Bash terminal at the liquid application repository root. The local
opcua-gateway:latest image must already contain asyncua and OpenFactory.

```bash
PYTHONPATH=src python -B -m unittest discover -s tests -p 'test_fill_station.py'
bash scripts/run_virtual_fill.sh
```

The [launcher](../scripts/run_virtual_fill.sh) copies selected working files
from both repositories into a disposable container. It disables external
networking and uses no host mounts. No lab services, physical equipment or
published ports are needed. A missing image or sibling file stops the run.
Encryption warnings can appear on this isolated loopback server.

| Test | Expected status | What we verify |
|---|---|---|
| LAB-001 with a bottle | COMPLETE | The bottle passes I1, stops at I2, fills to 250 mL in five 50 mL steps and ends with belt and pump off. |
| LAB-002 without a bottle | FAULT | I2 stays clear, no pump-on command is issued, volume stays at zero and the belt is stopped after the scan limit. |

Each trial uses a fresh virtual plant. Both orders share one temporary
register. The second order can run only after the first has released the
station. The second ID is local to this demo and uses the same 250 mL request.
The limit of nine scans for 250 mL is a test assumption, not a physical timeout.

### Follow the code

1. [The demo](../examples/virtual_fill_demo.py) reads LAB-001.json and calls
   register and dispatch. The MES hands a FillBottle request to the station.
2. [FillStationApp](../src/liquid_personalization_app/fill_station.py) checks
   the saved order and recipe, then claims the accepted job as RUNNING.
   The [register](../src/liquid_personalization_app/order_register.py) commits
   the claim before the execution backend can act.
3. The virtual backend builds the server using the twin's simulation/station_opcua.py.
   The app-led FillController reads I2, stops the belt and starts and stops
   pumping through an OPC UA client. The twin models equipment response.
   The demo checks reported presence and volume against the model at each scan.
4. The station matches the report to the order and station IDs. Completion
   requires the target volume, valid position, both outputs off and no fault.
   The register saves status, UTC timestamps and scan evidence. The demo
   reopens it to check the history and retry each order before cleanup.

### Limits

COMPLETE refers to the virtual volume operation only. Colour and label
travel in the request. The model has one pump and cannot demonstrate
colour mixing, printing or a physical fill. The ID stays in the app and
register. Only equipment signals cross OPC UA. The MES and station run
in one Python process with a test-controlled simulation clock. The website,
OpenFactory gateway and automatic recovery are outside this example.

FAULT and UNKNOWN keep the station occupied. A crash can also leave an
ACCEPTED or RUNNING order in the register. Reconcile those orders before
further operation. The demo deletes its temporary database on exit, so
it provides no long-term archive or protection across separate demo runs.

## Demo 5. Submit a virtual fill from the website

**Question.** Can a customer specify a product and see what happened to that
order without choosing a controller or sending commands to equipment?

Use the VS Code Bash terminal in the liquid personalization repository on
`feat/manufacturing-work-orders`. Keep the digital twin repository beside it
on `feat/integrated-virtual-station`. The launcher also opens the operator site for Demo 6 on port 14027.
Docker needs the existing local images
`liquid-personalization-app:lab-20261102` and `opcua-gateway:latest`.
The launcher copies selected files from both working trees at startup.
No lab equipment or running OpenFactory services are needed.

```bash
bash scripts/customer_demo.sh
docker exec -w /tmp ofa-customer-web python -B -m unittest discover -s tests -p 'test_customer_orders.py'
```

1. Open [the customer website](http://127.0.0.1:14026/). In a dev container,
   forward port 14026 from the VS Code Ports tab if needed. Use the same
   forwarded address throughout the demo so the browser keeps its cookie.
2. Leave Sample 1, #33AAFF and 250 mL selected. Click **Preview recipe**.
   Note the ID. Refreshing this page leaves the order unsubmitted.
3. Click **Submit virtual fill**. The receipt keeps the same ID and checks
   for updates every three seconds. Fast jobs can skip intermediate states
   on screen. Expect **COMPLETE**, 250 mL simulated, conveyor stopped and pump off.
4. Refresh the receipt and reopen it through **My orders**. Both actions
   display the stored result. A new preview creates a different ID, even
   for an identical product.
5. After the last order finishes, stop the demo. Restart with the same
   launch command to see recent receipts in this browser.

```bash
bash scripts/customer_demo.sh stop
```

### Where to look

- [Customer routes](../src/liquid_personalization_app/customer.py) validate the
  product and hold one draft in a signed browser session. The demo limits labels
  to 80 characters. Only the explicit submit action registers an order.
  Repeated submissions of that ID share one record.
- [The worker](../examples/customer_worker.py) selects the oldest eligible
  request. The MES dispatches FillBottle to a single app-led virtual station
  using the [Demo 4 backend](../examples/virtual_fill_demo.py) with a bottle.
  Only equipment signals travel over local OPC UA. The worker has no external
  network. The web process and worker share a SQLite register in Docker volume
  `ofa-customer-orders-v1`. This demo bypasses the OpenFactory gateway.
- [The receipt](../src/liquid_personalization_app/templates/order_status.html)
  reads the stored report. COMPLETE covers virtual volume only. Mixing and
  printing remain proposed steps. The signed session retains the latest ten
  receipt links. Use sample data on this local development server.

### If a receipt stays pending

Keep the order ID. Check `docker logs --tail 30 ofa-customer-twin` and
`docker logs --tail 30 ofa-customer-web`. A FAULT, an UNKNOWN outcome or
an interrupted reservation or run holds the queue for review. Restarting
does not replay claimed jobs. Unclaimed RECEIVED orders remain eligible.
Stopping the demo keeps the register and session key. Stop and start again
after source changes to refresh the copied files.

## Demo 6. Review the same order at the fill station

**Question.** How can an operator verify what the virtual station actually
did for a customer's request? Both pages use one order ID. The station
report supplies the observed volume independently of the requested target.

Start both sites from the same repository and terminal as Demo 5. The
tests use temporary databases and leave your demo orders alone.

```bash
bash scripts/customer_demo.sh
docker exec -w /tmp ofa-customer-web python -B -m unittest discover -s tests -p 'test_*.py'
docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}Operator volume writable = {{.RW}}{{end}}{{end}}' ofa-fill-operator
```

Expect 28 passing tests and `Operator volume writable = false`. If a page
is unreachable from Windows, forward both ports in the VS Code Ports tab.

1. Open the [operator view](http://127.0.0.1:14027/) and the
   [customer website](http://127.0.0.1:14026/) side by side. The operator
   sees the last submitted order or an empty register.
2. Preview a 250 mL bottle with a distinctive label. The preview is private
   to the customer. The operator page should still show its previous state.
3. Submit the virtual fill once. The operator page checks the latest order
   every five seconds. Match the order ID, label and target on both pages.
4. Verify COMPLETE and 250 mL recorded. In the station record, find the
   bottle at I1 with the belt on, then at I2 with the belt off. The five
   doses add 50 mL each. The pump is off at 250 mL. These are stored
   simulation steps. They appear together after the run.
5. Select **Keep this order open**. Submit a new 100 mL order. The pinned
   page keeps the 250 mL result. **Follow latest order** shows the new ID
   and 100 mL. Refreshing either receipt never requests another fill.

After all work finishes, run `bash scripts/customer_demo.sh stop`. The
launcher stops all three demo containers and retains the order volume.

### What the operator can verify

[The reader](../src/liquid_personalization_app/operator_view.py) loads one
SQLite snapshot of the order, dispatch and execution history. A missing
report means unconfirmed volume. Zero is shown only when reported. The
last scan may precede shutdown, so the final output states are separate.
The bottle position is model state. I2 is the normalized presence signal.

[The operator server](../examples/operator_web.py) has no command routes.
Its container mounts the volume read-only and SQLite opens it in read-only
mode. It can inspect orders across customer sessions. Keep both sites local
and use sample data only. This demo has no operator authentication, live
equipment connection, color mixing or printing. It uses the same app-led
virtual backend as Demo 4. No new latency measurement is involved.

## Demo 7. Compare control for one customer order

**Question.** Can we keep the product request unchanged while moving the
decisions about the belt and pump between an application and a simulated PLC?

Use the same two repositories and Docker images as Demo 5. The twin branch
must include `examples/fill_request.yml`. If you have just updated the code,
finish any active order and stop the old demo before starting the new one.

1. In the liquid personalization repository, run `bash scripts/customer_demo.sh`.
2. Submit a 250 mL bottle on the [customer site](http://127.0.0.1:14026/).
   Wait for COMPLETE and keep its ID. A previous completed order also works.
3. Run the comparison in the same terminal. The default is the newest
   submission. If it has not completed, the command stops.

```bash
bash scripts/customer_demo.sh compare
```

4. Open the order URL printed in the terminal. The [operator site](http://127.0.0.1:14027/)
   shows the latest order automatically. Refresh an already pinned order.
   Match the ID with the customer receipt. Inspect **Who controlled the fill?**
   and the original station record below it.
5. To compare a specific order, append its full ID after `compare`. To end
   the demo, run `bash scripts/customer_demo.sh stop`.

| Mode | Start belt | Stop belt at I2 | Start pump | Stop pump | Example volume |
|---|---|---|---|---|---|
| App | App | App | App | App | 250 mL |
| PLC | PLC | PLC | PLC | PLC | 250 mL |
| Hybrid | App | PLC | App | App | 250 mL |

The product still specifies volume, color and label. It contains no
controller selection. The ordinary customer worker runs one app-led fill.
The extra trials are connected virtual replays of the same saved FillBottle
request. They bypass a second MES dispatch. Each uses a fresh station with
the same sensor mapping, 50 mL dose and order interface. Only total volume
is simulated. The model does not mix colors or print labels.

### Follow the evidence

- [The comparison](../examples/compare_customer_order.py) opens the order
  register read-only. It checks the completion report, product and saved
  recipe before reconstructing the request.
- [The virtual backend](../examples/virtual_fill_demo.py) runs the twin's
  `simulation/fill_control.py` twice per trial, once per role in a shared
  Python process. The app uses an OPC UA client. The simulated PLC uses
  station-side nodes. In PLC mode the app sends the volume once and reads
  completion. In Hybrid the PLC stops the belt before the app starts filling.
- [The evidence checks](../src/liquid_personalization_app/control_comparison.py)
  verify both write histories, bottle position, I2 presence, every volume
  increment, and the final output states. The operator table derives the
  owners from recorded writes. The result establishes connected behavior
  under these assumptions. It does not establish outage behavior, physical
  performance or which architecture is best.

The comparison container has external networking disabled. Successful
results are saved separately in volume `ofa-fill-comparisons-v1` under
`comparisons/<order_id>.json`. The operator mounts this volume read-only.
Repeating the command replaces that order's last verified comparison only
after all modes pass. A failed attempt leaves the earlier result in place.
Check the displayed verification date. The order register and original
receipt stay unchanged.

## Demo 8. Replay an interruption for one order

**Question.** If the controller app loses contact, can the station still
position the bottle, stop the pump at the target and report completion?

Use the two working trees from Demo 7, including the matching update to
`examples/fill_ownership.py` in the twin. Run both commands in the liquid
personalization repository. Use the most recent completed submission or
append a specific completed order ID after `interruptions`. A pending
latest submission blocks the default replay.

```bash
bash scripts/customer_demo.sh
bash scripts/customer_demo.sh interruptions
```

1. Wait for **15 traces verified**. Open the printed operator link.
2. Match the receipt ID and target. Under **What happened when the app lost
   contact?**, compare the two points where the OPC UA session closed.
3. Expand **Controller app exited** and **Connected baseline**. Look at
   the bottle, outputs and volume separately from **App confirmed**.
4. Check the original receipt. The comparison reads the order register
   without submitting another order. Run `bash scripts/customer_demo.sh stop`
   when finished.

### Example with a 500 mL order

| Interruption | App | Simulated PLC | Hybrid |
|---|---|---|---|
| None | 500 mL, outputs off | 500 mL, outputs off | 500 mL, outputs off |
| At I1 | Bottle exits, belt stays on, 0 mL | 500 mL, outputs off | Belt stops at I2, 0 mL |
| At 100 mL | 550 mL, pump still on | 500 mL, outputs off | 550 mL, pump still on |

The PLC owns the belt stop in Hybrid, but the app owns both pump decisions.
That explains why Hybrid can position the bottle after losing contact and
still miss the pump stop. In interrupted PLC trials the station completes
locally while the app lacks confirmation. The operator view reads the
research trace afterward. It does not imply real-time visibility during loss.

### How the evidence is produced

- [The runner](../examples/interrupt_customer_order.py) loads the original
  FillBottle and calls the twin's existing two-process experiment. Only
  the target volume is used for control. The app either exits cleanly or
  closes its OPC UA session and stays alive. The simulated station keeps
  advancing in both cases. This does not stop any OpenFactory service.
- Three modes each run once connected and once per combination of two
  mechanisms and two triggers. The triggers are I1 and a pump-on scan at
  100 mL (50 mL for a 100 mL bottle). One additional observation after the
  planned finish shows whether the pump stopped. A 50 mL excess is the
  last sample of a continuing fill. It is not an automatic cutoff.
- [The verifier](../src/liquid_personalization_app/interruption_evidence.py)
  checks every scan, both controller write histories, the interruption
  scan and confirmation flags. A pass means the model reproduced the
  expected behavior, including cases where an output stayed on.
- All 15 traces are saved in the separate Docker volume
  `ofa-fill-comparisons-v1` under `comparisons/<order_id>.interruptions.json`.
  A successful rerun replaces the previous set for that ID. Check the UTC
  timestamp. Demo 7 results are kept separately. These are deterministic
  virtual cases without physical equipment, timing benchmarks or automatic
  recovery.

## Can this station execute the order?

Run `bash scripts/run_virtual_fill.sh --contract` with the integrated twin
checked out alongside this repository. The demo uses the customer worker
and a fresh temporary register for each copy of LAB-001.

| Station input | Decision | Evidence |
| --- | --- | --- |
| Virtual station with bottle | COMPLETE | 250 mL at I2, belt and pump off |
| Virtual station without bottle | FAULT | 0 mL, pump never started |
| OpenFactory adapter with an offline Opta fixture | REJECTED | No execution events |

Each `FillBackend` declares supported volumes and recipe versions and provides
an execution method. The MES checks support before dispatch. The worker only
executes a request it has just accepted. Reopening a register does not restart
an accepted job. An unresolved acceptance needs reconciliation.

The Opta fixture reports availability and exposes sensor and relay values.
Those signals alone cannot establish a measured fill. The adapter therefore
declares no supported fills and refuses direct execution. The customer site
continues to use the virtual station. This test neither connects to the lab
nor verifies physical dispensing.
